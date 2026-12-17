"""Run real-browser smoke tests and save screenshots using an isolated database."""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from playwright.sync_api import expect, sync_playwright

from careeragent.agent import AnalysisAgent
from careeragent.config import PROJECT, Paths, Preferences
from careeragent.followup import Followup
from careeragent.jobs import Jobs
from careeragent.knowledge import Knowledge
from careeragent.outreach import Outreach
from careeragent.platforms import PLATFORMS
from careeragent.platforms.browser import BrowserState, write_status
from careeragent.runner import Tasks
from careeragent.storage import Database
from careeragent.ui.widgets import SHANGHAI


def seed(home: Path) -> None:
    paths = Paths(home)
    Preferences.from_dict({
        "cities": ["深圳"], "areas": ["科技园", "高新园", "大冲", "粤海", "生态园"],
        "strict_area": True, "employment": ["实习"], "education": ["本科"],
        "directions": ["机器人算法", "机器人开发", "强化学习运动控制", "嵌入式开发", "机器人产品经理"],
    }).save(paths)
    db = Database(paths.db)
    db.initialize()
    jobs = Jobs(db)
    if jobs.catalog():
        raise ValueError("The browser fixture needs an empty database.")
    rows = json.loads((PROJECT / "examples/jobs.synthetic.json").read_text(encoding="utf-8"))
    samples = (
        ("VISION", "机器人视觉算法实习生", "示例空间感知实验室", "南山高新园", "ROS2、SLAM 与多传感器融合。"),
        ("CONTROL", "机械臂运动规划实习生", "示例精密控制研究室", "南山科技园", "参与 C++ 运动规划与硬件调试。"),
        ("PM", "机器人产品经理实习生", "示例人机协作中心", "深圳湾科技生态园", "梳理机器人应用场景与需求优先级。"),
        ("FIRMWARE", "嵌入式软件实习生", "示例感知硬件工作室", "南山粤海", "参与 STM32 驱动调试和传感器接口开发。"),
        ("SIM", "机器人仿真与运动控制实习生", "示例机器人仿真中心", "", "使用 MuJoCo 搭建仿真环境并验证运动控制。"),
        ("TEST", "机器人系统测试实习生", "示例机电测试实验室", "深圳湾科技生态园", "编写 Python 测试并整理缺陷报告。"),
    )
    for index, (key, title, company, area, jd) in enumerate(samples):
        boss = index % 2 == 0
        rows.append({
            "platform": "boss" if boss else "zhilian",
            "url": f"https://www.zhipin.com/job_detail/CAREERAGENT_DEMO_{key}.html" if boss else
            f"https://jobs.zhaopin.com/CC_DEMO_{key}.htm",
            "title": title, "company": company, "city": "深圳", "area": area,
            "employment": "日常实习", "education": "本科", "jd": jd,
        })
    ids = list(dict.fromkeys(jobs.import_batch(rows)))
    resume = Knowledge(db).add("模拟机器人简历", "demo.md", "技能\nPython、ROS2、C++".encode(), ["机器人算法"])
    outreach = Outreach(db)
    for job_id, kind in zip(ids[1:3], ("apply", "greet"), strict=True):
        draft = outreach.draft(
            job_id, jobs.sources(job_id)[0]["id"], kind, resume["id"], "您好，我对该岗位有兴趣。", 1
        )
        if kind == "apply":
            snapshot = next(row for row in outreach.applications() if row["id"] == draft)
            outreach.transition(draft, "approved", confirmed=True, reviewed=snapshot)
            outreach.transition(draft, "in_progress", confirmed=True, reviewed=snapshot)
            outreach.transition(draft, "sent", confirmed=True)
    memory = Followup(db)
    memory.add_message(ids[1], "hr", "已收到简历。")
    memory.add_message(ids[1], "hr", "请确认技术面试时间。")
    memory.add_interview(ids[1], "scheduled", datetime(2026, 12, 15, 14, tzinfo=SHANGHAI), "模拟技术面试")
    tasks = Tasks(db)
    run_id = tasks.claim("manual")
    for _ in range(2):
        agent = AnalysisAgent.load(db, paths)
        for job in agent.candidates(jobs, force=False):
            jobs.save_analysis(job["id"], job["revision"], agent.input_key, agent.score(job))
    tasks.finish(run_id, "completed", json.dumps({"analyzed": len(ids)}))
    write_status(paths.data, PLATFORMS["zhilian"], BrowserState.PAUSED)


def wait_for_server(url: str, process: subprocess.Popen) -> None:
    for _ in range(45):
        if process.poll() is not None:
            raise RuntimeError("Streamlit exited before the smoke test.")
        try:
            if httpx.get(f"{url}/_stcore/health", timeout=1, trust_env=False).is_success:
                return
        except httpx.RequestError:
            pass
        time.sleep(0.4)
    raise RuntimeError("Streamlit did not respond.")


def no_overflow(page) -> None:
    assert page.evaluate(
        """() => {
          const main = document.querySelector('[data-testid=stMain]') || document.scrollingElement;
          return document.documentElement.scrollWidth <= innerWidth + 1
              && main.scrollWidth <= main.clientWidth + 1;
        }"""
    ), f"Horizontal overflow at {page.viewport_size}"


def choose_option(page, selectbox, text: str) -> None:
    trigger = selectbox.get_by_role("button", name="Open", exact=True)
    if not trigger.count():
        trigger = selectbox.locator("[data-baseweb=select], [role=combobox]").first
    trigger.click()
    page.get_by_role("option", name=text, exact=True).click()


def interact(url: str, output: Path, channel: str) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=None if channel == "chromium" else channel, headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1024}, reduced_motion="reduce")
        page.set_default_timeout(9000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url, wait_until="domcontentloaded")
        expect(page.get_by_role("heading", name="求职工作台")).to_be_visible(timeout=15000)
        expect(page.get_by_role("button", name="启动 Agent")).to_be_visible(timeout=15000)
        expect(page.get_by_role("button", name="选择岗位", exact=False).last).to_be_attached()
        expect(page.locator(".ca-metric dd")).to_have_text(["8", "1", "1", "2", "1"])
        no_overflow(page)
        page.screenshot(path=output / "careeragent-home-desktop.png", animations="disabled")
        sidebar = page.get_by_test_id("stSidebar")
        for width, height in ((1024, 900), (768, 960), (390, 844), (375, 812)):
            page.set_viewport_size({"width": width, "height": height})
            if width < 480:
                page.wait_for_function("""() => document.querySelector(
                  '[data-testid="stSidebar"][aria-expanded="false"], [data-testid="stSidebar"][data-collapsed="true"]'
                ) !== null""", timeout=8000)
            page.get_by_test_id("stMain").evaluate("element => element.scrollTop = 0")
            expect(page.get_by_role("button", name="启动 Agent")).to_be_visible()
            no_overflow(page)
            heading = page.get_by_role("heading", name="求职工作台")
            chrome = page.get_by_test_id("stHeader")
            if chrome.is_visible():
                header_bottom = chrome.bounding_box()["y"] + chrome.bounding_box()["height"]
                assert heading.bounding_box()["y"] >= header_bottom - 1, f"Title obscured at {width}px."
            if width == 390:
                page.screenshot(path=output / "careeragent-home-mobile.png", animations="disabled")
                page.get_by_role("link", name="查看岗位详情").click()
                expect(page.get_by_role("heading", name="岗位详情")).to_be_in_viewport()
                page.screenshot(path=output / "careeragent-details-mobile.png", animations="disabled")
        page.set_viewport_size({"width": 1440, "height": 1024})
        if sidebar.get_attribute("aria-expanded") == "false" and sidebar.get_attribute("data-collapsed") is None:
            page.get_by_test_id("stSidebarCollapsedControl").get_by_role("button").click()
        page.wait_for_function("""() => document.querySelector(
          '[data-testid="stSidebar"][aria-expanded="true"], [data-testid="stSidebar"][data-collapsed="false"]'
        ) !== null""", timeout=8000)
        expect(sidebar.get_by_text("求职工作台", exact=True)).to_be_visible()
        sidebar.get_by_text("系统设置", exact=True).click()
        expect(page.get_by_role("heading", name="系统设置")).to_be_visible()
        expect(page.get_by_text("访问暂停", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="恢复平台会话")).to_be_enabled()
        expect(page.get_by_role("button", name="人工登录", exact=True)).to_have_count(1)
        page.screenshot(path=output / "careeragent-settings.png", animations="disabled")
        sidebar.get_by_text("求职工作台", exact=True).click()
        expect(page.locator(".ca-job")).to_have_count(6)
        page.get_by_role("button", name="下一页").click()
        expect(page.locator(".ca-job")).to_have_count(2)
        page.get_by_role("button", name="上一页").click()
        expect(page.locator(".ca-job")).to_have_count(6)

        search = page.get_by_role("textbox", name="搜索岗位")
        search.fill("视觉算法")
        search.press("Enter")
        expect(page.locator(".ca-job")).to_have_count(1)
        expect(page.get_by_role("heading", name="机器人视觉算法实习生")).to_be_visible()
        search.fill("")
        search.press("Enter")
        expect(page.locator(".ca-job")).to_have_count(6)
        source_filter = page.locator(".st-key-ca_filters").get_by_test_id("stSelectbox").nth(1)
        choose_option(page, source_filter, "智联招聘")
        expect(page.locator(".ca-job")).to_have_count(5)
        choose_option(page, source_filter, "全部平台")
        target = page.get_by_role("button", name="选择岗位 嵌入式开发实习生", exact=False)
        target.focus()
        expect(target).to_be_focused()
        target.press("Enter")
        expect(page.get_by_role("heading", name="嵌入式开发实习生（虚构）")).to_be_visible()
        page.get_by_role("tab", name="待审核").click()
        expect(page.get_by_role("textbox", name="待发送内容")).to_be_visible()
        page.get_by_role("button", name="确认并打开官网").click()
        expect(page.get_by_role("heading", name="求职进度")).to_be_visible()
        expect(page.get_by_role("heading", name="等待官网结果")).to_be_visible()
        result_select = page.get_by_test_id("stSelectbox").filter(
            has=page.get_by_text("核实的官网结果", exact=True)
        )
        choose_option(page, result_select, "已核实成功")
        page.get_by_role("button", name="登记官网结果").click()
        expect(page.get_by_role("heading", name="等待官网结果")).to_have_count(0)
        expect(page.locator("strong").filter(has_text="沟通 · 已确认完成")).to_be_visible()
        page.get_by_role("textbox", name="消息内容").fill("邀请您于 2026年12月19日 14:30 参加线上面试。")
        page.get_by_role("button", name="保存消息").click()
        expect(page.get_by_text("分析信号 · 积极", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="确认面试安排")).to_be_visible()
        page.get_by_role("button", name="确认面试安排").click()
        expect(page.locator("strong").filter(has_text="已约面试")).to_be_visible()
        page.get_by_test_id("stMain").evaluate("element => element.scrollTop = 0")
        page.screenshot(path=output / "careeragent-progress.png", animations="disabled")

        sidebar.get_by_text("个人资料", exact=True).click()
        expect(page.get_by_role("heading", name="个人资料")).to_be_visible()
        expect(page.get_by_text("查看历史版本")).to_be_visible()
        page.screenshot(path=output / "careeragent-profile.png", animations="disabled")
        page.get_by_role("tab", name="求职偏好").click()
        expect(page.get_by_role("button", name="保存求职偏好")).to_be_visible()

        sidebar.get_by_text("求职工作台", exact=True).click()
        page.get_by_role("button", name="添加岗位").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        dialog.get_by_text("高级导入", exact=True).click()
        expect(dialog.get_by_role("button", name="导入 JSON", exact=True)).to_be_disabled()
        expect(dialog.get_by_role("button", name="加载模拟岗位")).to_have_count(0)
        dialog.get_by_role("textbox", name="粘贴 JD").fill(
            "岗位名称：机器人算法实习生\n公司：示例智能研究室\n城市：深圳\n"
            "工作地点：南山科技园\n学历：本科\n内容：研发机器人导航。"
        )
        dialog.get_by_role("button", name="解析 JD").click()
        expect(dialog.get_by_role("textbox", name="公司名称")).to_have_value("示例智能研究室")
        dialog.get_by_role("button", name="保存岗位").click()
        expect(dialog).to_be_hidden()
        expect(page.locator(".ca-metric dd").nth(0)).to_have_text("9")

        sidebar.get_by_text("系统设置", exact=True).click()
        page.get_by_role("tab", name="定时任务").click()
        page.get_by_text("启用定时 Agent", exact=True).click()
        page.get_by_role("button", name="保存定时任务").click()
        next_run = page.get_by_text("下次运行 ·", exact=False)
        expect(next_run).not_to_have_text("下次运行 · —")
        page.get_by_role("tab", name="高级设置").click()
        page.get_by_text("开发测试模式", exact=True).click()
        sidebar.get_by_text("求职工作台", exact=True).click()
        page.get_by_role("button", name="添加岗位").click()
        dialog.get_by_text("高级导入", exact=True).click()
        expect(dialog.get_by_role("button", name="加载模拟岗位")).to_be_visible()
        page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        page.get_by_role("button", name="运行选项").click()
        page.get_by_role("button", name="暂停 Agent").click()
        expect(page.get_by_role("button", name="继续 Agent")).to_be_visible()
        page.get_by_role("button", name="继续 Agent").click()
        expect(page.locator(".ca-metric dd").nth(1)).not_to_have_text("0", timeout=14000)
        assert not errors, errors
        browser.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path, default=PROJECT / "data/workflow-review/screenshots")
    parser.add_argument("--channel", default="msedge")
    parser.add_argument("--port", type=int, default=8514)
    args = parser.parse_args()
    output = args.screenshots.resolve()
    output.mkdir(parents=True, exist_ok=True)
    url = f"http://127.0.0.1:{args.port}"
    with TemporaryDirectory(dir=output.parent) as temporary:
        home = Path(temporary)
        seed(home)
        command = [
            sys.executable, "-m", "streamlit", "run", "streamlit_app.py",
            "--server.port", str(args.port), "--global.developmentMode=false", "--server.fileWatcherType=none",
        ]
        with (output / "streamlit-smoke.log").open("w", encoding="utf-8") as log:
            server = subprocess.Popen(
                command, cwd=PROJECT, env=os.environ | {"CAREERAGENT_HOME": str(home), "PYTHONUTF8": "1"},
                stdout=log, stderr=subprocess.STDOUT,
            )
            try:
                wait_for_server(url, server)
                interact(url, output, args.channel)
            finally:
                server.terminate()
                server.wait(timeout=10)
    print(f"Browser smoke passed. Screenshots in {output}")


if __name__ == "__main__":
    main()

import json
from collections import defaultdict
from html import escape
from threading import Thread

import streamlit as st

from careeragent.agent import AnalysisAgent
from careeragent.config import PROJECT, Paths
from careeragent.followup import Followup
from careeragent.intake import parse_jd, read_feed
from careeragent.jobs import LOCAL_SOURCE, Jobs, platform_for_url
from careeragent.knowledge import Knowledge
from careeragent.outreach import Outreach, prepare_draft
from careeragent.platforms import PLATFORMS
from careeragent.runner import Tasks, execute
from careeragent.storage import Database

from .design import chip, icon, metrics
from .tracking_view import review
from .widgets import example_url, launch, local_time

FILTERS = {
    "all": "全部状态", "recommended": "推荐", "review": "待核对",
    "unreviewed": "待分析", "below_threshold": "未达推荐分", "filtered": "已过滤", "rejected": "用户拒绝",
}
STATES = {
    "recommended": ("推荐", "positive"), "review": ("待核对", "pending"),
    "unreviewed": ("待分析", "neutral"), "below_threshold": ("未达推荐分", "neutral"),
    "filtered": ("已过滤", "neutral"), "rejected": ("用户拒绝", "negative"),
}
SOURCES = {"rules": "本地规则", "deepseek": "DeepSeek", "fallback": "本地规则（API 降级）"}
RUN_STATES = {
    "running": "运行中", "completed": "已完成", "paused": "已暂停", "failed": "失败", "interrupted": "已中断",
}
PAGE_SIZE = 6


def finish_import(message: str) -> None:
    st.session_state["ca_import_notice"] = message
    st.session_state["ca_results_page"] = 0
    st.rerun()


@st.dialog("添加岗位", width="large")
def importer(db: Database, jobs: Jobs, agent: AnalysisAgent) -> None:
    text = st.text_area("粘贴 JD", help="可一并粘贴岗位名称、公司、地点和官方详情链接。", max_chars=16000)
    if st.button("解析 JD", icon=":material/document_scanner:"):
        try:
            st.session_state["ca_parsed_jd"] = parse_jd(text, agent.model)
        except ValueError as exc:
            st.error(str(exc))
    data = st.session_state.get("ca_parsed_jd")
    if data:
        with st.form("job_import"):
            left, right = st.columns(2)
            title = left.text_input("岗位名称", data["title"])
            company = right.text_input("公司名称", data["company"])
            city = left.text_input("城市", data["city"])
            area = right.text_input("工作区域或地点", data["area"])
            employment = left.text_input("求职类型", data["employment"])
            education = right.text_input("学历要求", data["education"])
            url = st.text_input("官网详情链接（选填）", data["url"])
            if st.form_submit_button("保存岗位", type="primary"):
                try:
                    refs = jobs.import_batch([dict(
                        platform=platform_for_url(url.strip()) if url.strip() else LOCAL_SOURCE,
                        url=url, title=title, company=company, city=city, area=area,
                        employment=employment, education=education, jd=data["jd"],
                    )])
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    Tasks(db).log("job_import", f"jobs={refs[0]}")
                    st.session_state.pop("ca_parsed_jd", None)
                    finish_import("岗位已保存。")
    with st.expander("高级导入"):
        upload = st.file_uploader("岗位 JSON 文件", type=["json"], help="UTF-8 编码，每批最多 200 条。")
        if st.button("导入 JSON", disabled=upload is None):
            try:
                refs = jobs.import_batch(read_feed(upload.getvalue()))
            except ValueError as exc:
                st.error(str(exc))
            else:
                Tasks(db).log("job_import_batch", f"sources={len(refs)} jobs={len(set(refs))}")
                finish_import(f"已记录 {len(refs)} 条来源，关联 {len(set(refs))} 个岗位。")
        if (db.path.parent / "development_mode").exists() and st.button("加载模拟岗位"):
            raw = json.loads((PROJECT / "examples/jobs.synthetic.json").read_text(encoding="utf-8"))
            jobs.import_batch(raw)
            Tasks(db).log("job_import_demo", "synthetic")
            finish_import("模拟岗位已加载。")


def job_actions(db: Database, paths: Paths, jobs: Jobs, job: dict, agent: AnalysisAgent, sources: list) -> None:
    official = [source for source in sources if source["url"]]
    for source in official:
        platform = PLATFORMS[source["platform"]]
        if example_url(source["url"]):
            st.caption(f"{platform.label} · 模拟来源")
        elif st.button(f"打开{platform.label}职位", key=f"detail_{source['id']}"):
            try:
                launch(db, paths, source["platform"], source["url"])
            except ValueError as exc:
                st.error(str(exc))
    if not official:
        with st.expander("补充官网详情链接"):
            with st.form(f"attach_{job['id']}"):
                url = st.text_input("官网详情链接")
                if st.form_submit_button("保存链接"):
                    try:
                        jobs.attach_source(job["id"], url)
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        st.rerun()
    if official and job["state"] != "filtered":
        outreach = Outreach(db)
        active = {row["kind"] for row in outreach.applications()
                  if row["job_id"] == job["id"] and row["status"] not in {"cancelled"}}
        available = next((kind for kind in ("greet", "apply") if kind not in active), None)
        if not active and st.button("准备待审核草稿", key=f"prepare_{job['id']}"):
            try:
                resume, message = prepare_draft(jobs, Knowledge(db), job["id"], agent.model, agent.settings.share_profile)
                outreach.draft(job["id"], official[0]["id"], "greet", resume, message, job["revision"])
                st.success("已加入待审核。")
            except ValueError as exc:
                st.error(str(exc))
        elif available and active and st.button(
            "准备其他操作", key=f"prepare_more_{job['id']}", help="只在需要额外沟通或投递时使用。"
        ):
            try:
                resume, message = prepare_draft(jobs, Knowledge(db), job["id"], agent.model, agent.settings.share_profile)
                outreach.draft(job["id"], official[0]["id"], available, resume, message, job["revision"])
                st.success("已加入待审核。")
            except ValueError as exc:
                st.error(str(exc))
    with st.expander("记录偏好例外"):
        memory = Followup(db)
        previous = memory.feedback(job["id"])
        if previous:
            last = previous[0]
            st.caption("最近反馈 · " + ("接受" if last["decision"] == "accept" else "拒绝"))
            st.text(last["reason"])
        with st.form(f"feedback_{job['id']}"):
            decision = st.selectbox("评价", ("accept", "reject"), format_func={"accept": "接受", "reject": "拒绝"}.get)
            direction = st.selectbox("调整方向", ("", *agent.preferences.directions),
                                     format_func=lambda value: value or "不调整方向")
            reason = st.text_area("原因")
            if st.form_submit_button("保存反馈"):
                try:
                    memory.add_feedback(job["id"], decision, direction, reason)
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))


def render_details(db: Database, paths: Paths, jobs: Jobs, job: dict, agent: AnalysisAgent, sources: list) -> None:
    label, tone = STATES[job["view_state"]]
    location = " · ".join(job[key] for key in ("city", "area", "employment", "education") if job[key])
    st.html(
        '<div class="ca-detail-job">'
        f'<h3>{escape(job["title"])}</h3><p class="ca-meta">{escape(job["company"])}</p>'
        f'<p class="ca-meta">{escape(location)}</p></div>'
    )
    score = job["score"]
    if score is None:
        result = '<p class="ca-copy">启动 Agent 后可查看匹配度和推荐理由。</p>'
    else:
        source = SOURCES[job["source"]]
        result = (
            f'<div class="ca-match-score"><span class="ca-match-value">{score}</span>'
            f'<span class="ca-match-unit">/ 100 · {source}</span></div>'
            f'<progress value="{score}" max="100" aria-label="岗位匹配分"></progress>'
            f'<p class="ca-copy">{escape(job["reason"] or "")}</p>'
        )
    st.html(
        '<div class="ca-match">'
        f'<div class="ca-match-head"><h3>匹配度</h3>{chip(label, tone)}</div>{result}</div>'
    )
    if job["stale"]:
        st.info("当前显示上次的分析结果。可启动 Agent 更新评分。")
    for flag in json.loads(job["flags"] or "[]"):
        st.caption("需核对 · " + flag)
    st.html(
        '<div class="ca-jd"><h3>职位描述</h3>'
        f'<p class="ca-copy">{escape(job["jd"] or "尚未录入职位描述。")}</p></div>'
    )
    job_actions(db, paths, jobs, job, agent, sources)


def reset_page() -> None:
    st.session_state["ca_results_page"] = 0


def move_page(offset: int) -> None:
    st.session_state["ca_results_page"] += offset


def select_job(job_id: int) -> None:
    st.session_state["ca_selected_job"] = job_id


def job_row(job: dict, selected: bool) -> None:
    label, tone = STATES[job["view_state"]]
    grouping = " · ".join(job[key] for key in ("company", "area") if job[key])
    platforms = " / ".join(PLATFORMS[key].label if key in PLATFORMS else "本地 JD" for key in job["platforms"])
    score = "—" if job["score"] is None or job["stale"] else job["score"]
    active = " ca-job--selected" if selected else ""
    with st.container(key=f'ca_job_{job["id"]}'):
        st.html(
            f'<div class="ca-job{active}" aria-hidden="true"><div><strong>{escape(job["title"])}</strong>'
            f'<p class="ca-meta">{escape(grouping)}</p>'
            f'<p class="ca-meta ca-meta--source">{escape(platforms)}</p></div>'
            f'<div class="ca-score"><strong>{score}</strong>{chip(label, tone)}</div></div>'
        )
        spoken_score = "暂无分数" if score == "—" else f"匹配分 {score} / 100"
        st.button(
            f'选择岗位 {job["title"]} · {job["company"]} · {label} · {spoken_score}'
            + ("（已选中）" if selected else ""),
            key=f'ca_choose_{job["id"]}', on_click=select_job, args=(job["id"],),
        )


def listing(catalog: list[dict]) -> dict | None:
    with st.container(key="ca_filters"):
        search, state, source = st.columns([1.65, 1, 1])
        query = search.text_input(
            "搜索岗位", placeholder="岗位、公司或地点", key="ca_job_search", on_change=reset_page
        ).strip().casefold()
        state_key = state.selectbox("状态", list(FILTERS), format_func=FILTERS.get, on_change=reset_page)
        platform = source.selectbox(
            "来源", ["all", *PLATFORMS, LOCAL_SOURCE],
            format_func=lambda value: PLATFORMS[value].label if value in PLATFORMS else
            ("全部平台" if value == "all" else "本地 JD"),
            on_change=reset_page,
        )
    visible = [
        job for job in catalog
        if (state_key == "all" or job["view_state"] == state_key)
        and (platform == "all" or platform in job["platforms"])
        and query in " ".join(job[key] or "" for key in ("title", "company", "city", "area", "direction")).casefold()
    ]
    st.html(f'<p class="ca-meta" aria-live="polite">显示 {len(visible)} 个岗位</p>')
    if not visible:
        st.info("当前没有符合条件的岗位。" if catalog else "导入岗位或加载模拟岗位后开始筛选。")
        return None
    pages = (len(visible) + PAGE_SIZE - 1) // PAGE_SIZE
    page = min(st.session_state.get("ca_results_page", 0), pages - 1)
    st.session_state["ca_results_page"] = page
    batch = visible[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    selected = st.session_state.get("ca_selected_job")
    if selected not in {job["id"] for job in batch}:
        selected = batch[0]["id"]
        select_job(selected)
    for job in batch:
        job_row(job, selected == job["id"])
    if pages > 1:
        prev, marker, nxt = st.columns([1, 1, 1], vertical_alignment="center")
        prev.button("上一页", disabled=page == 0, on_click=move_page, args=(-1,))
        marker.caption(f"第 {page + 1} / {pages} 页")
        nxt.button("下一页", disabled=page == pages - 1, on_click=move_page, args=(1,))
    return next(job for job in batch if job["id"] == selected)


def overview(db: Database, count: int) -> None:
    totals = db.one(
        """SELECT
           (SELECT COUNT(DISTINCT job_id) FROM applications WHERE status IN ('pending','approved')) AS pending,
           (SELECT COUNT(DISTINCT job_id) FROM applications WHERE status='sent' AND kind='apply') AS sent,
           (SELECT COUNT(*) FROM messages WHERE direction='hr') AS replies,
           (SELECT COUNT(DISTINCT job_id) FROM interviews WHERE stage IN ('scheduled','interviewed')) AS interviews"""
    )
    metrics([
        ("work", "候选岗位", count),
        ("fact_check", "待审核岗位", totals["pending"]),
        ("send", "已投递", totals["sent"]),
        ("forum", "HR 回复", totals["replies"]),
        ("event_available", "面试岗位", totals["interviews"]),
    ])


def render(db: Database, paths: Paths) -> None:
    jobs = Jobs(db)
    agent = AnalysisAgent.load(db, paths)
    catalog = jobs.catalog()
    current_key = agent.input_key
    source_rows = defaultdict(list)
    for row in db.all("SELECT id, job_id, platform, url FROM job_sources ORDER BY id"):
        source_rows[row["job_id"]].append(row)
    rejected = {
        row["job_id"] for row in db.all(
            """SELECT job_id FROM feedback f WHERE decision='reject'
               AND id=(SELECT MAX(t.id) FROM feedback t WHERE t.job_id=f.job_id)"""
        )
    }
    for job in catalog:
        job["stale"] = job["input_key"] is not None and job["input_key"] != current_key
        job["platforms"] = list(dict.fromkeys(row["platform"] for row in source_rows[job["id"]]))
        job["view_state"] = (
            "rejected" if job["id"] in rejected else
            "unreviewed" if job["stale"] or job["state"] is None else job["state"]
        )

    tasks = Tasks(db)
    prefs = agent.preferences
    context = " · ".join(filter(None, (
        "、".join(prefs.cities[:2]), "、".join(prefs.areas[:2]), prefs.employment[0] if prefs.employment else "",
    )))
    with st.container(key="ca_home"):
        with st.container(key="ca_header"):
            head, actions = st.columns([1.45, 1], vertical_alignment="center")
            head.title("求职工作台")
            if context:
                head.html(f'<p class="ca-context">{icon("location_on")}{escape(context)}</p>')
            entry, run = actions.columns(2)
            if entry.button("添加岗位", icon=":material/add:"):
                st.session_state.pop("ca_parsed_jd", None)
                importer(db, jobs, agent)
            settings = tasks.settings()
            history = tasks.history()
            latest = history[0] if history else None
            running = bool(latest and latest["status"] == "running")
            action = "继续 Agent" if settings["paused"] else "暂停 Agent" if running else "启动 Agent"
            request_run = run.button(action, icon=":material/auto_awesome:", type="primary")
        notice = st.session_state.pop("ca_import_notice", None)
        if notice:
            st.success(notice)
        summary = st.empty()
        with st.container(key="ca_taskbar"):
            info, command = st.columns([1.9, 1], vertical_alignment="center")
            status = "Agent 已暂停" if settings["paused"] else (
                f'最近运行  {local_time(latest["started_at"])} · {RUN_STATES[latest["status"]]}'
                if latest else "暂无 Agent 运行记录"
            )
            info.html(f'<div class="ca-task-line">{icon("schedule")}<span>{status}</span></div>')
            with command.popover("运行选项", icon=":material/tune:"):
                force = st.checkbox("重算已评估岗位")
                if settings["schedule_enabled"] and not settings["paused"] and not running:
                    if st.button("暂停 Agent", key="pause_schedule"):
                        tasks.set_paused(True)
                        st.rerun()
                if running:
                    st.button("刷新运行状态")
        if request_run:
            if running and not settings["paused"]:
                tasks.set_paused(True)
                st.rerun()
            if settings["paused"]:
                tasks.set_paused(False)
            run_id = tasks.claim("manual")
            if run_id is not None:
                Thread(target=execute, args=(db, paths, run_id), kwargs={"force": force}, daemon=True).start()
                st.rerun()
            if settings["paused"]:
                st.rerun()
        if running and not settings["paused"]:
            refresh_results(db, latest["id"])
        recommended, reviewing = st.tabs(("岗位推荐", "待审核"))
        with recommended, st.container(key="ca_workspace"):
            left, right = st.columns([1, 1.12], gap="medium")
            with left, st.container(border=True, key="ca_list"):
                st.html(
                    '<div class="ca-panel-title"><h2>岗位机会</h2>'
                    '<a class="ca-detail-jump" href="#ca-details">查看岗位详情</a></div>'
                )
                selected = listing(catalog)
            with right, st.container(border=True, key="ca_detail"):
                st.html('<h2 id="ca-details">岗位详情</h2>')
                if selected is None:
                    st.caption("选择岗位后查看匹配结果。")
                else:
                    render_details(db, paths, jobs, selected, agent, source_rows[selected["id"]])
        with reviewing:
            review(db, paths, agent)
        with summary.container():
            overview(db, len(catalog))


@st.fragment(run_every=2)
def refresh_results(db: Database, run_id: int) -> None:
    row = db.one("SELECT status FROM task_runs WHERE id=?", (run_id,))
    if row and row["status"] != "running":
        st.rerun()

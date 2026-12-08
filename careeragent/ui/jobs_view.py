import json
from threading import Thread

import streamlit as st

from careeragent.agent import AnalysisAgent
from careeragent.config import PROJECT, Paths
from careeragent.followup import Followup
from careeragent.jobs import Jobs
from careeragent.knowledge import Knowledge
from careeragent.outreach import ACTIONS, Outreach, prepare_draft
from careeragent.platforms import PLATFORMS
from careeragent.platforms.browser import STATUS_TEXT, BrowserState, read_status
from careeragent.runner import Tasks, execute
from careeragent.storage import Database

from .widgets import example_url, launch, local_time

MATCH_STATES = {
    "recommended": "推荐岗位", "review": "待核对条件", "below_threshold": "未达推荐分",
    "filtered": "已过滤", None: "待分析",
}
MATCH_SOURCES = {"rules": "本地规则", "deepseek": "DeepSeek", "fallback": "本地规则（API 降级）"}


def importer(db: Database, paths: Paths, jobs: Jobs) -> None:
    with st.expander("浏览平台与导入岗位"):
        for key, platform in PLATFORMS.items():
            status = read_status(paths.data, platform)
            st.markdown(f"**{platform.label}**")
            st.caption(STATUS_TEXT[status])
            login, search, recover = st.columns(3)
            if login.button("人工登录", key=f"login_{key}", disabled=status == BrowserState.PAUSED):
                launch(db, paths, key, platform.login_url)
            if search.button("打开职位搜索", key=f"search_{key}", disabled=status == BrowserState.PAUSED):
                launch(db, paths, key, platform.search_url)
            if recover.button("恢复平台会话", key=f"resume_{key}", disabled=status != BrowserState.PAUSED):
                launch(db, paths, key, platform.search_url, resume=True)
        prefs = AnalysisAgent.load(db, paths).preferences
        if prefs.directions:
            st.caption("官网搜索方向 · " + "、".join(prefs.directions))
        with st.form("job_import", clear_on_submit=True):
            left, right = st.columns(2)
            key = left.selectbox("招聘平台", list(PLATFORMS), format_func=lambda item: PLATFORMS[item].label)
            url = right.text_input("职位详情链接")
            title = left.text_input("岗位名称")
            company = right.text_input("公司名称")
            city = left.text_input("城市")
            area = right.text_input("工作区域或地点")
            employment = left.text_input("求职类型")
            education = right.text_input("学历要求")
            jd = st.text_area("岗位描述（可填写自己记录的要点）")
            if st.form_submit_button("保存岗位"):
                refs = jobs.import_batch([dict(
                    platform=key, url=url, title=title, company=company, city=city,
                    area=area, employment=employment, education=education, jd=jd,
                )])
                Tasks(db).log("job_import", f"jobs={refs[0]}")
                st.success("岗位已保存。")
        upload = st.file_uploader("批量导入岗位 JSON", type=["json"])
        manual, demo = st.columns(2)
        if manual.button("导入 JSON", disabled=upload is None):
            if upload.size > 2_000_000:
                raise ValueError("岗位 JSON 应不超过 2 MB。")
            try:
                raw = json.loads(upload.getvalue().decode("utf-8-sig"))
            except (ValueError, UnicodeError) as exc:
                raise ValueError("请上传 UTF-8 编码的有效岗位 JSON。") from exc
            refs = jobs.import_batch(raw)
            Tasks(db).log("job_import_batch", f"sources={len(refs)} jobs={len(set(refs))}")
            st.success(f"已记录 {len(refs)} 条来源，关联 {len(set(refs))} 个岗位。")
        if demo.button("加载模拟岗位"):
            raw = json.loads((PROJECT / "examples/jobs.synthetic.json").read_text(encoding="utf-8"))
            jobs.import_batch(raw)
            Tasks(db).log("job_import_demo", "synthetic")
            st.success("模拟岗位已加载。")


def review_job(db: Database, paths: Paths, jobs: Jobs, job: dict, agent: AnalysisAgent) -> None:
    sources = jobs.sources(job["id"])
    st.subheader(f"{job['title']} · {job['company']}")
    st.caption(" · ".join(value for value in (job["city"], job["area"], job["employment"], job["education"]) if value))
    if job["reason"]:
        st.text(job["reason"])
        for flag in json.loads(job["flags"]):
            st.text("需核对 · " + flag)
    if job["jd"]:
        with st.expander("职位描述", expanded=True):
            st.text(job["jd"])
    for source in sources:
        platform = PLATFORMS[source["platform"]]
        if example_url(source["url"]):
            st.caption(f"{platform.label} · 模拟来源")
        else:
            if st.button(f"打开{platform.label}职位", key=f"detail_{source['id']}"):
                launch(db, paths, source["platform"], source["url"])

    memory = Followup(db)
    previous = memory.feedback(job["id"])
    if previous:
        last = previous[0]
        st.caption("最近反馈 · " + ("接受" if last["decision"] == "accept" else "拒绝"))
        st.text(last["reason"])
    with st.expander("记录接受或拒绝"):
        with st.form(f"feedback_{job['id']}"):
            decision = st.selectbox("评价", ("accept", "reject"), format_func={"accept": "接受", "reject": "拒绝"}.get)
            direction = st.selectbox("调整哪个方向的权重", ("", *agent.preferences.directions),
                                     format_func=lambda value: value or "不调整方向")
            reason = st.text_area("评价原因")
            if st.form_submit_button("保存反馈"):
                memory.add_feedback(job["id"], decision, direction, reason)
                st.success("反馈已记录，将参与下次筛选。")
    if job["state"] == "filtered":
        return
    knowledge = Knowledge(db)
    resumes = {row["id"]: row for row in knowledge.versions()}
    key = f"draft_{job['id']}_{job['revision']}"
    with st.expander("准备沟通或简历投递"):
        if st.button("生成个性化招呼语", key=f"generate_{key}"):
            selected, message = prepare_draft(jobs, knowledge, job["id"], agent.model, agent.settings.share_profile)
            st.session_state[f"resume_{key}"] = selected
            st.session_state[f"message_{key}"] = message
        with st.form(key):
            source_options = {item["id"]: item for item in sources}
            source_id = st.selectbox("沟通或投递渠道", list(source_options),
                                     format_func=lambda item: PLATFORMS[source_options[item]["platform"]].label)
            kind = st.selectbox("操作", list(ACTIONS), format_func=ACTIONS.get)
            resume_id = st.selectbox(
                "简历版本", [None, *resumes],
                format_func=lambda item: "暂不选择" if item is None else
                f"{resumes[item]['label']} · v{resumes[item]['version']}",
                key=f"resume_{key}",
            )
            message = st.text_area("招呼文案", max_chars=1500, key=f"message_{key}")
            if st.form_submit_button("加入待审核"):
                Outreach(db).draft(job["id"], source_id, kind, resume_id, message, job["revision"])
                st.success("草稿已加入待审核。")


def render(db: Database, paths: Paths) -> None:
    st.title("岗位工作台")
    jobs = Jobs(db)
    importer(db, paths, jobs)
    agent = AnalysisAgent.load(db, paths)
    catalog = jobs.catalog()
    current_key = agent.input_key
    for job in catalog:
        job["stale"] = job["input_key"] is not None and job["input_key"] != current_key
    rejected = {
        row["job_id"] for row in db.all(
            """SELECT job_id FROM feedback f WHERE decision='reject'
               AND id=(SELECT MAX(t.id) FROM feedback t WHERE t.job_id=f.job_id)"""
        )
    }
    tasks = Tasks(db)
    controls = st.columns([1, 1, 2])
    force = controls[1].checkbox("重新评估全部", help="本次最多评估 30 个岗位。")
    if controls[0].button("启动分析", type="primary"):
        run_id = tasks.claim("manual")
        if run_id is None:
            st.warning("任务已暂停，或已有任务正在运行。")
        else:
            Thread(target=execute, args=(db, paths, run_id), kwargs={"force": force}, daemon=True).start()
            st.success("分析任务已启动。")
    history = tasks.history()
    if history:
        controls[2].caption(f"最近一次运行 · {local_time(history[0]['started_at'])}")
    st.button("刷新岗位")
    summary = st.columns(3)
    summary[0].metric("岗位", len(catalog))
    summary[1].metric("推荐", sum(
        row["state"] == "recommended" and not row["stale"] and row["id"] not in rejected for row in catalog
    ))
    summary[2].metric("待分析或核对", sum(
        row["state"] in (None, "review") or row["stale"] for row in catalog
    ))
    if not catalog:
        st.info("可在上方保存官网岗位或加载模拟岗位。")
        return
    view = st.radio("显示岗位", ("全部", "推荐", "待核对", "待分析", "已过滤", "用户拒绝"), horizontal=True)
    visible = [
        row for row in catalog
        if view == "全部"
        or (view == "用户拒绝" and row["id"] in rejected)
        or (view == "待分析" and (row["state"] is None or row["stale"]) and row["id"] not in rejected)
        or (view in {"推荐", "待核对", "已过滤"} and not row["stale"] and row["id"] not in rejected
            and row["state"] == {"推荐": "recommended", "待核对": "review", "已过滤": "filtered"}[view])
    ]
    if not visible:
        st.info("当前视图没有岗位。")
        return
    rows = {row["id"]: row for row in visible}
    selected = st.selectbox(
        "选择岗位", list(rows),
        format_func=lambda item: f"{rows[item]['title']} · {rows[item]['company']}",
    )
    job = rows[selected]
    if job["stale"]:
        st.info("偏好、简历或反馈有变化，当前显示上次分析。可重新运行筛选。")
    if job["score"] is not None:
        st.caption(f"{MATCH_STATES[job['state']]} · {job['score']} / 100 · {MATCH_SOURCES[job['source']]}")
    review_job(db, paths, jobs, job, agent)

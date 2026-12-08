import hashlib
import json
from datetime import datetime
from html import escape

import streamlit as st

from careeragent.agent import AnalysisAgent, get_model
from careeragent.config import DeepSeekSettings, Paths
from careeragent.followup import SIGNALS, STAGES, Followup
from careeragent.jobs import Jobs
from careeragent.knowledge import Knowledge
from careeragent.outreach import ACTIONS, SNAPSHOT, STATUSES, Outreach
from careeragent.platforms import PLATFORMS
from careeragent.platforms.browser import BrowserState, read_status
from careeragent.storage import Database

from .design import chip
from .widgets import SHANGHAI, example_url, launch, local_time


def resume_label(resume: dict | None) -> str:
    return f"{resume['label']} · v{resume['version']}" if resume else "无附件简历"


def review(db: Database, paths: Paths, agent: AnalysisAgent) -> None:
    outreach = Outreach(db)
    rows = {row["id"]: row for row in outreach.applications() if row["status"] in {"pending", "approved"}}
    if not rows:
        st.info("暂无待审核草稿。启动 Agent 后，符合条件的官网岗位会自动加入。")
        return
    ident = st.selectbox(
        "审核岗位", list(rows), format_func=lambda i: f"{rows[i]['title']} · {rows[i]['company']}",
        key="workflow_review",
    )
    row = rows[ident]
    platform = PLATFORMS[row["platform"]]
    st.subheader(row["title"])
    st.caption(f"{row['company']} · {platform.label}")
    if not example_url(row["url"]):
        st.text(row["url"])
    active = row["revision"] == row["job_revision"] and (not row["agent_key"] or row["agent_key"] == agent.input_key)
    paused = not example_url(row["url"]) and read_status(paths.data, platform) == BrowserState.PAUSED
    if not active:
        st.warning("岗位或匹配条件已更新，请运行 Agent 刷新草稿，或退回后重新准备。")
    if paused:
        st.warning("平台会话已暂停。请先在系统设置处理验证并恢复。")
    resumes = {item["id"]: item for item in Knowledge(db).versions()}
    options = [None, *resumes]
    current = options.index(row["resume_id"]) if row["resume_id"] in options else 0
    snapshot = tuple(row[field] for field in SNAPSHOT)
    digest = hashlib.sha256(repr(snapshot).encode()).hexdigest()[:18]
    kind_options = list(ACTIONS)
    with st.form(f"handoff_{ident}_{digest}"):
        kind = st.selectbox("操作", kind_options, index=kind_options.index(row["kind"]), format_func=ACTIONS.get)
        resume = st.selectbox("简历版本", options, index=current, format_func=lambda i: resume_label(resumes.get(i)))
        message = st.text_area("待发送内容", value=row["message"], max_chars=1500)
        st.caption("确认后打开官网。请核对站内历史，再执行沟通或投递。")
        if st.form_submit_button("确认并打开官网", type="primary", disabled=not active or paused):
            try:
                target = outreach.begin_handoff(
                    row, kind=kind, source_id=row["source_id"], resume_id=resume,
                    message=message, input_key=agent.input_key,
                )
            except ValueError as exc:
                st.error(str(exc))
            else:
                notice = "已确认内容。请核实官网操作结果后登记。"
                if not example_url(target["url"]):
                    try:
                        launch(db, paths, target["platform"], target["url"])
                    except ValueError as exc:
                        notice = str(exc) + " 本次操作仍等待官网结果。"
                else:
                    notice = "已进入模拟操作流程，可以演练登记官网结果。"
                st.session_state["ca_next_nav"] = "求职进度"
                st.session_state["ca_progress_target"] = target["job_id"]
                st.session_state["ca_handoff_notice"] = notice
                st.rerun()
    with st.expander("退回草稿"):
        if st.button("退回待审核草稿", key=f"discard_{ident}"):
            outreach.transition(ident, "cancelled", confirmed=True, note="用户退回草稿")
            st.rerun()


def register_result(db: Database, paths: Paths, outreach: Outreach, row: dict) -> None:
    ident = row["id"]
    st.markdown(f"**{ACTIONS[row['kind']]} · {PLATFORMS[row['platform']].label}**")
    st.caption("已确认的简历 " + (f"{row['label']} · v{row['version']}" if row["resume_id"] else "无附件简历"))
    if row["resume_id"] is not None:
        resume = Knowledge(db).get(row["resume_id"])
        st.download_button("下载已确认版本", resume["content"], file_name=resume["filename"], key=f"receipt_file_{ident}")
    if row["message"]:
        st.code(row["message"], language=None)
    if example_url(row["url"]):
        st.caption("模拟岗位，可演练登记。")
    elif st.button("打开官网核对", key=f"verify_site_{ident}"):
        try:
            launch(db, paths, row["platform"], row["url"])
        except ValueError as exc:
            st.warning(str(exc))
    with st.form(f"receipt_{ident}"):
        outcome = st.selectbox("核实的官网结果", ("等待核实", "已核实成功", "确认未执行"))
        actual = (
            st.text_area("实际发送的招呼文案", value=row["message"], max_chars=5000)
            if row["kind"] == "greet" else None
        )
        note = st.text_input("核对备注", help="确认未执行时请填写依据。")
        if st.form_submit_button("登记官网结果", type="primary"):
            if outcome == "等待核实":
                st.info("已保留待核实状态。")
            else:
                try:
                    outreach.transition(
                        ident, "sent" if outcome == "已核实成功" else "cancelled", confirmed=True,
                        note=note, sent_message=actual,
                    )
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.rerun()


def timeline(outreach: Outreach, actions: list[dict], messages: list[dict], interviews: list[dict]) -> None:
    entries = []
    for row in actions:
        for item in outreach.events(row["id"]):
            entries.append((
                item["created_at"], "操作记录", f"{ACTIONS[row['kind']]} · {STATUSES[item['status']]}", item["note"],
            ))
    for row in messages:
        entries.append((row["created_at"], "沟通", "HR 回复" if row["direction"] == "hr" else "我发送", row["content"]))
    for row in interviews:
        detail = " · ".join(value for value in (
            local_time(row["scheduled_at"]) if row["scheduled_at"] else "", row["note"],
        ) if value)
        entries.append((row["created_at"], "面试", STAGES[row["stage"]], detail))
    st.subheader("求职时间线")
    if not entries:
        st.info("这个岗位还没有进度。可以记录沟通或面试。")
        return
    for time, category, title, body in sorted(entries, key=lambda item: item[0], reverse=True):
        with st.container(border=True):
            st.html(chip(category) + f" <strong>{escape(title)}</strong>")
            st.caption(local_time(time))
            if body:
                st.text(body)


def hr_tools(db: Database, paths: Paths, job: dict, memory: Followup) -> None:
    job_id = job["id"]
    with st.expander("记录沟通", expanded=True):
        with st.form(f"conversation_{job_id}", clear_on_submit=True):
            who = st.radio("消息方向", ("hr", "me"), format_func={"hr": "HR 发来", "me": "我已发送"}.get, horizontal=True)
            message = st.text_area("消息内容", max_chars=5000)
            st.caption("保存 HR 消息后自动分析，按系统设置使用 DeepSeek 或本地规则。")
            if st.form_submit_button("保存消息"):
                try:
                    if who == "hr":
                        memory.record_hr(job, message, get_model(DeepSeekSettings.load(paths)))
                    else:
                        memory.add_message(job_id, "me", message)
                except ValueError as exc:
                    st.error(str(exc))
    messages = memory.messages(job_id)
    unanalyzed = {item["id"]: item for item in reversed(messages) if item["direction"] == "hr" and not item["analysis"]}
    if unanalyzed:
        with st.expander("补分析历史消息"):
            old = st.selectbox("未分析的 HR 消息", list(unanalyzed),
                               format_func=lambda i: unanalyzed[i]["content"].replace("\n", " ")[:70])
            if st.button("分析选中的历史消息"):
                memory.analyze_message(job, old, get_model(DeepSeekSettings.load(paths)))
                st.rerun()
    incoming = [item for item in messages if item["direction"] == "hr" and item["analysis"]]
    if not incoming:
        interview_form(job_id, memory)
        return
    with st.expander("回复建议与纠正", expanded=True):
        rows = {row["id"]: row for row in reversed(incoming)}
        selected = st.selectbox(
            "HR 消息", list(rows), format_func=lambda key: rows[key]["content"].replace("\n", " ")[:70],
            key=f"insight_{job_id}",
        )
        item = rows[selected]
        st.caption("分析信号 · " + SIGNALS[item["signal"]])
        st.text(item["analysis"])
        st.code(item["suggestion"], language=None)
        with st.popover("纠正信号"):
            with st.form(f"correct_{selected}"):
                options = list(SIGNALS)
                signal = st.selectbox("正确的信号", options, index=options.index(item["signal"]), format_func=SIGNALS.get)
                if st.form_submit_button("保存纠正"):
                    memory.set_signal(selected, signal)
                    st.rerun()
    if item["interview_hint"] and not db.one("SELECT id FROM interviews WHERE source_message_id=?", (selected,)):
        interview_form(job_id, memory, item)
    interview_form(job_id, memory)


def interview_form(job_id: int, memory: Followup, proposal: dict | None = None) -> None:
    hint = json.loads(proposal["interview_hint"]) if proposal else {}
    stamp = hint.get("scheduled_at")
    planned = datetime.fromisoformat(stamp).astimezone(SHANGHAI) if stamp else None
    message_id = proposal["id"] if proposal else None
    with st.expander("核对面试提议" if proposal else "手动记录面试进度", expanded=bool(proposal)):
        if proposal:
            st.caption("来自 HR 消息，确认正确日期、时间和形式后入档。")
        with st.form(f"interview_{job_id}_{message_id}"):
            stage = "scheduled" if proposal else st.selectbox("进度", list(STAGES), format_func=STAGES.get)
            date_col, time_col = st.columns(2)
            day = date_col.date_input("面试日期（北京时间）", value=planned.date() if planned else None)
            hour = time_col.time_input("面试时间（北京时间）", value=planned.time() if planned else None, step=60)
            note = st.text_area("面试形式或备注", value=hint.get("note", ""))
            if st.form_submit_button("确认面试安排" if proposal else "保存进度"):
                try:
                    if (day is None) != (hour is None):
                        raise ValueError("请同时填写日期和时间。")
                    scheduled = datetime.combine(day, hour, SHANGHAI) if day is not None else None
                    memory.add_interview(job_id, stage, scheduled, note, source_message_id=message_id)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.rerun()


def progress(db: Database, paths: Paths) -> None:
    st.title("求职进度")
    notice = st.session_state.pop("ca_handoff_notice", None)
    if notice:
        st.info(notice)
    jobs = {row["id"]: row for row in Jobs(db).catalog()}
    if not jobs:
        st.info("添加岗位后即可记录投递、沟通和面试。")
        return
    target = st.session_state.pop("ca_progress_target", None)
    if target in jobs:
        st.session_state["workflow_progress_job"] = target
    outreach, memory = Outreach(db), Followup(db)
    records = outreach.applications()
    active = {item["job_id"] for item in records if item["status"] == "in_progress"}
    order = sorted(jobs, reverse=True)
    if st.session_state.get("workflow_progress_job") not in jobs:
        st.session_state["workflow_progress_job"] = next((key for key in order if key in active), order[0])
    job_id = st.selectbox(
        "选择岗位", order, key="workflow_progress_job",
        format_func=lambda item: f"{jobs[item]['title']} · {jobs[item]['company']}",
    )
    actions = [row for row in records if row["job_id"] == job_id]
    pending = [row for row in actions if row["status"] == "in_progress"]
    if pending:
        with st.container(border=True):
            st.subheader("等待官网结果")
            for row in pending:
                register_result(db, paths, outreach, row)
    historical = {row["id"]: row for row in actions if row["status"] in {"sent", "cancelled"}}
    if historical:
        with st.expander("历史操作中确认的简历和文案"):
            selected = st.selectbox(
                "选择历史操作", list(historical),
                format_func=lambda i: f"{ACTIONS[historical[i]['kind']]} · {STATUSES[historical[i]['status']]}",
            )
            row = historical[selected]
            if row["resume_id"] is not None:
                resume = Knowledge(db).get(row["resume_id"])
                st.download_button(resume_label(resume), resume["content"], file_name=resume["filename"])
            if row["message"]:
                st.code(row["message"], language=None)
    activity, updates = st.columns([1.05, 1], gap="medium")
    with updates:
        hr_tools(db, paths, jobs[job_id], memory)
    with activity:
        timeline(outreach, actions, memory.messages(job_id), memory.interviews(job_id))

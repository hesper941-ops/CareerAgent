from datetime import datetime

import streamlit as st

from careeragent.agent import get_model
from careeragent.config import DeepSeekSettings, Paths
from careeragent.followup import SIGNALS, STAGES, Followup, suggest_reply
from careeragent.jobs import Jobs
from careeragent.knowledge import Knowledge
from careeragent.outreach import ACTIONS, STATUSES, Outreach
from careeragent.platforms import PLATFORMS
from careeragent.storage import Database

from .widgets import SHANGHAI, example_url, launch, local_time


def display_action(row: dict) -> str:
    return f"{row['title']} · {ACTIONS[row['kind']]} · {STATUSES[row['status']]}"


def resume_details(db: Database, row: dict) -> None:
    if row["resume_id"] is not None:
        resume = Knowledge(db).get(row["resume_id"])
        st.download_button(
            f"下载 {resume['label']} v{resume['version']}", resume["content"],
            file_name=resume["filename"], key=f"outreach_resume_{row['id']}",
        )
    if row["message"]:
        st.code(row["message"], language=None)


def review(db: Database, paths: Paths) -> None:
    st.title("待审核")
    outreach = Outreach(db)
    rows = {
        row["id"]: row for row in outreach.applications()
        if row["status"] in {"pending", "approved", "in_progress"}
    }
    if not rows:
        st.info("在岗位工作台准备文案和简历版本后，可在这里审核。")
        return
    row = rows[st.selectbox("选择操作", list(rows), format_func=lambda item: display_action(rows[item]))]
    ident, state = row["id"], row["status"]
    st.subheader(row["company"])
    st.caption(f"{PLATFORMS[row['platform']].label} · {row['url']}")
    resume_details(db, row)
    if state in {"pending", "approved"} and row["job_revision"] != row["revision"]:
        st.warning("岗位内容已更新。请取消该草稿并重新准备。")
    elif state == "pending":
        with st.form(f"approve_{ident}"):
            checked = st.checkbox("我已核对平台、职位、文案和简历版本")
            if st.form_submit_button("批准草稿", type="primary"):
                outreach.transition(ident, "approved", confirmed=checked, reviewed=row)
                st.rerun()
    elif state == "approved":
        with st.form(f"begin_{ident}"):
            checked = st.checkbox("我会先核对官网操作历史，再逐项人工操作")
            if st.form_submit_button("开始人工操作", type="primary"):
                outreach.transition(ident, "in_progress", confirmed=checked, reviewed=row)
                if not example_url(row["url"]):
                    launch(db, paths, row["platform"], row["url"])
                st.rerun()
    elif state == "in_progress":
        if example_url(row["url"]):
            st.info("这是模拟岗位，可演练记录流程。")
        else:
            st.info("请在官网确认操作结果。若打开岗位失败，可重新打开详情核对。")
            if st.button("打开官网核对结果", key=f"check_{ident}"):
                launch(db, paths, row["platform"], row["url"])
        with st.form(f"receipt_{ident}"):
            checked = st.checkbox("我已在官网核实本次沟通或投递成功")
            note = st.text_input("结果备注（可选）")
            actual = (
                st.text_area("实际发送的招呼文案", value=row["message"], max_chars=5000)
                if row["kind"] == "greet" else None
            )
            if st.form_submit_button("记录完成", type="primary"):
                outreach.transition(ident, "sent", confirmed=checked, note=note, sent_message=actual)
                st.rerun()
    with st.expander("取消这次操作"):
        with st.form(f"cancel_{ident}"):
            checked = st.checkbox(
                "我已核实官网上未执行此操作" if state == "in_progress" else "确认取消该草稿"
            )
            note = st.text_input("核对结果" if state == "in_progress" else "取消原因（可选）")
            if st.form_submit_button("取消操作"):
                outreach.transition(ident, "cancelled", confirmed=checked, note=note)
                st.rerun()


def records(db: Database, _paths: Paths) -> None:
    st.title("投递记录")
    outreach = Outreach(db)
    rows = {row["id"]: row for row in outreach.applications()}
    if not rows:
        st.info("暂无沟通或投递记录。")
        return
    selected = st.selectbox("查看记录", list(rows), format_func=lambda item: display_action(rows[item]))
    row = rows[selected]
    st.caption(f"{PLATFORMS[row['platform']].label} · {row['company']}")
    resume_details(db, row)
    st.table([
        {"时间（北京时间）": local_time(item["created_at"]), "状态": STATUSES[item["status"]], "备注": item["note"]}
        for item in outreach.events(selected)
    ])


def followups(db: Database, paths: Paths) -> None:
    st.title("沟通与面试")
    jobs = {row["id"]: row for row in Jobs(db).catalog()}
    if not jobs:
        st.info("添加岗位后即可记录沟通与面试。")
        return
    job_id = st.selectbox("关联岗位", list(jobs), format_func=lambda item: f"{jobs[item]['title']} · {jobs[item]['company']}")
    memory = Followup(db)
    messages, interviews = st.tabs(("沟通记录", "面试进度"))
    with messages:
        with st.form(f"message_{job_id}", clear_on_submit=True):
            who = st.selectbox("发言人", ("hr", "me"), format_func={"hr": "HR", "me": "我"}.get)
            body = st.text_area("消息内容", max_chars=5000)
            signal = st.selectbox("HR 沟通信号", list(SIGNALS), format_func=SIGNALS.get)
            if st.form_submit_button("保存消息"):
                memory.add_message(job_id, who, body, signal)
                st.success("消息已保存。")
        thread = memory.messages(job_id)
        if thread and thread[-1]["direction"] == "hr":
            last = thread[-1]
            if st.button("分析并生成回复建议", key=f"reply_{last['id']}"):
                model = get_model(DeepSeekSettings.load(paths))
                analysis, reply, hint = suggest_reply(jobs[job_id], thread, model)
                memory.save_suggestion(last["id"], analysis, reply)
                st.session_state[f"hint_{last['id']}"] = hint
                thread = memory.messages(job_id)
                last = thread[-1]
            if last["suggestion"]:
                st.text(last["analysis"])
                st.code(last["suggestion"], language=None)
                options = list(SIGNALS)
                proposed = st.session_state.get(f"hint_{last['id']}", last["signal"])
                with st.form(f"signal_{last['id']}"):
                    signal = st.selectbox("用于反馈学习的信号", options, index=options.index(proposed),
                                          format_func=SIGNALS.get)
                    if st.form_submit_button("确认沟通信号"):
                        memory.set_signal(last["id"], signal)
                        st.success("信号已确认。")
        for item in reversed(thread):
            st.caption(f"{'HR' if item['direction'] == 'hr' else '我'} · {local_time(item['created_at'])}")
            st.text(item["content"])
    with interviews:
        with st.form(f"interview_{job_id}", clear_on_submit=True):
            stage = st.selectbox("进度", list(STAGES), format_func=STAGES.get)
            day = st.date_input("面试日期（北京时间）", value=None)
            hour = st.time_input("面试时间（北京时间）", value=None)
            note = st.text_area("面试轮次、形式或结果")
            if st.form_submit_button("保存进度"):
                if (day is None) != (hour is None):
                    raise ValueError("如需记录面试时间，请同时选择日期和时刻。")
                scheduled = datetime.combine(day, hour, SHANGHAI) if day and hour is not None else None
                memory.add_interview(job_id, stage, scheduled, note)
                st.success("进度已保存。")
        timeline = memory.interviews(job_id)
        if timeline:
            st.metric("当前进度", STAGES[timeline[0]["stage"]])
            st.table([
                {"进度": STAGES[item["stage"]], "面试时间": local_time(item["scheduled_at"]),
                 "记录时间": local_time(item["created_at"]), "备注": item["note"]}
                for item in timeline
            ])

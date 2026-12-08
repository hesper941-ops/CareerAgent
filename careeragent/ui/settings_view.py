import json
from datetime import datetime

import streamlit as st

from careeragent.config import DeepSeekSettings, Paths, Preferences, load_yaml
from careeragent.knowledge import Knowledge
from careeragent.llm import DeepSeek, LLMError
from careeragent.runner import Tasks
from careeragent.storage import Database

from .widgets import SHANGHAI, local_time

LABELS = {
    "education": "教育经历", "projects": "项目经历", "internships": "实习经历",
    "skills": "技能", "other": "其他内容",
}
RUN_STATES = {
    "completed": "已完成", "running": "运行中", "paused": "已暂停", "failed": "失败", "interrupted": "中断",
    "manual": "手动", "schedule": "定时",
}
RUN_COUNTS = {
    "analyzed": "已分析", "offline_fallback": "本地降级", "revised": "岗位已更新", "remaining": "剩余",
}


def fields(value: str) -> list[str]:
    return value.replace("，", "\n").replace("、", "\n").replace(",", "\n").splitlines()


def run_summary(summary: str) -> str:
    if not summary.startswith("{"):
        return summary
    counts = json.loads(summary)
    return " · ".join(f"{RUN_COUNTS[key]} {counts[key]}" for key in RUN_COUNTS if key in counts)


def knowledge(db: Database, paths: Paths) -> None:
    st.title("简历知识库")
    store = Knowledge(db)
    with st.form("resume_upload", clear_on_submit=True):
        name = st.text_input("简历名称", help="同一名称上传新内容时创建新版本。")
        upload = st.file_uploader("上传简历", type=["pdf", "docx", "txt", "md"])
        tags = st.multiselect("适用方向", Preferences.load(paths).directions)
        if st.form_submit_button("保存简历版本"):
            if upload is None:
                raise ValueError("请先选择简历文件。")
            row = store.add(name, upload.name, upload.getvalue(), tags)
            Tasks(db).log("resume_save", f"version_id={row['id']}")
            st.success(f"已保存 {row['label']} v{row['version']}。")
    rows = {row["id"]: row for row in store.versions()}
    if not rows:
        return
    selected = st.selectbox(
        "查看简历版本", list(rows), format_func=lambda item: f"{rows[item]['label']} · v{rows[item]['version']}"
    )
    resume = store.get(selected)
    st.download_button("下载原始文件", resume["content"], file_name=resume["filename"])
    for key, label in LABELS.items():
        value = resume["profile"][key]
        if value:
            with st.expander(label, expanded=key != "other"):
                st.text(value)


def preferences(db: Database, paths: Paths) -> None:
    st.title("偏好与 API")
    prefs, api = st.tabs(("求职偏好", "DeepSeek API"))
    current = Preferences.load(paths)
    with prefs, st.form("preferences"):
        labels = {
            "cities": "求职城市", "areas": "工作区域与地点", "employment": "求职类型",
            "education": "可接受的学历条件", "directions": "求职方向", "excluded_keywords": "排除词",
        }
        left, right = st.columns(2)
        data = {
            key: fields((left if index % 2 == 0 else right).text_area(label, "\n".join(getattr(current, key))))
            for index, (key, label) in enumerate(labels.items())
        }
        data["strict_area"] = st.checkbox("工作地点为硬性条件", value=current.strict_area)
        data["student_only"] = st.checkbox("排除明确不招在校生的岗位", value=current.student_only)
        data["min_score"] = st.slider("最低推荐分", 0, 100, current.min_score)
        if st.form_submit_button("保存求职偏好", type="primary"):
            Preferences.from_dict(data).save(paths)
            Tasks(db).log("preferences_save")
            st.success("偏好已保存。")
    with api:
        try:
            opts = DeepSeekSettings.load(paths)
        except ValueError:
            opts = DeepSeekSettings()
            st.warning("现有 API 配置无效，请修正本地设置或环境变量。")
        st.caption("启用后，岗位要点及主动分析的 HR 消息会发往配置的 Base URL。简历摘要可单独开启。")
        st.caption("配置优先级为环境变量、.env、本地界面设置。")
        with st.form("api_config", clear_on_submit=True):
            model = st.text_input("模型名称", opts.model)
            base = st.text_input("Base URL", opts.base_url)
            key = st.text_input("API Key（本地保存，留空保留现有值）", type="password")
            clear = st.checkbox("清除本机保存的 API Key")
            enabled = st.checkbox("启用 DeepSeek", value=opts.enabled)
            share = st.checkbox("允许发送经过基本脱敏的简历摘要", value=opts.share_profile)
            if st.form_submit_button("保存 API 配置", type="primary"):
                saved = load_yaml(paths.api).get("api_key", "")
                api_key = "" if clear else key.strip() or saved
                DeepSeekSettings(model, base, api_key, enabled, share).save(paths, api_key)
                Tasks(db).log("api_settings_save")
                st.success("API 设置已保存。")
        if st.button("测试 DeepSeek 连接"):
            try:
                result = DeepSeek(DeepSeekSettings.load(paths)).complete(
                    '连接测试。输出 json {"status": "ok"}。', {"test": "CareerAgent"},
                )
                if result.get("status") != "ok":
                    raise LLMError("连接成功，但响应内容未符合测试格式。")
                st.success("DeepSeek 已返回有效响应。")
            except LLMError as exc:
                st.warning(str(exc))


def runtime(db: Database, _paths: Paths) -> None:
    st.title("运行管理")
    tasks = Tasks(db)
    settings = tasks.settings()
    st.caption(f"时间采用北京时间 · {datetime.now(SHANGHAI):%Y-%m-%d %H:%M}")
    with st.form("task_settings"):
        paused = st.checkbox("暂停筛选任务", value=bool(settings["paused"]))
        enabled = st.checkbox("启用定时筛选", value=bool(settings["schedule_enabled"]))
        interval = st.number_input("执行间隔（分钟）", min_value=1, max_value=10080, value=settings["interval_minutes"])
        if st.form_submit_button("保存运行设置"):
            tasks.update(paused=paused, enabled=enabled, interval=interval)
            st.rerun()
    st.caption(f"下次运行 · {local_time(settings['next_run_at'])}")
    st.caption("定时筛选需要 Streamlit 保持运行，或单独运行本地调度命令。")
    st.button("刷新运行记录")
    st.subheader("分析任务")
    runs = tasks.history()
    if runs:
        st.table([
            {"开始时间": local_time(row["started_at"]), "触发": RUN_STATES[row["trigger"]],
             "状态": RUN_STATES[row["status"]], "统计": run_summary(row["summary"]),
             "结束时间": local_time(row["finished_at"])}
            for row in runs
        ])
    else:
        st.info("暂无运行记录。")
    st.subheader("本地备份")
    if st.button("创建 SQLite 备份"):
        backup = db.backup()
        tasks.log("database_backup", backup.name)
        st.success(f"备份已保存到 {backup}")
    backups = sorted((db.path.parent / "backups").glob("*.sqlite3"), reverse=True)
    if backups:
        st.text("\n".join(backup.name for backup in backups[:10]))
    logs = tasks.logs()
    if logs:
        st.subheader("操作日志")
        st.table([
            {"时间": local_time(row["created_at"]), "操作": row["action"], "详情": row["detail"]}
            for row in logs
        ])

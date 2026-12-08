from threading import Thread

import streamlit as st

from careeragent.config import Paths
from careeragent.runner import Tasks, watch
from careeragent.storage import Database

from . import jobs_view, platforms_view, settings_view, tracking_view
from .design import apply_theme, brand, icon


@st.cache_resource
def scheduler(home: str) -> Thread:
    from pathlib import Path

    paths = Paths(Path(home))
    db = Database(paths.db)
    thread = Thread(target=watch, args=(db, paths), name="careeragent-scheduler", daemon=True)
    thread.start()
    return thread


def main() -> None:
    st.set_page_config(page_title="CareerAgent", page_icon=":material/work:", layout="wide")
    paths = Paths.local()
    db = Database(paths.db)
    try:
        db.initialize()
        if Tasks(db).settings()["schedule_enabled"]:
            scheduler(str(paths.home))
    except (ValueError, OSError) as exc:
        st.error(str(exc))
        return
    apply_theme()
    with st.sidebar:
        brand()
        page = st.radio(
            "工作台",
            ("岗位工作台", "待审核", "投递记录", "沟通与面试", "简历知识库", "平台管理", "偏好与 API", "运行管理"),
            label_visibility="collapsed", key="ca_nav",
        )
        st.html(f'<div class="ca-local">{icon("lock")}仅本机访问</div>')
    pages = {
        "岗位工作台": jobs_view.render,
        "待审核": tracking_view.review,
        "投递记录": tracking_view.records,
        "沟通与面试": tracking_view.followups,
        "简历知识库": settings_view.knowledge,
        "平台管理": platforms_view.render,
        "偏好与 API": settings_view.preferences,
        "运行管理": settings_view.runtime,
    }
    try:
        pages[page](db, paths)
    except ValueError as exc:
        st.error(str(exc))

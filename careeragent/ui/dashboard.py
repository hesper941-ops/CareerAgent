from threading import Thread

import streamlit as st

from careeragent.config import Paths
from careeragent.runner import Tasks, watch
from careeragent.storage import Database

from . import jobs_view, settings_view, tracking_view


@st.cache_resource
def scheduler(home: str) -> Thread:
    from pathlib import Path

    paths = Paths(Path(home))
    db = Database(paths.db)
    thread = Thread(target=watch, args=(db, paths), name="careeragent-scheduler", daemon=True)
    thread.start()
    return thread


def main() -> None:
    st.set_page_config(page_title="CareerAgent", page_icon="🧭", layout="wide")
    paths = Paths.local()
    db = Database(paths.db)
    try:
        db.initialize()
        if Tasks(db).settings()["schedule_enabled"]:
            scheduler(str(paths.home))
    except (ValueError, OSError) as exc:
        st.error(str(exc))
        return
    with st.sidebar:
        st.title("CareerAgent")
        page = st.radio(
            "工作台",
            ("岗位工作台", "待审核", "投递记录", "沟通与面试", "简历知识库", "偏好与 API", "运行管理"),
            label_visibility="collapsed",
        )
    pages = {
        "岗位工作台": jobs_view.render,
        "待审核": tracking_view.review,
        "投递记录": tracking_view.records,
        "沟通与面试": tracking_view.followups,
        "简历知识库": settings_view.knowledge,
        "偏好与 API": settings_view.preferences,
        "运行管理": settings_view.runtime,
    }
    try:
        pages[page](db, paths)
    except ValueError as exc:
        st.error(str(exc))

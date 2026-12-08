from threading import Thread

import streamlit as st

from careeragent.config import Paths
from careeragent.runner import Tasks, watch
from careeragent.storage import Database

from . import jobs_view, settings_view, tracking_view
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
        next_page = st.session_state.pop("ca_next_nav", None)
        if next_page:
            st.session_state["ca_nav"] = next_page
        page = st.radio(
            "工作台",
            ("求职工作台", "求职进度", "个人资料", "系统设置"),
            label_visibility="collapsed", key="ca_nav",
        )
        st.html(f'<div class="ca-local">{icon("lock")}仅本机访问</div>')
    pages = {
        "求职工作台": jobs_view.render,
        "求职进度": tracking_view.progress,
        "个人资料": settings_view.profile,
        "系统设置": settings_view.settings,
    }
    try:
        pages[page](db, paths)
    except ValueError as exc:
        st.error(str(exc))

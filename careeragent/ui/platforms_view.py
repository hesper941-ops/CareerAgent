import streamlit as st

from careeragent.config import Paths, Preferences
from careeragent.platforms import PLATFORMS
from careeragent.platforms.browser import STATUS_TEXT, BrowserState, read_status
from careeragent.storage import Database

from .design import chip
from .widgets import launch

SESSION_LABELS = {
    BrowserState.CLOSED: ("窗口已关闭", "neutral"),
    BrowserState.OPENING: ("正在打开", "neutral"),
    BrowserState.OPEN: ("窗口已打开", "positive"),
    BrowserState.LOGIN: ("需要登录", "pending"),
    BrowserState.PAUSED: ("访问暂停", "pending"),
    BrowserState.ERROR: ("启动异常", "negative"),
}


def render(db: Database, paths: Paths) -> None:
    st.title("平台管理")
    st.caption("同一平台的登录、搜索和职位详情共用一个浏览器窗口。")
    prefs = Preferences.load(paths)
    if prefs.directions:
        st.caption("搜索方向  " + "、".join(prefs.directions))
    st.button("刷新会话状态", icon=":material/refresh:")
    for key, platform in PLATFORMS.items():
        status = read_status(paths.data, platform)
        with st.container(border=True):
            st.subheader(platform.label)
            st.html(chip(*SESSION_LABELS[status]))
            st.caption(STATUS_TEXT[status])
            if status == BrowserState.ERROR:
                st.link_button("在当前浏览器打开官网登录页", platform.login_url)
            with st.container(key=f"ca_platform_controls_{key}"):
                login, search, recover = st.columns(3)
                if login.button("人工登录", key=f"login_{key}", disabled=status == BrowserState.PAUSED):
                    launch(db, paths, key, platform.login_url)
                if search.button("打开职位搜索", key=f"search_{key}", disabled=status == BrowserState.PAUSED):
                    launch(db, paths, key, platform.search_url)
                if recover.button("恢复平台会话", key=f"resume_{key}", disabled=status != BrowserState.PAUSED):
                    launch(db, paths, key, platform.search_url, resume=True)

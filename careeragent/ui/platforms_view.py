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
    BrowserState.ERROR: ("打开异常", "negative"),
}


@st.fragment(run_every=3)
def render(db: Database, paths: Paths) -> None:
    st.caption("同一平台的登录、搜索和职位详情共用一个浏览器窗口。")
    directions = Preferences.load(paths).directions
    if directions:
        st.caption("搜索方向  " + "、".join(directions))
    for key, platform in PLATFORMS.items():
        status = read_status(paths.data, platform)
        with st.container(border=True):
            st.subheader(platform.label)
            st.html(chip(*SESSION_LABELS[status]))
            st.caption(STATUS_TEXT[status])
            if status == BrowserState.OPENING:
                continue
            if status == BrowserState.PAUSED:
                label, target, resume = "恢复平台会话", platform.search_url, True
            elif status == BrowserState.OPEN:
                label, target, resume = "打开职位搜索", platform.search_url, False
            else:
                label = "继续人工登录" if status == BrowserState.LOGIN else "人工登录"
                target, resume = platform.login_url, False
            with st.container(key=f"ca_platform_controls_{key}"):
                if st.button(label, key=f"platform_primary_{key}_{status}", type="primary"):
                    try:
                        launch(db, paths, key, target, resume=resume)
                    except ValueError as exc:
                        st.warning(str(exc))
                if status in {BrowserState.OPEN, BrowserState.LOGIN}:
                    with st.popover("其他入口"):
                        other_label = "打开职位搜索" if status == BrowserState.LOGIN else "打开登录页"
                        other_target = platform.search_url if status == BrowserState.LOGIN else platform.login_url
                        if st.button(other_label, key=f"platform_other_{key}_{status}"):
                            try:
                                launch(db, paths, key, other_target)
                            except ValueError as exc:
                                st.warning(str(exc))
                if status == BrowserState.ERROR:
                    st.link_button("在当前浏览器打开官网登录页", platform.login_url)

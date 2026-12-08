import subprocess
import sys
from datetime import datetime
from threading import Lock
from zoneinfo import ZoneInfo

import streamlit as st

from careeragent.config import Paths
from careeragent.platforms import PLATFORMS
from careeragent.platforms.browser import BrowserState, read_status
from careeragent.runner import Tasks
from careeragent.storage import Database

SHANGHAI = ZoneInfo("Asia/Shanghai")


def local_time(value: str | None) -> str:
    return datetime.fromisoformat(value).astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M") if value else "—"


class BrowserWindows:
    def __init__(self):
        self.lock = Lock()
        self.processes = {}

    def launch(self, paths: Paths, platform_key: str, url: str, resume: bool) -> None:
        platform = PLATFORMS[platform_key]
        platform.check_url(url)
        key = (paths.data, platform_key)
        with self.lock:
            active = self.processes.get(key)
            if active is not None and active.poll() is None:
                raise ValueError("该平台窗口已打开。请关闭原窗口，再从 CareerAgent 打开新入口。")
            if read_status(paths.data, platform) == BrowserState.PAUSED and not resume:
                raise ValueError("该平台会话已暂停。处理验证后可在岗位工作台恢复。")
            command = [
                sys.executable, "-m", "careeragent.platforms.browser",
                platform_key, "--data-dir", str(paths.data), "--url", url,
            ]
            if resume:
                command.append("--resume")
            try:
                self.processes[key] = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError as exc:
                raise ValueError("无法启动平台浏览器进程。") from exc


@st.cache_resource
def browser_windows() -> BrowserWindows:
    return BrowserWindows()


def launch(db: Database, paths: Paths, platform: str, url: str, resume: bool = False) -> None:
    browser_windows().launch(paths, platform, url, resume)
    Tasks(db).log("browser_resume" if resume else "browser_open", platform)
    st.info("已启动浏览器。请在官网窗口完成操作。")


def example_url(url: str) -> bool:
    return "CAREERAGENT_DEMO_" in url or "CC_DEMO_" in url

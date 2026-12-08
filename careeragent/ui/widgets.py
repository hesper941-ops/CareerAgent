import subprocess
import sys
from datetime import datetime
from threading import Lock
from zoneinfo import ZoneInfo

import streamlit as st

from careeragent.config import PROJECT, Paths
from careeragent.platforms import PLATFORMS
from careeragent.platforms.browser import BrowserState, Navigation, read_status
from careeragent.runner import Tasks
from careeragent.storage import Database

SHANGHAI = ZoneInfo("Asia/Shanghai")


def local_time(value: str | None) -> str:
    return datetime.fromisoformat(value).astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M") if value else "—"


class BrowserWindows:
    def __init__(self):
        self.lock = Lock()
        self.processes = {}

    def launch(self, paths: Paths, platform_key: str, url: str, resume: bool) -> bool:
        platform = PLATFORMS[platform_key]
        platform.check_url(url)
        key = (paths.data, platform_key)
        with self.lock:
            if read_status(paths.data, platform) == BrowserState.PAUSED and not resume:
                raise ValueError("该平台会话已暂停。处理验证后可在平台管理恢复。")
            request = Navigation(url, resume)
            active = self.processes.get(key)
            reuse = active is not None and active.poll() is None
            if not reuse:
                if active is not None and active.stdin is not None:
                    try:
                        active.stdin.close()
                    except OSError:
                        pass
                command = [
                    sys.executable, "-m", "careeragent.platforms.browser",
                    platform_key, "--data-dir", str(paths.data), "--listen",
                ]
                log_path = paths.data / "platforms" / f"{platform_key}.log"
                log_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with log_path.open("ab") as log:
                        active = subprocess.Popen(
                            command, cwd=PROJECT, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                except OSError as exc:
                    raise ValueError("无法启动平台浏览器进程。") from exc
                self.processes[key] = active
            try:
                request.send(active.stdin)
            except OSError as exc:
                raise ValueError("平台窗口正在关闭，请稍后再次打开官网入口。") from exc
            return reuse


@st.cache_resource
def platform_windows() -> BrowserWindows:
    return BrowserWindows()


def launch(db: Database, paths: Paths, platform: str, url: str, resume: bool = False) -> None:
    reused = platform_windows().launch(paths, platform, url, resume)
    Tasks(db).log("browser_resume" if resume else "browser_open", platform)
    st.info("已切换到当前平台会话。" if reused else "正在打开平台官网窗口。")


def example_url(url: str) -> bool:
    return "CAREERAGENT_DEMO_" in url or "CC_DEMO_" in url

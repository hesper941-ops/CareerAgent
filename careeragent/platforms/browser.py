import argparse
import json
import logging
import os
import sys
import tempfile
from dataclasses import dataclass
from html import escape
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from typing import BinaryIO

from playwright.sync_api import BrowserContext, Error, Page, Response, sync_playwright

from . import PLATFORMS
from .base import BrowserState, ManualPlatform

STATUS_TEXT = {
    BrowserState.CLOSED: "浏览器已关闭，会话保存在本地。",
    BrowserState.OPENING: "正在打开官网，请留意浏览器窗口。",
    BrowserState.OPEN: "官网窗口已打开，登录和职位状态以页面为准。",
    BrowserState.LOGIN: "请在官网手动完成登录。",
    BrowserState.PAUSED: "检测到验证或访问限制。请在当前官网标签页处理，再点击恢复平台会话。",
    BrowserState.ERROR: "打开官网失败。可在当前浏览器重试，或通过官网入口手动打开。",
}
CHALLENGES = ("请完成安全验证", "请完成验证", "访问受限", "访问频繁", "人机验证")
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Navigation:
    url: str
    resume: bool = False

    def send(self, stream: BinaryIO) -> None:
        stream.write(json.dumps({"url": self.url, "resume": self.resume}).encode() + b"\n")
        stream.flush()


def status_file(data_dir: Path, platform: ManualPlatform) -> Path:
    return data_dir / "platforms" / f"{platform.key}.json"


def read_status(data_dir: Path, platform: ManualPlatform) -> BrowserState:
    try:
        return BrowserState(json.loads(status_file(data_dir, platform).read_text(encoding="utf-8"))["state"])
    except FileNotFoundError:
        return BrowserState.CLOSED
    except (ValueError, OSError, KeyError, TypeError):
        return BrowserState.ERROR


def write_status(data_dir: Path, platform: ManualPlatform, state: BrowserState) -> None:
    path = status_file(data_dir, platform)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(json.dumps({"state": state}).encode())
    try:
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def profile_path(data_dir: Path, platform: ManualPlatform) -> Path:
    return data_dir / "browser_profiles" / platform.key


class PlatformWindow:
    """Own one persistent context and navigate it on explicit user requests."""

    def __init__(self, context: BrowserContext, platform: ManualPlatform, data_dir: Path):
        self.context = context
        self.platform = platform
        self.data_dir = data_dir
        self.state = read_status(data_dir, platform)
        self.current = None
        self.blocker = None
        self.blocked_url = None
        self.responses = {}
        self.destinations = {}
        for page in context.pages:
            self.track(page)
        context.on("page", self.track)

    def track(self, page: Page) -> None:
        page.on("response", lambda response: self.observe_response(page, response))
        page.on("close", lambda _: self.forget(page))

    def forget(self, page: Page) -> None:
        self.responses.pop(page, None)
        self.destinations = {
            url: destination for url, destination in self.destinations.items() if destination[0] != page
        }

    def publish(self, state: BrowserState) -> None:
        if self.state != state:
            write_status(self.data_dir, self.platform, state)
            self.state = state

    def pause(self, page: Page, url: str) -> None:
        if self.state != BrowserState.PAUSED or self.blocker is None:
            self.blocker, self.blocked_url = page, url
        self.publish(BrowserState.PAUSED)

    def official(self, url: str) -> bool:
        try:
            self.platform.check_url(url)
        except ValueError:
            return False
        return True

    def observe_response(self, page: Page, response: Response) -> None:
        request = response.request
        if not request.is_navigation_request() or not self.official(response.url):
            return
        try:
            if request.frame != page.main_frame:
                return
        except Error:
            return
        self.responses[page] = response.url, response.status
        if self.platform.status(response.url, "", response.status) == BrowserState.PAUSED:
            self.pause(page, response.url)

    def classify(self, page: Page) -> BrowserState | None:
        if page.is_closed() or not self.official(page.url):
            return None
        response_url, status = self.responses.get(page, ("", None))
        state = self.platform.status(page.url, page.title(), status if response_url == page.url else None)
        if state != BrowserState.PAUSED and any(
            page.get_by_text(marker, exact=True).first.is_visible() for marker in CHALLENGES
        ):
            return BrowserState.PAUSED
        return state

    def inspect(self) -> None:
        if self.state == BrowserState.PAUSED:
            return
        if self.current is None or self.current.is_closed():
            self.current = self.context.pages[-1] if self.context.pages else None
        if self.current is not None:
            state = self.classify(self.current)
            if state == BrowserState.PAUSED:
                self.pause(self.current, self.current.url)
            elif state is not None:
                self.publish(state)

    def perform(self, request: Navigation) -> None:
        url = self.platform.check_url(request.url)
        paused = self.state == BrowserState.PAUSED
        if paused and not request.resume:
            return
        if paused and self.blocker is not None and not self.blocker.is_closed():
            page = self.blocker
            page.bring_to_front()
            state = self.classify(page)
            if state in (BrowserState.OPEN, BrowserState.LOGIN):
                self.current = page
                self.blocker, self.blocked_url = None, None
                self.publish(state)
            return
        if paused and self.blocked_url:
            url = self.blocked_url

        page = next((tab for tab in self.context.pages if tab.url == url), None)
        if page is None and url in self.destinations:
            tab, committed_url = self.destinations[url]
            if tab.url == committed_url:
                page = tab
        navigate = page is None or paused
        if page is None:
            page = next((tab for tab in self.context.pages if tab.url == "about:blank"), None)
            if page is None:
                page = self.context.new_page()
        self.current = page
        page.bring_to_front()
        try:
            if navigate:
                if not paused:
                    self.publish(BrowserState.OPENING)
                response = page.goto(url, wait_until="commit", timeout=15_000)
                if response is not None and self.official(response.url):
                    self.responses[page] = response.url, response.status
                    if self.platform.status(response.url, "", response.status) == BrowserState.PAUSED:
                        self.pause(page, response.url)
                if self.official(page.url):
                    self.destinations[url] = (page, page.url)
            if paused:
                state = self.classify(page)
                if state == BrowserState.PAUSED:
                    self.blocker, self.blocked_url = page, page.url
                elif state is not None:
                    self.blocker, self.blocked_url = None, None
                    self.publish(state)
            else:
                self.inspect()
        except Error as exc:
            LOGGER.warning("Platform navigation failed: %s", type(exc).__name__)
            if self.state != BrowserState.PAUSED:
                self.publish(BrowserState.ERROR)
            if not page.is_closed() and page.url in {"about:blank", "chrome-error://chromewebdata/"}:
                page.set_content(
                    '<meta charset="utf-8"><title>CareerAgent</title><h1>暂时无法打开官网</h1>'
                    f'<p><a href="{escape(url, quote=True)}">打开{self.platform.label}官网</a></p>',
                    timeout=3000,
                )


def listen(stream: BinaryIO, commands: Queue) -> None:
    try:
        for line in stream:
            try:
                data = json.loads(line)
                if isinstance(data["url"], str) and type(data["resume"]) is bool:
                    commands.put(Navigation(data["url"], data["resume"]))
            except (ValueError, TypeError, KeyError):
                LOGGER.warning("Invalid browser request")
    finally:
        commands.put(None)


def listen_stdin(commands: Queue) -> None:
    # A buffered reader can hold a lock at Python shutdown when Edge closes first.
    with open(sys.stdin.fileno(), "rb", buffering=0, closefd=False) as stream:
        listen(stream, commands)


def browse(
    platform: ManualPlatform, data_dir: Path, url: str, channel: str = "msedge",
    resume: bool = False, *, commands: Queue | None = None,
) -> BrowserState:
    url = platform.check_url(url)
    existing = read_status(data_dir, platform)
    if existing == BrowserState.PAUSED and not resume:
        return existing
    try:
        with sync_playwright() as playwright:
            if existing != BrowserState.PAUSED:
                write_status(data_dir, platform, BrowserState.OPENING)
            with playwright.chromium.launch_persistent_context(
                profile_path(data_dir, platform), headless=False, chromium_sandbox=True, timeout=15_000,
                channel=None if channel == "chromium" else channel,
            ) as context:
                window = PlatformWindow(context, platform, data_dir)
                window.perform(Navigation(url, resume))
                while context.pages:
                    try:
                        if commands is not None:
                            try:
                                command = commands.get_nowait()
                            except Empty:
                                pass
                            else:
                                if command is None:
                                    break
                                try:
                                    window.perform(command)
                                except ValueError:
                                    LOGGER.warning("Rejected non-platform navigation")
                        window.inspect()
                        if context.pages:
                            context.pages[-1].wait_for_timeout(300)
                    except Error as exc:
                        if context.pages:
                            LOGGER.warning("Platform tab changed: %s", type(exc).__name__)
        if window.state != BrowserState.PAUSED:
            window.publish(BrowserState.CLOSED)
        return window.state
    except (Error, OSError) as exc:
        LOGGER.error("Could not run platform browser: %s", type(exc).__name__)
        if read_status(data_dir, platform) == BrowserState.PAUSED:
            return BrowserState.PAUSED
        write_status(data_dir, platform, BrowserState.ERROR)
        return BrowserState.ERROR


def main() -> None:
    parser = argparse.ArgumentParser(description="打开招聘平台的人工操作窗口")
    parser.add_argument("platform", choices=PLATFORMS)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--mode", choices=("login", "search"), default="search")
    parser.add_argument("--url")
    parser.add_argument("--channel", choices=("msedge", "chromium"), default="msedge")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--listen", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args()
    platform = PLATFORMS[options.platform]
    url = options.url or (platform.login_url if options.mode == "login" else platform.search_url)
    request = Navigation(url, options.resume)
    commands = None
    if options.listen:
        commands = Queue()
        Thread(target=listen_stdin, args=(commands,), daemon=True).start()
        request = commands.get()
        if request is None:
            return
    try:
        state = browse(platform, options.data_dir, request.url, options.channel, request.resume, commands=commands)
    except ValueError as exc:
        parser.error(str(exc))
    print(STATUS_TEXT[state])
    if state == BrowserState.ERROR:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

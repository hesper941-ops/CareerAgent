import argparse
import json
import os
import tempfile
from pathlib import Path

from . import PLATFORMS
from .base import BrowserState, ManualPlatform

STATUS_TEXT = {
    BrowserState.CLOSED: "浏览器已关闭，会话保存在本地。",
    BrowserState.OPEN: "浏览器已打开，登录和职位状态以官网页面为准。",
    BrowserState.LOGIN: "请在官网手动完成登录。",
    BrowserState.PAUSED: "检测到验证或访问限制，平台会话已暂停。请在官网处理后关闭窗口并手动恢复。",
    BrowserState.ERROR: "无法打开浏览器或页面。请检查网络、浏览器安装及同平台是否已有窗口。",
}
CHALLENGES = ("请完成安全验证", "请完成验证", "访问受限", "访问频繁", "人机验证")


def status_file(data_dir: Path, platform: ManualPlatform) -> Path:
    return data_dir / "platforms" / f"{platform.key}.json"


def read_status(data_dir: Path, platform: ManualPlatform) -> BrowserState:
    path = status_file(data_dir, platform)
    if not path.exists():
        return BrowserState.CLOSED
    try:
        return BrowserState(json.loads(path.read_text(encoding="utf-8"))["state"])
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


def browse(
    platform: ManualPlatform, data_dir: Path, url: str, channel: str = "msedge",
    resume: bool = False,
) -> BrowserState:
    from playwright.sync_api import Error, sync_playwright

    url = platform.check_url(url)
    state = read_status(data_dir, platform)
    if state == BrowserState.PAUSED and not resume:
        return state
    state = BrowserState.OPEN
    published_state = None
    opened = False

    def publish(new_state: BrowserState) -> None:
        nonlocal state, published_state
        state = new_state
        if published_state != state:
            write_status(data_dir, platform, state)
            published_state = state

    def inspect_url(target: str, title: str = "", status: int | None = None) -> None:
        if state == BrowserState.PAUSED:
            return
        try:
            platform.check_url(target)
        except ValueError:
            return
        publish(platform.status(target, title, status))

    try:
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                profile_path(data_dir, platform), headless=False,
                channel=None if channel == "chromium" else channel,
            )
            opened = True
            try:
                def on_response(response):
                    request = response.request
                    if request.resource_type == "document" and request.is_navigation_request():
                        inspect_url(response.url, status=response.status)

                context.on("response", on_response)
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=20_000)
                while context.pages:
                    page = context.pages[-1]
                    try:
                        if state != BrowserState.PAUSED:
                            try:
                                platform.check_url(page.url)
                            except ValueError:
                                pass
                            else:
                                inspect_url(page.url, title=page.title())
                                if state != BrowserState.PAUSED and any(
                                    page.get_by_text(marker, exact=True).first.is_visible()
                                    for marker in CHALLENGES
                                ):
                                    publish(BrowserState.PAUSED)
                        page.wait_for_timeout(800)
                    except Error:
                        if not page.is_closed():
                            raise
            finally:
                context.close()
    except (Error, OSError):
        if state != BrowserState.PAUSED:
            if not opened and read_status(data_dir, platform) == BrowserState.PAUSED:
                return BrowserState.PAUSED
            publish(BrowserState.ERROR)
        return state
    if state != BrowserState.PAUSED:
        publish(BrowserState.CLOSED)
    return state


def main() -> None:
    parser = argparse.ArgumentParser(description="打开招聘平台的人工操作窗口")
    parser.add_argument("platform", choices=PLATFORMS)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--mode", choices=("login", "search"), default="search")
    parser.add_argument("--url")
    parser.add_argument("--channel", choices=("msedge", "chromium"), default="msedge")
    parser.add_argument("--resume", action="store_true")
    options = parser.parse_args()
    platform = PLATFORMS[options.platform]
    url = options.url or (platform.login_url if options.mode == "login" else platform.search_url)
    try:
        state = browse(platform, options.data_dir, url, options.channel, options.resume)
    except ImportError:
        parser.exit(1, "请先安装 requirements.txt 中的 Playwright。\n")
    except ValueError as exc:
        parser.error(str(exc))
    print(STATUS_TEXT[state])
    if state == BrowserState.ERROR:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

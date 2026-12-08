import io
import json

import pytest

from careeragent.config import Paths
from careeragent.platforms import PLATFORMS
from careeragent.platforms.base import BrowserState
from careeragent.platforms.browser import Navigation, PlatformWindow, profile_path, read_status, write_status
from careeragent.ui import widgets


@pytest.mark.parametrize("key", ["boss", "zhilian"])
def test_platform_url_guard_and_restrictions(key, tmp_path):
    platform = PLATFORMS[key]
    assert platform.check_url(platform.login_url) == platform.login_url
    assert platform.status(platform.login_url, "", 200) == BrowserState.LOGIN
    assert platform.status(platform.search_url, "搜索职位", 200) == BrowserState.OPEN
    assert platform.status(platform.search_url, "安全验证", 200) == BrowserState.PAUSED
    assert platform.status(platform.search_url, "", 429) == BrowserState.PAUSED
    assert platform.status(platform.search_url, "", 403) == BrowserState.PAUSED
    for url in (
        f"https://{platform.domain}.example.invalid/",
        f"https://user@{platform.domain}/",
        f"https://{platform.domain}:443/",
        f"http://{platform.domain}/",
        f"https://{platform.domain}/\nx",
        f"https://{platform.domain}\\@example.invalid/",
    ):
        with pytest.raises(ValueError):
            platform.check_url(url)
    write_status(tmp_path, platform, BrowserState.PAUSED)
    assert read_status(tmp_path, platform) == BrowserState.PAUSED
    other = PLATFORMS["boss" if key == "zhilian" else "zhilian"]
    assert read_status(tmp_path, other) == BrowserState.CLOSED
    assert profile_path(tmp_path, platform) != profile_path(tmp_path, other)


def test_dashboard_reuses_worker_even_when_resuming(tmp_path, monkeypatch):
    class Worker:
        def __init__(self):
            self.stdin = io.BytesIO()
            self.result = None

        def poll(self):
            return self.result

    workers = []

    def spawn(command, **kwargs):
        assert "--listen" in command
        assert kwargs["stdin"] == widgets.subprocess.PIPE
        process = Worker()
        workers.append(process)
        return process

    monkeypatch.setattr(widgets.subprocess, "Popen", spawn)
    manager, paths = widgets.BrowserWindows(), Paths(tmp_path)
    boss = PLATFORMS["boss"]
    assert not manager.launch(paths, boss.key, boss.login_url, resume=False)
    assert manager.launch(paths, boss.key, boss.search_url, resume=False)
    write_status(paths.data, boss, BrowserState.PAUSED)
    with pytest.raises(ValueError, match="已暂停"):
        manager.launch(paths, boss.key, boss.search_url, resume=False)
    assert manager.launch(paths, boss.key, boss.search_url, resume=True)
    requests = [json.loads(line) for line in workers[0].stdin.getvalue().splitlines()]
    assert requests == [
        {"url": boss.login_url, "resume": False}, {"url": boss.search_url, "resume": False},
        {"url": boss.search_url, "resume": True},
    ]
    assert len(workers) == 1
    workers[0].result = 0
    assert not manager.launch(paths, boss.key, boss.search_url, resume=True)
    assert workers[0].stdin.closed
    assert len(workers) == 2


def test_resume_rechecks_the_restricted_tab_in_place(tmp_path, monkeypatch):
    class Context:
        pages = []

        def on(self, *_):
            pass

    class Tab:
        visits = 0

        def is_closed(self):
            return False

        def bring_to_front(self):
            self.visits += 1

    boss = PLATFORMS["boss"]
    tab = Tab()
    window = PlatformWindow(Context(), boss, tmp_path)
    window.pause(tab, boss.login_url)
    window.perform(Navigation(boss.search_url))
    assert tab.visits == 0
    monkeypatch.setattr(window, "classify", lambda page: BrowserState.PAUSED)
    window.perform(Navigation(boss.search_url, resume=True))
    assert tab.visits == 1
    assert read_status(tmp_path, boss) == BrowserState.PAUSED
    monkeypatch.setattr(window, "classify", lambda page: BrowserState.LOGIN)
    window.perform(Navigation(boss.search_url, resume=True))
    assert tab.visits == 2
    assert window.current is tab
    assert read_status(tmp_path, boss) == BrowserState.LOGIN

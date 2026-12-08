import pytest

from careeragent.platforms import PLATFORMS
from careeragent.platforms.base import BrowserState
from careeragent.platforms.browser import profile_path, read_status, write_status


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

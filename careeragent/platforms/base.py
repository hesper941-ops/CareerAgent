from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit


class BrowserState(StrEnum):
    CLOSED = "closed"
    OPENING = "opening"
    OPEN = "open"
    LOGIN = "login_required"
    PAUSED = "paused"
    ERROR = "error"


@dataclass(frozen=True)
class ManualPlatform:
    key: str
    label: str
    domain: str
    login_url: str
    search_url: str

    def check_url(self, url: str) -> str:
        if any(ord(char) < 33 for char in url) or "\\" in url:
            raise ValueError("请提供有效的平台官网 HTTPS 链接。")
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (
            parts.scheme != "https" or parts.netloc.lower() != host
            or not (host == self.domain or host.endswith("." + self.domain))
        ):
            raise ValueError("请提供当前招聘平台的官方 HTTPS 链接。")
        return url

    def status(self, url: str, title: str, http_status: int | None) -> BrowserState:
        signal = f"{urlsplit(url).path} {title}".casefold()
        markers = (
            "security-check", "securitycheck", "captcha", "/verify", "/waf/",
            "安全验证", "访问受限", "访问限制", "访问频繁", "人机验证", "请完成验证",
            "access denied", "too many requests",
        )
        if http_status in (403, 429, 451) or any(marker in signal for marker in markers):
            return BrowserState.PAUSED
        if http_status == 401 or "/login" in signal or "/web/user" in signal:
            return BrowserState.LOGIN
        return BrowserState.OPEN

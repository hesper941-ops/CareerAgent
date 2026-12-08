from .base import ManualPlatform

ZHILIAN = ManualPlatform(
    key="zhilian",
    label="智联招聘",
    domain="zhaopin.com",
    login_url="https://passport.zhaopin.com/login",
    search_url="https://www.zhaopin.com/",
)

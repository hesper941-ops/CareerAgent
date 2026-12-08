# 招聘平台接入可行性

核查日期为 2026 年 12 月 8 日。

| 平台 | 已核实的公开入口 | CareerAgent 支持方式 |
| --- | --- | --- |
| BOSS 直聘 | [官网登录](https://www.zhipin.com/web/user/)、[深圳职位入口](https://www.zhipin.com/shenzhen/)、[协议与规则](https://about.zhipin.com/agreement) | 可见浏览器中人工登录、检索、查看详情、沟通及投递。每个平台使用各自的本地会话目录。 |
| 智联招聘 | [求职者登录](https://passport.zhaopin.com/login)、[官网搜索入口](https://www.zhaopin.com/)、[法律声明](https://special.zhaopin.com/sh/2009/aboutus/law.html) | 同样以官网交互为准。登录入口提供短信或扫码。 |

智联法律声明对未经书面同意的自动抓取等使用方式作出限制。BOSS 直聘官网提供协议中心，公开入口核查未能确认求职者批量搜索、投递或消息同步的开放接口及许可。当前接入采用人工浏览，并接收用户自行有权记录的岗位链接、要点或本地资料。授权尚未确认的第三方 API、页面采集和自动点击发送未实现。

同一平台的登录、搜索和职位详情共用一个 Edge 窗口。已打开的入口会切换到原标签，首次访问其他入口会在同一窗口打开新标签。浏览器目录保存在本机，用于保留登录会话。

程序检查主文档的访问限制状态、地址、标题和常见验证提示。平台会话暂停时，可在原标签手动处理验证，再从管理界面点击「恢复平台会话」。验证仍存在时，恢复操作会聚焦到该标签并保持暂停。浏览器异常时，平台管理会显示官网入口。

Windows 原型启动命令如下。依赖 Playwright 和已安装的 Edge。

```powershell
python -m careeragent.platforms.browser boss --mode login
python -m careeragent.platforms.browser zhilian --mode search
```

真实账号登录、真实岗位投递与沟通要求由账号持有人操作。公开入口可访问性不等同于这些动作的实测。

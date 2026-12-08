# CareerAgent

CareerAgent 是运行在 Windows 本机的个人 AI 求职 Agent。它对 BOSS 直聘、智联招聘和本地 JD 进行统一筛选，为高匹配岗位准备草稿，并记录官网实际结果。平台能力与授权边界见 [平台可行性说明](docs/platforms.md)。

## Windows 启动

需要 Python 3.11 或更新版本。浏览器操作使用 Microsoft Edge。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run streamlit_app.py
```

工作台默认只监听本机。[打开工作台](http://127.0.0.1:8501)

## 四页工作流

1. 在 **个人资料** 上传 PDF、DOCX、TXT 或 Markdown 简历。应用解析教育、项目、实习和技能并推荐方向。同一简历组支持历史版本、下载和方向纠正。
2. 在 **系统设置** 打开平台官网，按需配置 DeepSeek、定时运行及授权来源。高级设置可管理运行记录、数据库备份及开发测试模式。
3. 在 **求职工作台** 粘贴 JD 并解析，核对后保存。可从系统设置预先配置已有授权的本地岗位 JSON，Agent 会读取新内容。岗位描述可先保存在本机，补齐官方详情链接后再进入审核。高级导入支持手动 JSON，开发测试模式提供模拟数据。
4. 启动 Agent。程序去重、硬筛、评分，选用简历和拟写招呼语，将符合条件且有官网来源的岗位加入 **待审核**。也可从岗位详情主动准备草稿。重新评估已有岗位在运行选项中设置。
5. 一次确认岗位、操作、简历和文案后打开对应官网。先核对站内历史，再人工操作。遇到验证时在原 Edge 标签处理，从 **系统设置 → 平台账号** 恢复。
6. 在 **求职进度** 选择岗位，登记核实后的官网结果。待核实状态保留操作占位。粘贴 HR 消息后应用自动生成分析、信号与回复建议，可纠正信号。面试提议经确认后入档。

## 配置和数据

- 配置示例在 [.env.example](.env.example) 和 [偏好 YAML](config/preferences.example.yaml)。API 配置覆盖顺序为进程环境变量、项目根目录 `.env`、本机界面保存值。启用 DeepSeek 后，已授权的 JD 与沟通要点会发往配置的 Base URL。简历摘要共享独立设置，默认关闭。
- 授权来源支持与 [示例 JSON](examples/jobs.synthetic.json) 同结构的 UTF-8 文件，每批 1–200 条，最大 2 MB。本地目录为 `data/authorized_jobs.json`。定时或手动执行时读取新内容，对已有岗位去重。当前官网搜索及结果核实通过人工完成。
- `data/` 保存 SQLite、简历、沟通、会话及迁移备份。偏好与 API 设置分别保存到 `config/preferences.yaml`、`config/deepseek.local.yaml`。可用 `CAREERAGENT_HOME` 隔离演示数据。
- 命令行运行支持 `python -m careeragent.runner run`、`watch` 和 `backup`。暂停在当前分析请求返回后生效。恢复路径见 [版本回退](docs/rollback.md)。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest -q --basetemp .pytest-run
$env:PYTHONPATH = (Get-Location).Path
.\.venv\Scripts\python.exe tests/ui_browser_smoke.py
```

[工作流改造清单](docs/workflow-refactor.md) · [设计体系](DESIGN.md) · [版本记录](CHANGELOG.md)

# CareerAgent

CareerAgent 是运行在本机的个人 AI 求职助手。它统一整理 BOSS 直聘和智联招聘的岗位，按求职偏好筛选，用 DeepSeek 或本地规则评分，并跟踪审核、投递、沟通及面试。

当前平台接入采用人工操作。Playwright 为两个官网分别打开可见浏览器并保留各自的本机会话。用户在官网登录、搜索、查看详情和发送，CareerAgent 接收用户整理的岗位资料、生成建议，并在用户核实后更新状态。常见验证或访问限制会触发该平台暂停。首次上手可以使用模拟岗位，无需招聘账号或 API Key。详见 [平台可行性](docs/platforms.md)。

## Windows 启动

需要 Python 3.11 或更新版本。平台官网窗口使用 Microsoft Edge。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run streamlit_app.py
```

在浏览器打开 [本地工作台](http://127.0.0.1:8501)。工作台默认只监听本机。用其他端口时，可在启动命令后附上 `--server.port 8502`。

## 第一次使用

1. 在 **岗位工作台 → 导入岗位 → 模拟岗位** 点击 **加载模拟岗位**，再点击 **启动分析**。分析在后台进行，可在 **分析选项** 中刷新结果。
2. 在 **简历知识库** 上传 PDF、DOCX、TXT 或 Markdown。通过相同名称上传新内容会生成新版本。选择适用方向可帮助 Agent 优先选用对应版本。图片型 PDF 请先转换为含文字的 PDF。
3. 在 **偏好与 API** 调整城市、地点、求职类型、学历条件和方向。
4. 如需 AI 评分和文案，填入 DeepSeek **模型名称**、**Base URL** 与 **API Key**，启用并测试连接。优先级为进程环境变量、项目根目录 `.env`、界面保存值。可参考 [.env.example](.env.example) 与 [偏好 YAML](config/preferences.example.yaml)。API 使用 [DeepSeek Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/) 的 JSON 响应。
5. 从 **平台管理** 打开平台官网并手动搜索和查看详情，再将有权记录的岗位要点和详情链接填入工作台。同一平台的登录、搜索和详情共用一个浏览器窗口，平台验证处理完后可以在原窗口恢复。也可导入 [示例 JSON](examples/jobs.synthetic.json) 同结构的 UTF-8 文件。批量导入最多 200 条。跨平台按公司、职位、城市和归一化的工作地点保守匹配，信息缺失时保留独立记录。
6. 选中岗位，生成并编辑招呼文案，选择渠道及简历版本，加入待审核。审核确认后，从官网窗口人工完成操作。先核对官网历史，再发送。结果明确后在 **待审核** 记录完成。遇到不确定结果时，保留 **等待官网结果**，核实后再选择完成或取消。
7. 在 **沟通与面试** 记录 HR 回复和自己的消息，生成可编辑后复制的回复建议，记录面试时间和结果。在岗位页保留接受或拒绝及理由，可选择是否将反馈计入方向权重。

## 本地调度与数据

- 在 **运行管理** 设置定时筛选间隔、暂停及恢复。分析只处理已导入岗位，每轮最多 30 个，优先分析新增、修订或配置变化后需重算的岗位。工作台运行且至少已打开一次时会启动定时检查。
- 需要独立调度时，保持 `.\.venv\Scripts\python.exe -m careeragent.runner watch` 运行。命令行单次运行使用 `python -m careeragent.runner run --limit 30`，也可加 `--force` 重算。两种触发共享任务锁。暂停会在当前分析请求返回后生效。
- 受控数据目录 `data/` 保存 SQLite、简历、沟通和面试数据、浏览器会话及迁移备份。本地配置是 `config/preferences.yaml`、`config/deepseek.local.yaml` 和可选的 `.env`。可用 `CAREERAGENT_HOME` 指向独立工作目录做演示或回退。
- 启用 DeepSeek 时，岗位和主动提交分析的沟通要点发往配置的 API。简历摘要共享默认关闭。开启后仅传有限的教育、技能与经历摘录，并尝试移除常见联系方式。发送前请确认 API 端点和输入内容适合共享。
- 在 **运行管理** 创建 SQLite 备份，或运行 `python -m careeragent.runner backup`。备份含个人数据，应与浏览器会话、API Key 实行同等的本地保管。回退流程见 [版本回退](docs/rollback.md)。

## 源码与测试

| 目录或文件 | 职责 |
| --- | --- |
| `careeragent/platforms/` | 双平台入口、Playwright 浏览器和会话状态 |
| `careeragent/agent.py`、`matching.py` | Agent 决策、硬筛、评分和重算 |
| `careeragent/llm.py`、`config.py` | DeepSeek 接口及本地配置 |
| `careeragent/storage.py`、`jobs.py`、`knowledge.py` | SQLite 迁移、备份及岗位、简历存储 |
| `careeragent/outreach.py`、`followup.py` | 审核、操作记录、沟通、面试和反馈学习 |
| `careeragent/ui/`、`runner.py` | Streamlit 界面、后台调度与日志 |
| `tests/`、`.github/workflows/test.yml` | 模拟测试及 GitHub Actions |

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest -q --basetemp .pytest-run
```

开发阶段见 [开发计划](docs/plan.md)，验证范围见 [测试报告](docs/test-report.md)，版本变动见 [CHANGELOG](CHANGELOG.md)。

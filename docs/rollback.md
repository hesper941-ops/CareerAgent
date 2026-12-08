# 版本回退和 SQLite 备份

SQLite 数据库位于 `data/careeragent.sqlite3`。启动时检查 `PRAGMA user_version`，旧结构由事务逐级迁移。在第一次更改已有数据库结构前，程序将原结构和数据复制到 `data/backups/schema-v<原版本>-<时间>-<标识>.sqlite3`。迁移失败会回滚。备份保留在本机。

| 应用标签 | SQLite 架构 |
| --- | --- |
| v0.3.0 | 1，简历 |
| v0.4.0 | 2，岗位与评分 |
| v0.5.0 | 3，审核、沟通、面试与反馈 |
| v1.0.0、v1.0.1 | 4，调度与操作日志 |
| v1.1.0 | 5，Agent 草稿快照和 HR 面试提议关联 |

1. 停止 Streamlit、调度进程和浏览器窗口。先用当前版本执行 `python -m careeragent.runner backup`，保留最新数据。
2. 用独立目录检出目标标签。在源代码目录以 PowerShell 执行以下命令。示例回退到 `v0.5.0`。

   ```powershell
   git worktree add --detach ..\CareerAgent-v0.5 v0.5.0
   Set-Location ..\CareerAgent-v0.5
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. 找到对应架构号的迁移前 SQLite 快照，复制到回退目录的 `data/careeragent.sqlite3`。例如回到 `v0.5.0` 时选择 `schema-v3-*.sqlite3`。可按需将偏好 YAML 复制到回退目录，检出旧版本时也可以使用新生成的空白数据库。
4. `v0.5.0` 可通过 `python -m pytest` 运行该历史版本测试。它早于 Streamlit 发布。若运行具有工作台的标签，在其目录执行 `python -m streamlit run streamlit_app.py --server.port 8502`。若设置了 `CAREERAGENT_HOME`，请指向回退测试目录。
5. 确定可用后再决定是否继续用旧版。快照仅包含拍摄时点的数据。要访问迁移后的新数据，请回到新版本和原数据目录。

不要使用降级 SQL 改写较新的数据库。程序遇到超出自身支持范围的数据库版本时会报错，避免旧代码误写数据。

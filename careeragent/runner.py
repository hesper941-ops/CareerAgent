import argparse
import json
import sqlite3
import time
from datetime import UTC, datetime, timedelta

from .agent import AnalysisAgent
from .config import Paths
from .intake import collect_authorized
from .jobs import Jobs
from .outreach import Outreach
from .storage import Database, utc_now

HEARTBEAT_TIMEOUT = timedelta(minutes=4)
DEFAULT_LIMIT = 30


class Tasks:
    def __init__(self, db: Database):
        self.db = db

    def settings(self) -> dict:
        return self.db.one("SELECT * FROM task_settings WHERE id=1")

    def update(self, *, paused: bool | None, enabled: bool, interval: int, now: datetime | None = None) -> None:
        if not 1 <= interval <= 10080:
            raise ValueError("执行间隔应为 1 到 10080 分钟。")
        now = now or datetime.now(UTC)
        with self.db.transaction() as conn:
            old = conn.execute("SELECT * FROM task_settings WHERE id=1").fetchone()
            paused = bool(old["paused"]) if paused is None else paused
            next_run = old["next_run_at"]
            if enabled and (next_run is None or old["interval_minutes"] != interval):
                next_run = (now + timedelta(minutes=interval)).isoformat(timespec="seconds")
            if not enabled:
                next_run = None
            conn.execute(
                """UPDATE task_settings SET paused=?, schedule_enabled=?, interval_minutes=?, next_run_at=?
                   WHERE id=1""", (paused, enabled, interval, next_run),
            )
            conn.execute(
                "INSERT INTO operation_logs (action, detail, created_at) VALUES (?, ?, ?)",
                ("task_settings", f"paused={bool(paused)} scheduled={bool(enabled)} interval={interval}", utc_now()),
            )

    def claim(self, trigger: str, now: datetime | None = None) -> int | None:
        now = now or datetime.now(UTC)
        stamp = now.isoformat(timespec="seconds")
        if trigger not in {"manual", "schedule"}:
            raise ValueError("任务触发类型无效。")
        with self.db.transaction() as conn:
            state = conn.execute("SELECT * FROM task_settings WHERE id=1").fetchone()
            conn.execute(
                """UPDATE task_runs SET status='interrupted', finished_at=?, summary=?
                   WHERE status='running' AND heartbeat_at<?""",
                (stamp, "上次运行中断，未完成的岗位可重新分析。",
                 (now - HEARTBEAT_TIMEOUT).isoformat(timespec="seconds")),
            )
            running = conn.execute("SELECT 1 FROM task_runs WHERE status='running'").fetchone()
            if running or state["paused"]:
                return None
            if trigger == "schedule":
                if not state["schedule_enabled"] or not state["next_run_at"] or state["next_run_at"] > stamp:
                    return None
                next_due = (now + timedelta(minutes=state["interval_minutes"])).isoformat(timespec="seconds")
                conn.execute("UPDATE task_settings SET next_run_at=? WHERE id=1", (next_due,))
            return conn.execute(
                "INSERT INTO task_runs (trigger, status, started_at, heartbeat_at) VALUES (?, 'running', ?, ?)",
                (trigger, stamp, stamp),
            ).lastrowid

    def set_paused(self, paused: bool) -> None:
        with self.db.transaction() as conn:
            conn.execute("UPDATE task_settings SET paused=? WHERE id=1", (paused,))
            conn.execute(
                "INSERT INTO operation_logs (action, detail, created_at) VALUES ('agent_pause', ?, ?)",
                ("已暂停" if paused else "已恢复", utc_now()),
            )

    def pulse(self, run_id: int) -> bool:
        with self.db.transaction() as conn:
            active = conn.execute(
                "UPDATE task_runs SET heartbeat_at=? WHERE id=? AND status='running'", (utc_now(), run_id)
            )
            paused = conn.execute("SELECT paused FROM task_settings WHERE id=1").fetchone()[0]
            return active.rowcount == 1 and not paused

    def finish(self, run_id: int, state: str, summary: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE task_runs SET status=?, finished_at=?, summary=? WHERE id=? AND status='running'",
                (state, utc_now(), summary, run_id),
            )

    def log(self, action: str, detail: str = "") -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO operation_logs (action, detail, created_at) VALUES (?, ?, ?)",
                (action, detail, utc_now()),
            )

    def history(self) -> list[dict]:
        return self.db.all("SELECT * FROM task_runs ORDER BY id DESC LIMIT 50")

    def logs(self) -> list[dict]:
        return self.db.all("SELECT * FROM operation_logs ORDER BY id DESC LIMIT 100")


def execute(
    db: Database, paths: Paths, run_id: int, *, force: bool = False, limit: int = DEFAULT_LIMIT,
) -> None:
    tasks = Tasks(db)
    state = "completed"
    summary = {"imported": 0, "analyzed": 0, "queued": 0, "offline_fallback": 0, "revised": 0, "remaining": 0}
    try:
        if not tasks.pulse(run_id):
            tasks.finish(run_id, "paused", "任务已暂停。")
            return
        agent, jobs = AnalysisAgent.load(db, paths), Jobs(db)
        try:
            summary["imported"] = collect_authorized(paths, jobs)
        except (OSError, ValueError):
            tasks.log("authorized_source_error", "授权岗位文件无法读取或未通过格式校验。")
        candidates = agent.candidates(jobs, force)
        key = agent.input_key
        for job in candidates[:limit]:
            if not tasks.pulse(run_id):
                state = "paused"
                break
            match = agent.score(job)
            if not tasks.pulse(run_id):
                state = "paused"
                break
            if jobs.save_analysis(job["id"], job["revision"], key, match):
                summary["analyzed"] += 1
                summary["offline_fallback"] += int(match.source == "fallback")
            else:
                summary["revised"] += 1
        summary["remaining"] = len(candidates) - summary["analyzed"]
        if state != "paused":
            summary["queued"] = Outreach(db).sync_recommendations(
                key, agent.resumes, agent.model, agent.settings.share_profile, limit,
                lambda: tasks.pulse(run_id),
            )
            if not tasks.pulse(run_id):
                state = "paused"
    except Exception as exc:
        tasks.finish(run_id, "failed", f"分析中止，异常类型 {type(exc).__name__}。")
        return
    tasks.finish(run_id, state, json.dumps(summary))


def watch(db: Database, paths: Paths, interval_seconds: float = 10) -> None:
    tasks = Tasks(db)
    while True:
        try:
            run_id = tasks.claim("schedule")
            if run_id is not None:
                execute(db, paths, run_id)
        except (OSError, sqlite3.Error):
            # The next tick can recover from temporary database locks or I/O errors.
            pass
        time.sleep(interval_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description="CareerAgent 本地任务管理")
    parser.add_argument("command", choices=("run", "watch", "backup"))
    parser.add_argument("--force", action="store_true", help="重新评估已评分的岗位")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    args = parser.parse_args()
    if not 1 <= args.limit <= 200:
        parser.error("--limit 应为 1 到 200。")
    paths = Paths.local()
    db = Database(paths.db)
    db.initialize()
    tasks = Tasks(db)
    if args.command == "backup":
        print(db.backup())
    elif args.command == "watch":
        print("本地调度运行中。使用 Ctrl+C 停止。", flush=True)
        try:
            watch(db, paths)
        except KeyboardInterrupt:
            pass
    else:
        run_id = tasks.claim("manual")
        if run_id is None:
            parser.exit(2, "任务处于暂停状态，或已有分析任务运行中。\n")
        execute(db, paths, run_id, force=args.force, limit=args.limit)
        result = db.one("SELECT status, summary FROM task_runs WHERE id=?", (run_id,))
        print(f"{result['status']} {result['summary']}")
        if result["status"] == "failed":
            raise SystemExit(1)


if __name__ == "__main__":
    main()

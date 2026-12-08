import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

MIGRATIONS = (
    (
        """CREATE TABLE resumes (
            id INTEGER PRIMARY KEY, label TEXT NOT NULL, version INTEGER NOT NULL,
            filename TEXT NOT NULL, digest TEXT NOT NULL, content BLOB NOT NULL,
            profile TEXT NOT NULL, directions TEXT NOT NULL, created_at TEXT NOT NULL,
            UNIQUE(label, version), UNIQUE(label, digest)
        )""",
    ),
    (
        """CREATE TABLE jobs (
            id INTEGER PRIMARY KEY, signature TEXT NOT NULL, title TEXT NOT NULL,
            company TEXT NOT NULL, city TEXT NOT NULL, area TEXT NOT NULL,
            employment TEXT NOT NULL, education TEXT NOT NULL, jd TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL
        )""",
        "CREATE INDEX jobs_signature ON jobs(signature)",
        """CREATE TABLE job_sources (
            id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
            platform TEXT NOT NULL, source_key TEXT NOT NULL, url TEXT NOT NULL,
            imported_at TEXT NOT NULL, UNIQUE(platform, source_key)
        )""",
        "CREATE INDEX sources_job ON job_sources(job_id)",
        """CREATE TABLE analyses (
            job_id INTEGER PRIMARY KEY REFERENCES jobs(id), revision INTEGER NOT NULL,
            input_key TEXT NOT NULL, state TEXT NOT NULL, score INTEGER NOT NULL,
            reason TEXT NOT NULL, direction TEXT NOT NULL, source TEXT NOT NULL,
            flags TEXT NOT NULL, created_at TEXT NOT NULL
        )""",
    ),
    (
        """CREATE TABLE applications (
            id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
            source_id INTEGER NOT NULL REFERENCES job_sources(id), url TEXT NOT NULL,
            resume_id INTEGER REFERENCES resumes(id), kind TEXT NOT NULL, message TEXT NOT NULL,
            status TEXT NOT NULL, job_revision INTEGER NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(job_id, kind), CHECK(kind IN ('greet', 'apply')),
            CHECK(status IN ('pending', 'approved', 'in_progress', 'sent', 'cancelled'))
        )""",
        """CREATE TABLE application_events (
            id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL REFERENCES applications(id),
            status TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL
        )""",
        """CREATE TABLE messages (
            id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
            direction TEXT NOT NULL CHECK(direction IN ('hr', 'me')), content TEXT NOT NULL,
            signal TEXT NOT NULL CHECK(signal IN ('positive', 'neutral', 'negative')),
            analysis TEXT NOT NULL DEFAULT '', suggestion TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )""",
        """CREATE TABLE interviews (
            id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
            stage TEXT NOT NULL, scheduled_at TEXT, note TEXT NOT NULL, created_at TEXT NOT NULL
        )""",
        """CREATE TABLE feedback (
            id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
            decision TEXT NOT NULL CHECK(decision IN ('accept', 'reject')),
            direction TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL
        )""",
        "CREATE INDEX messages_job ON messages(job_id, id)",
        "CREATE INDEX interviews_job ON interviews(job_id, id)",
        "CREATE INDEX feedback_job ON feedback(job_id, id)",
    ),
    (
        """CREATE TABLE task_settings (
            id INTEGER PRIMARY KEY CHECK(id=1), paused INTEGER NOT NULL,
            schedule_enabled INTEGER NOT NULL, interval_minutes INTEGER NOT NULL, next_run_at TEXT
        )""",
        "INSERT INTO task_settings VALUES (1, 0, 0, 60, NULL)",
        """CREATE TABLE task_runs (
            id INTEGER PRIMARY KEY, trigger TEXT NOT NULL, status TEXT NOT NULL, started_at TEXT NOT NULL,
            heartbeat_at TEXT NOT NULL, finished_at TEXT, summary TEXT NOT NULL DEFAULT ''
        )""",
        "CREATE UNIQUE INDEX single_active_task ON task_runs(status) WHERE status='running'",
        """CREATE TABLE operation_logs (
            id INTEGER PRIMARY KEY, action TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL
        )""",
    ),
    (
        "ALTER TABLE applications ADD COLUMN agent_key TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE messages ADD COLUMN interview_hint TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE interviews ADD COLUMN source_message_id INTEGER REFERENCES messages(id)",
        "CREATE UNIQUE INDEX interview_message ON interviews(source_message_id) WHERE source_message_id IS NOT NULL",
    ),
)


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise ValueError("数据库版本较新。请使用对应程序版本，或在其他目录打开迁移前备份。")
            has_tables = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchone()
            if version < len(MIGRATIONS) and (version or has_tables):
                self.backup(f"schema-v{version}")
            for next_version, statements in enumerate(MIGRATIONS[version:], start=version + 1):
                for statement in statements:
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version={next_version}")

    def backup(self, label: str = "manual") -> Path:
        folder = self.path.parent / "backups"
        folder.mkdir(exist_ok=True)
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        destination = folder / f"{label}-{timestamp}-{uuid.uuid4().hex[:8]}.sqlite3"
        try:
            with self.connect() as source, Database(destination).connect() as target:
                source.backup(target)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        return destination

    def all(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, args)]

    def one(self, sql: str, args: tuple = ()) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(sql, args).fetchone()
            return dict(row) if row is not None else None

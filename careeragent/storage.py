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

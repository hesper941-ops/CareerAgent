import json
from collections import defaultdict
from datetime import datetime

from .hr_analysis import SIGNALS, analyze_hr
from .llm import JSONModel
from .storage import Database, utc_now

STAGES = {
    "ongoing": "沟通中",
    "scheduled": "已约面试",
    "interviewed": "已面试",
    "offer": "已收到 Offer",
    "rejected": "未通过",
    "withdrawn": "已退出",
}

def suggest_reply(job: dict, messages: list[dict], model: JSONModel | None) -> tuple[str, str, str]:
    result = analyze_hr(job, messages, model)
    return result.analysis, result.reply, result.signal


class Followup:
    def __init__(self, db: Database):
        self.db = db

    def add_message(self, job_id: int, direction: str, content: str, signal: str = "neutral") -> int:
        content = content.strip()
        if direction not in {"hr", "me"} or signal not in SIGNALS or not 0 < len(content) <= 5000:
            raise ValueError("请填写有效的沟通方向、信号及 1 到 5000 字的消息。")
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO messages (job_id, direction, content, signal, created_at) VALUES (?, ?, ?, ?, ?)",
                (job_id, direction, content, signal if direction == "hr" else "neutral", utc_now()),
            )
            return cursor.lastrowid

    def messages(self, job_id: int) -> list[dict]:
        return self.db.all("SELECT * FROM messages WHERE job_id=? ORDER BY id", (job_id,))

    def record_hr(self, job: dict, content: str, model: JSONModel | None) -> int:
        message_id = self.add_message(job["id"], "hr", content)
        self.analyze_message(job, message_id, model)
        return message_id

    def analyze_message(self, job: dict, message_id: int, model: JSONModel | None) -> None:
        history = [row for row in self.messages(job["id"]) if row["id"] <= message_id]
        if not history or history[-1]["id"] != message_id or history[-1]["direction"] != "hr":
            raise ValueError("HR 消息不属于当前岗位。")
        result = analyze_hr(job, history, model)
        with self.db.transaction() as conn:
            conn.execute(
                """UPDATE messages SET signal=CASE WHEN signal='neutral' THEN ? ELSE signal END,
                   analysis=?, suggestion=?, interview_hint=? WHERE id=? AND analysis=''""",
                (result.signal, result.analysis, result.reply,
                 json.dumps(result.interview, ensure_ascii=False) if result.interview else "", message_id),
            )

    def save_suggestion(self, message_id: int, analysis: str, reply: str) -> None:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE messages SET analysis=?, suggestion=? WHERE id=? AND direction='hr'",
                (analysis, reply, message_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("HR 消息不存在。")

    def set_signal(self, message_id: int, signal: str) -> None:
        if signal not in SIGNALS:
            raise ValueError("沟通信号无效。")
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE messages SET signal=? WHERE id=? AND direction='hr'", (signal, message_id)
            )
            if cursor.rowcount != 1:
                raise ValueError("HR 消息不存在。")

    def add_interview(
        self, job_id: int, stage: str, scheduled_at: datetime | None, note: str,
        *, source_message_id: int | None = None,
    ) -> int:
        if stage not in STAGES:
            raise ValueError("面试进度无效。")
        if stage == "scheduled" and (scheduled_at is None or scheduled_at.utcoffset() is None):
            raise ValueError("请输入面试日期、时间和时区。")
        if scheduled_at is not None and scheduled_at.utcoffset() is None:
            raise ValueError("面试时间需要时区。")
        with self.db.transaction() as conn:
            if source_message_id is not None:
                source = conn.execute(
                    """SELECT 1 FROM messages WHERE id=? AND job_id=? AND direction='hr' AND interview_hint<>''""",
                    (source_message_id, job_id),
                ).fetchone()
                if not source:
                    raise ValueError("面试提议不属于当前岗位。")
                if conn.execute("SELECT 1 FROM interviews WHERE source_message_id=?", (source_message_id,)).fetchone():
                    raise ValueError("这条面试提议已经确认。")
            return conn.execute(
                """INSERT INTO interviews (job_id, stage, scheduled_at, note, created_at, source_message_id)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (job_id, stage, scheduled_at.isoformat() if scheduled_at else None, note.strip()[:1500],
                 utc_now(), source_message_id),
            ).lastrowid

    def interviews(self, job_id: int) -> list[dict]:
        return self.db.all("SELECT * FROM interviews WHERE job_id=? ORDER BY id DESC", (job_id,))

    def add_feedback(self, job_id: int, decision: str, direction: str, reason: str) -> None:
        reason, direction = reason.strip(), direction.strip()
        if decision not in {"accept", "reject"} or not 0 < len(reason) <= 1200 or len(direction) > 120:
            raise ValueError("请选择接受或拒绝，并填写 1 到 1200 字的原因。")
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO feedback (job_id, decision, direction, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                (job_id, decision, direction, reason, utc_now()),
            )

    def feedback(self, job_id: int) -> list[dict]:
        return self.db.all("SELECT * FROM feedback WHERE job_id=? ORDER BY id DESC", (job_id,))

    def weights(self) -> dict[str, float]:
        weights = defaultdict(float)
        feedback = self.db.all(
            "SELECT * FROM feedback f WHERE id=(SELECT MAX(t.id) FROM feedback t WHERE t.job_id=f.job_id)"
        )
        for row in feedback:
            if row["direction"]:
                weights[row["direction"]] += 3 if row["decision"] == "accept" else -3
        for table, column, effects in (
            ("messages", "signal", {"positive": 1, "negative": -1}),
            ("interviews", "stage", {"scheduled": 1, "interviewed": 2, "offer": 4, "rejected": -2}),
        ):
            only_hr = "AND t.direction='hr'" if table == "messages" else ""
            rows = self.db.all(
                f"""SELECT x.{column} AS outcome, a.direction FROM {table} x
                    JOIN analyses a ON a.job_id=x.job_id
                    WHERE x.id=(SELECT MAX(t.id) FROM {table} t WHERE t.job_id=x.job_id {only_hr})"""
            )
            for row in rows:
                if row["direction"] and row["outcome"] in effects:
                    weights[row["direction"]] += effects[row["outcome"]]
        return {key: max(-10, min(10, value)) for key, value in weights.items() if value}

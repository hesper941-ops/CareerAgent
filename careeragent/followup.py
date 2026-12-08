import re
from collections import defaultdict
from datetime import datetime

from .knowledge import redact_contact
from .llm import JSONModel, LLMError
from .storage import Database, utc_now

STAGES = {
    "ongoing": "沟通中",
    "scheduled": "已约面试",
    "interviewed": "已面试",
    "offer": "已收到 Offer",
    "rejected": "未通过",
    "withdrawn": "已退出",
}
SIGNALS = {"neutral": "未判断 / 中性", "positive": "积极", "negative": "明确拒绝"}


def suggest_reply(job: dict, messages: list[dict], model: JSONModel | None) -> tuple[str, str, str]:
    if not messages or messages[-1]["direction"] != "hr":
        raise ValueError("请先记录 HR 的最新消息。")
    text = messages[-1]["content"]
    if model:
        try:
            result = model.complete(
                '分析 HR 关注点和下一步，并起草中文回复。不要替用户承诺到岗时间、薪资或个人资料。'
                'json 格式 {"analysis": "...", "reply": "...", "signal": "neutral"}。',
                {
                    "title": redact_contact(job["title"]),
                    "messages": [
                        {"direction": row["direction"], "content": redact_contact(row["content"])[:1000]}
                        for row in messages[-6:]
                    ],
                },
            )
            analysis, reply, signal = (result.get(key) for key in ("analysis", "reply", "signal"))
            if (
                isinstance(analysis, str) and 0 < len(analysis.strip()) <= 800
                and isinstance(reply, str) and 0 < len(reply.strip()) <= 800
                and isinstance(signal, str) and signal in SIGNALS
            ):
                return analysis.strip(), reply.strip(), signal
        except LLMError:
            pass
    if re.search(r"不合适|未通过|暂不考虑|停止招聘|岗位已关闭", text):
        return "HR 表示当前流程无法继续。", "谢谢您的反馈，也感谢您抽时间沟通。祝招聘顺利！", "negative"
    if re.search(r"面试|约个时间|方便参加", text):
        return (
            "HR 提到面试或时间安排，需确认具体时段和形式。",
            "您好，感谢邀请！请问可选的面试时间、面试形式和需要提前准备的材料有哪些？",
            "positive",
        )
    if re.search(r"到岗|实习多久|每周|实习时长", text):
        return (
            "HR 在确认到岗或实习安排，发送前请补充自己的实际情况。",
            "您好，谢谢您的回复。我会确认实际到岗日期、每周出勤天数和可实习时长后回复您，也想了解岗位的要求。",
            "neutral",
        )
    return "请确认 HR 的具体问题和下一步。", "您好，谢谢您的回复！请问您希望我补充哪些信息？", "neutral"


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

    def add_interview(self, job_id: int, stage: str, scheduled_at: datetime | None, note: str) -> int:
        if stage not in STAGES:
            raise ValueError("面试进度无效。")
        if stage == "scheduled" and (scheduled_at is None or scheduled_at.utcoffset() is None):
            raise ValueError("请输入面试日期、时间和时区。")
        if scheduled_at is not None and scheduled_at.utcoffset() is None:
            raise ValueError("面试时间需要时区。")
        with self.db.transaction() as conn:
            return conn.execute(
                """INSERT INTO interviews (job_id, stage, scheduled_at, note, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (job_id, stage, scheduled_at.isoformat() if scheduled_at else None, note.strip()[:1500], utc_now()),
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

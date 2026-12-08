import re
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from .knowledge import redact_contact
from .llm import JSONModel, LLMError

BEIJING = ZoneInfo("Asia/Shanghai")
SIGNALS = {"neutral": "未判断 / 中性", "positive": "积极", "negative": "明确拒绝"}
INTERVIEW = re.compile(r"面试|interview", re.I)
REJECTION = re.compile(r"不合适|未通过|暂不考虑|停止招聘|岗位已关闭|无法安排面试")


@dataclass(frozen=True)
class HRAnalysis:
    analysis: str
    reply: str
    signal: str
    interview: dict | None = None


def explicit_interview_time(text: str) -> str:
    days = r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})(?:日)?"
    match = re.search(days + r"\s*(上午|下午|晚上)?\s*(\d{1,2})[:：点](\d{2})", text)
    if not match:
        return ""
    year, month, day, period, hour, minute = match.groups()
    try:
        hour = int(hour)
        if period in ("下午", "晚上") and hour < 12:
            hour += 12
        return datetime(int(year), int(month), int(day), hour, int(minute), tzinfo=BEIJING).isoformat()
    except ValueError:
        return ""


def analyze_hr(job: dict, messages: list[dict], model: JSONModel | None) -> HRAnalysis:
    if not messages or messages[-1]["direction"] != "hr":
        raise ValueError("请先记录 HR 的最新消息。")
    text = messages[-1]["content"]
    mentions_interview = INTERVIEW.search(text) and not REJECTION.search(text)
    interview = {"scheduled_at": explicit_interview_time(text), "note": ""} if mentions_interview else None
    if model:
        try:
            result = model.complete(
                '分析最后一条 HR 消息，起草中文回复。不要替用户承诺薪资、时间或提供联系方式。'
                '面试提议仅在 HR 提到安排时返回，日期时间须给完整 ISO 8601 含时区或空字符串。'
                'json 格式 {"analysis":"", "reply":"", "signal":"neutral", '
                '"interview":{"scheduled_at":"","note":""}}。signal 请用 positive、neutral 或 negative。',
                {
                    "title": redact_contact(job["title"]),
                    "received_at": messages[-1].get("created_at"),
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
                hint = result.get("interview")
                if interview is not None and isinstance(hint, dict):
                    raw_date, note = hint.get("scheduled_at"), hint.get("note")
                    if not interview["scheduled_at"] and isinstance(raw_date, str) and len(raw_date) <= 40:
                        try:
                            value = datetime.fromisoformat(raw_date)
                            has_day = re.search(r"\d{1,2}[月/-]\d{1,2}|今天|明天|后天|星期|周[一二三四五六日天]|周末", text)
                            has_time = re.search(r"\d{1,2}[:：]\d{2}|\d{1,2}点", text)
                            if value.utcoffset() is not None and has_day and has_time:
                                interview["scheduled_at"] = value.astimezone(BEIJING).isoformat()
                        except ValueError:
                            pass
                    if isinstance(note, str):
                        interview["note"] = note.strip()[:500]
                return HRAnalysis(analysis.strip(), reply.strip(), signal, interview)
        except LLMError:
            pass
    if REJECTION.search(text):
        return HRAnalysis("HR 表示当前流程无法继续。", "谢谢您的反馈，也感谢您抽时间沟通。祝招聘顺利！", "negative")
    if interview:
        return HRAnalysis(
            "HR 提到面试或时间安排，需确认具体时段和形式。",
            "您好，感谢邀请！请问可选的面试时间、面试形式和需要提前准备的材料有哪些？",
            "positive", interview,
        )
    if re.search(r"到岗|实习多久|每周|实习时长", text):
        return HRAnalysis(
            "HR 在确认到岗或实习安排，发送前请补充自己的实际情况。",
            "您好，谢谢您的回复。我会确认实际到岗日期、每周出勤天数和可实习时长后回复您，也想了解岗位的要求。",
            "neutral",
        )
    return HRAnalysis("请确认 HR 的具体问题和下一步。", "您好，谢谢您的回复！请问您希望我补充哪些信息？", "neutral")

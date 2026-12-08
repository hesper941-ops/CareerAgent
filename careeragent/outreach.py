from .jobs import Jobs, platform_for_url
from .knowledge import Knowledge, redact_contact
from .llm import JSONModel, LLMError
from .matching import contains, profile_evidence
from .storage import Database, utc_now

ACTIONS = {"greet": "沟通", "apply": "投递"}
STATUSES = {
    "pending": "待审核", "approved": "已批准", "in_progress": "等待官网结果",
    "sent": "已确认完成", "cancelled": "已取消",
}
SNAPSHOT = ("source_id", "resume_id", "kind", "message", "url", "job_revision", "agent_key")
AUTO_WITHDRAWAL = "匹配或偏好已更新，Agent 移出待审核。"


def validate_details(kind: str, resume_id: int | None, message: str) -> str:
    if kind not in ACTIONS:
        raise ValueError("操作类型未知。")
    message = message.strip()
    if len(message) > 1500 or (kind == "greet" and not message):
        raise ValueError("沟通文案应非空，最多 1500 字。")
    if kind == "apply" and resume_id is None:
        raise ValueError("请为投递选择一个简历版本。")
    return message


def choose_resume(job: dict, resumes: list[dict], direction: str) -> dict | None:
    def relevance(resume: dict) -> tuple[int, int]:
        tags = resume["directions"]
        text = job["title"] + "\n" + job["jd"]
        score = 10 * (bool(direction) and direction in tags)
        score += sum(1 for tag in tags if contains(text, tag))
        return score, resume["id"]

    return max(resumes, key=relevance, default=None)


def draft_message(
    job: dict, resume: dict | None, model: JSONModel | None, share_profile: bool,
) -> str:
    if model:
        try:
            data = model.complete(
                '以候选人身份写两三句中文招呼语，结合岗位和已提供的真实经历。'
                '缺少个人经历时仅表达兴趣和询问。json 格式 {"message": "..."}。',
                {
                    "title": redact_contact(job["title"]),
                    "jd": redact_contact(job["jd"])[:5000],
                    "profile": profile_evidence([resume], 1) if resume and share_profile else [],
                },
            )
            message = data.get("message")
            if isinstance(message, str) and 0 < len(message.strip()) <= 600:
                return message.strip()
        except LLMError:
            pass
    detail = ""
    if resume:
        skill = redact_contact(resume["profile"].get("skills", "")).splitlines()[:1]
        if skill and skill[0].strip():
            detail = f"我的相关技能包括{skill[0].strip()[:65]}。"
    return f"您好，我对贵公司的{job['title']}岗位感兴趣。{detail}请问这个岗位目前还在招聘吗？谢谢！"


class Outreach:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _event(conn, application_id: int, state: str, note: str = "") -> None:
        conn.execute(
            "INSERT INTO application_events (application_id, status, note, created_at) VALUES (?, ?, ?, ?)",
            (application_id, state, note, utc_now()),
        )

    def draft(
        self, job_id: int, source_id: int, kind: str, resume_id: int | None, message: str,
        job_revision: int,
    ) -> int:
        message = validate_details(kind, resume_id, message)
        with self.db.transaction() as conn:
            source = conn.execute(
                """SELECT s.url, j.revision FROM job_sources s JOIN jobs j ON j.id=s.job_id
                   WHERE s.id=? AND s.job_id=?""", (source_id, job_id),
            ).fetchone()
            if source is None:
                raise ValueError("请选择该岗位的有效来源。")
            platform_for_url(source["url"])
            if job_revision != source["revision"]:
                raise ValueError("岗位信息已更新，请重新查看后生成草稿。")
            if resume_id is not None and not conn.execute(
                "SELECT 1 FROM resumes WHERE id=?", (resume_id,)
            ).fetchone():
                raise ValueError("简历版本不存在。")
            existing = conn.execute(
                "SELECT id, status FROM applications WHERE job_id=? AND kind=?", (job_id, kind)
            ).fetchone()
            now = utc_now()
            if existing:
                if existing["status"] not in {"pending", "cancelled"}:
                    raise ValueError("这个岗位已有同类操作。请先核对审核或平台结果。")
                application_id = existing["id"]
                conn.execute(
                    """UPDATE applications SET source_id=?, url=?, resume_id=?, message=?,
                       status='pending', agent_key='', job_revision=?, updated_at=? WHERE id=?""",
                    (source_id, source["url"], resume_id, message, job_revision, now, application_id),
                )
            else:
                application_id = conn.execute(
                    """INSERT INTO applications (job_id, source_id, url, resume_id, kind, message,
                                                  status, job_revision, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
                    (job_id, source_id, source["url"], resume_id, kind, message, job_revision, now, now),
                ).lastrowid
            self._event(conn, application_id, "pending")
        return application_id

    def begin_handoff(
        self, reviewed: dict, *, kind: str, source_id: int, resume_id: int | None,
        message: str, input_key: str,
    ) -> dict:
        """Approve the displayed contents and reserve the manual handoff in one transaction."""
        message = validate_details(kind, resume_id, message)
        with self.db.transaction() as conn:
            row = conn.execute(
                """SELECT a.*, j.revision FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.id=?""",
                (reviewed["id"],),
            ).fetchone()
            if row is None or row["status"] not in {"pending", "approved"}:
                raise ValueError("操作已经进入求职进度，请在原记录核对结果。")
            if any(reviewed.get(key) != row[key] for key in SNAPSHOT):
                raise ValueError("草稿已更新，请重新查看并确认。")
            if row["revision"] != row["job_revision"] or (row["agent_key"] and row["agent_key"] != input_key):
                raise ValueError("岗位或匹配条件有变化，请先更新草稿。")
            if row["agent_key"] and not conn.execute(
                """SELECT 1 FROM analyses a WHERE a.job_id=? AND a.revision=? AND a.input_key=?
                   AND a.state='recommended' AND COALESCE((SELECT decision FROM feedback
                       WHERE job_id=a.job_id ORDER BY id DESC LIMIT 1), '')<>'reject'""",
                (row["job_id"], row["job_revision"], input_key),
            ).fetchone():
                raise ValueError("这条岗位已移出推荐，请重新查看后再准备。")
            source = conn.execute(
                "SELECT * FROM job_sources WHERE id=? AND job_id=?", (source_id, row["job_id"])
            ).fetchone()
            if not source or platform_for_url(source["url"]) != source["platform"]:
                raise ValueError("请选择该岗位的有效官网来源。")
            if source_id == row["source_id"] and source["url"] != row["url"]:
                raise ValueError("官网来源已更新，请重新准备草稿后确认。")
            if resume_id is not None and not conn.execute(
                "SELECT 1 FROM resumes WHERE id=?", (resume_id,)
            ).fetchone():
                raise ValueError("简历版本不存在。")
            if conn.execute(
                "SELECT 1 FROM applications WHERE job_id=? AND kind=? AND id<>?",
                (row["job_id"], kind, row["id"]),
            ).fetchone():
                raise ValueError("这个岗位已有同类操作，请在求职进度核对。")
            conn.execute(
                """UPDATE applications SET source_id=?, url=?, kind=?, resume_id=?, message=?,
                   updated_at=?, status='in_progress' WHERE id=?""",
                (source_id, source["url"], kind, resume_id, message, utc_now(), row["id"]),
            )
            self._event(conn, row["id"], "in_progress", "用户已确认岗位、简历和内容，等待核实官网结果。")
            return {"job_id": row["job_id"], "platform": source["platform"], "url": source["url"]}

    def sync_recommendations(
        self, input_key: str, resumes: list[dict], model: JSONModel | None,
        share_profile: bool, limit: int, keep_running,
    ) -> int:
        with self.db.transaction() as conn:
            expired = conn.execute(
                """SELECT p.id FROM applications p
                   JOIN analyses a ON a.job_id=p.job_id
                   JOIN jobs j ON j.id=a.job_id AND j.revision=a.revision
                   WHERE p.status='pending' AND p.agent_key<>'' AND a.input_key=?
                   AND (a.state<>'recommended' OR (SELECT decision FROM feedback
                       WHERE job_id=j.id ORDER BY id DESC LIMIT 1)='reject')""",
                (input_key,),
            ).fetchall()
            for row in expired:
                conn.execute(
                    "UPDATE applications SET status='cancelled', updated_at=? WHERE id=?", (utc_now(), row["id"])
                )
                self._event(conn, row["id"], "cancelled", AUTO_WITHDRAWAL)
        rows = self.db.all(
            """SELECT j.*, a.direction FROM analyses a JOIN jobs j ON j.id=a.job_id AND j.revision=a.revision
               WHERE a.input_key=? AND a.state='recommended'
               AND EXISTS (SELECT 1 FROM job_sources s WHERE s.job_id=j.id AND s.url<>'')
               AND COALESCE((SELECT decision FROM feedback WHERE job_id=j.id ORDER BY id DESC LIMIT 1), '')<>'reject'
               AND NOT EXISTS (SELECT 1 FROM applications p WHERE p.job_id=j.id AND NOT (
                    p.agent_key<>'' AND ((p.status='pending' AND (p.agent_key<>? OR p.job_revision<>j.revision))
                    OR (p.status='cancelled' AND (SELECT note FROM application_events
                        WHERE application_id=p.id ORDER BY id DESC LIMIT 1)=?))))
               ORDER BY a.score DESC, j.id DESC LIMIT ?""",
            (input_key, input_key, AUTO_WITHDRAWAL, limit),
        )
        count = 0
        for job in rows:
            if not keep_running():
                break
            source = next((row for row in Jobs(self.db).sources(job["id"]) if row["url"]), None)
            if not source:
                continue
            resume = choose_resume(job, resumes, job["direction"])
            message = draft_message(job, resume, model, share_profile)
            if not keep_running():
                break
            count += self._queue_recommendation(job, source, resume, message, input_key)
        return count

    def _queue_recommendation(self, job: dict, source: dict, resume: dict | None, message: str, key: str) -> int:
        with self.db.transaction() as conn:
            still_eligible = conn.execute(
                """SELECT 1 FROM analyses a JOIN jobs j ON j.id=a.job_id AND j.revision=a.revision
                   WHERE j.id=? AND j.revision=? AND a.input_key=? AND a.state='recommended'
                   AND COALESCE((SELECT decision FROM feedback WHERE job_id=j.id ORDER BY id DESC LIMIT 1),'')
                       <> 'reject'""",
                (job["id"], job["revision"], key),
            ).fetchone()
            if not still_eligible:
                return 0
            existing = conn.execute("SELECT * FROM applications WHERE job_id=?", (job["id"],)).fetchall()
            now = utc_now()
            resume_id = resume["id"] if resume else None
            kind = "apply" if source["platform"] == "zhilian" and resume_id else "greet"
            if existing:
                row = existing[0]
                if len(existing) != 1 or not row["agent_key"]:
                    return 0
                latest_event = conn.execute(
                    "SELECT note FROM application_events WHERE application_id=? ORDER BY id DESC LIMIT 1", (row["id"],)
                ).fetchone()
                withdrawn = row["status"] == "cancelled" and latest_event and latest_event["note"] == AUTO_WITHDRAWAL
                stale = row["status"] == "pending" and (
                    row["agent_key"] != key or row["job_revision"] != job["revision"]
                )
                if not (withdrawn or stale):
                    return 0
                ident = row["id"]
                conn.execute(
                    """UPDATE applications SET source_id=?, url=?, kind=?, resume_id=?, message=?,
                       job_revision=?, agent_key=?, updated_at=?, status='pending' WHERE id=?""",
                    (source["id"], source["url"], kind, resume_id, message, job["revision"], key, now, ident),
                )
            else:
                ident = conn.execute(
                    """INSERT INTO applications (job_id, source_id, url, kind, resume_id, message, status,
                                                 job_revision, agent_key, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)""",
                    (job["id"], source["id"], source["url"], kind, resume_id, message, job["revision"], key, now, now),
                ).lastrowid
            self._event(conn, ident, "pending", "Agent 根据匹配结果准备草稿。")
            return 1

    def applications(self) -> list[dict]:
        return self.db.all(
            """SELECT a.*, j.title, j.company, j.revision, s.platform, r.label, r.version
               FROM applications a JOIN jobs j ON j.id=a.job_id
               JOIN job_sources s ON s.id=a.source_id LEFT JOIN resumes r ON r.id=a.resume_id
               ORDER BY a.id DESC"""
        )

    def events(self, application_id: int) -> list[dict]:
        return self.db.all(
            "SELECT status, note, created_at FROM application_events WHERE application_id=? ORDER BY id DESC",
            (application_id,),
        )

    def transition(
        self, application_id: int, state: str, *, confirmed: bool, note: str = "",
        reviewed: dict | None = None, sent_message: str | None = None,
    ) -> None:
        prior_states = {
            "approved": {"pending"},
            "in_progress": {"approved"},
            "sent": {"in_progress"},
            "cancelled": {"pending", "approved", "in_progress"},
        }
        if not confirmed or state not in prior_states:
            raise ValueError("需要明确确认该操作。")
        note = note.strip()[:1500]
        with self.db.transaction() as conn:
            row = conn.execute(
                """SELECT a.*, j.revision FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.id=?""",
                (application_id,),
            ).fetchone()
            if row is None or row["status"] not in prior_states[state]:
                raise ValueError("操作状态已变化，请刷新后核对。")
            if state in {"approved", "in_progress"}:
                if row["job_revision"] != row["revision"]:
                    raise ValueError("岗位信息已更新，请取消旧草稿并重新审核。")
                snapshot_fields = ("source_id", "resume_id", "message", "url", "job_revision")
                if reviewed is None or any(reviewed.get(name) != row[name] for name in snapshot_fields):
                    raise ValueError("草稿已更新，请重新查看内容后确认。")
            if state == "cancelled" and row["status"] == "in_progress" and not note:
                raise ValueError("请填写在官网核实尚未沟通或投递的结果。")
            conn.execute(
                "UPDATE applications SET status=?, updated_at=? WHERE id=?", (state, utc_now(), application_id)
            )
            self._event(conn, application_id, state, note)
            if state == "sent" and row["kind"] == "greet":
                content = row["message"] if sent_message is None else sent_message.strip()
                if not 0 < len(content) <= 5000:
                    raise ValueError("请填写实际发送的招呼文案，最多 5000 字。")
                conn.execute(
                    """INSERT INTO messages (job_id, direction, content, signal, created_at)
                       VALUES (?, 'me', ?, 'neutral', ?)""",
                    (row["job_id"], content, utc_now()),
                )


def prepare_draft(
    jobs: Jobs, knowledge: Knowledge, job_id: int, model: JSONModel | None, share_profile: bool,
) -> tuple[int | None, str]:
    job = jobs.get(job_id)
    analysis = jobs.db.one("SELECT direction FROM analyses WHERE job_id=? AND revision=?", (job_id, job["revision"]))
    resume = choose_resume(job, knowledge.versions(latest=True), analysis["direction"] if analysis else "")
    return (resume["id"] if resume else None), draft_message(job, resume, model, share_profile)

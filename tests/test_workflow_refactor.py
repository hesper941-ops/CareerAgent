import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from careeragent import storage
from careeragent.agent import AnalysisAgent
from careeragent.config import Paths, Preferences
from careeragent.followup import Followup
from careeragent.intake import parse_jd
from careeragent.jobs import Jobs
from careeragent.knowledge import Knowledge
from careeragent.matching import resume_directions
from careeragent.outreach import Outreach
from careeragent.runner import Tasks, execute
from careeragent.storage import Database

FIXTURE = Path(__file__).parents[1] / "examples" / "jobs.synthetic.json"


@pytest.mark.usefixtures("configured_preferences")
def test_authorized_intake_ranks_and_drafts_once(tmp_path):
    paths = Paths(tmp_path)
    db = Database(paths.db)
    db.initialize()
    feed = paths.data / "authorized_jobs.json"
    feed.write_bytes(FIXTURE.read_bytes())
    knowledge = Knowledge(db)
    resume = knowledge.add(
        "模拟", "sample.txt", "技能：ROS2、STM32、嵌入式".encode(), [],
        recommend=lambda profile: resume_directions(profile, ("机器人开发", "嵌入式开发")),
    )
    assert "嵌入式开发" in resume["directions"]
    tasks = Tasks(db)
    execute(db, paths, tasks.claim("manual"))
    assert len(Jobs(db).catalog()) == 2
    first = json.loads(tasks.history()[0]["summary"])
    assert (first["imported"], first["queued"]) == (2, 2)
    outreach = Outreach(db)
    assert all(row["status"] == "pending" and row["resume_id"] == resume["id"] for row in outreach.applications())
    execute(db, paths, tasks.claim("manual"))
    again = json.loads(tasks.history()[0]["summary"])
    assert again["imported"] == again["queued"] == 0
    assert len(outreach.applications()) == 2

    row = next(item for item in outreach.applications() if item["kind"] == "greet")
    agent = AnalysisAgent.load(db, paths)

    def begin():
        try:
            outreach.begin_handoff(
                row, kind="greet", source_id=row["source_id"], resume_id=resume["id"],
                message="用户核对后修改的文案。", input_key=agent.input_key,
            )
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: begin(), range(2)))
    assert sorted(results) == [False, True]
    saved = next(item for item in outreach.applications() if item["id"] == row["id"])
    assert saved["status"] == "in_progress" and saved["message"] == "用户核对后修改的文案。"
    assert not Followup(db).messages(row["job_id"])
    outreach.transition(row["id"], "sent", confirmed=True, sent_message="实际发送的文案。")
    assert Followup(db).messages(row["job_id"])[0]["content"] == "实际发送的文案。"


@pytest.mark.usefixtures("configured_preferences")
def test_local_jd_requires_source_before_review(tmp_path):
    paths = Paths(tmp_path)
    db = Database(paths.db)
    db.initialize()
    jobs = Jobs(db)
    parsed = parse_jd(
        "机器人算法实习生\n模拟实验室\n城市：深圳\n工作地点：南山科技园\n学历要求：本科\n使用 ROS2 与 SLAM。", None
    )
    ident = jobs.import_batch([parsed])[0]
    tasks = Tasks(db)
    execute(db, paths, tasks.claim("manual"))
    assert jobs.catalog()[0]["state"] == "recommended"
    assert not Outreach(db).applications()
    jobs.attach_source(ident, "https://www.zhipin.com/job_detail/CAREERAGENT_DEMO_LINK.html")
    execute(db, paths, tasks.claim("manual"))
    assert Outreach(db).applications()[0]["status"] == "pending"


@pytest.mark.usefixtures("configured_preferences")
def test_only_automatically_withdrawn_drafts_can_return(tmp_path):
    paths = Paths(tmp_path)
    db = Database(paths.db)
    db.initialize()
    Jobs(db).import_batch(json.loads(FIXTURE.read_text(encoding="utf-8")))
    outreach, tasks = Outreach(db), Tasks(db)
    execute(db, paths, tasks.claim("manual"))
    manual = outreach.applications()[0]
    outreach.transition(manual["id"], "cancelled", confirmed=True, note="用户退回")
    previous = Preferences.load(paths)
    replace(previous, min_score=100).save(paths)
    execute(db, paths, tasks.claim("manual"))
    assert {row["status"] for row in outreach.applications()} == {"cancelled"}
    previous.save(paths)
    execute(db, paths, tasks.claim("manual"))
    states = {row["id"]: row["status"] for row in outreach.applications()}
    assert states[manual["id"]] == "cancelled" and list(states.values()).count("pending") == 1


def test_hr_analysis_and_confirm_once(tmp_path):
    db = Database(Paths(tmp_path).db)
    db.initialize()
    jobs = Jobs(db)
    job_id = jobs.import_batch(json.loads(FIXTURE.read_text("utf-8")))[0]
    memory = Followup(db)

    class Model:
        def complete(self, _prompt, data):
            assert "[手机]" in data["messages"][-1]["content"]
            return {
                "analysis": "建议核对地点。", "reply": "请问是线上面试吗？", "signal": "positive",
                "interview": {"scheduled_at": "2026-12-21T08:14:00+08:00", "note": "线上技术面试"},
            }

    message_id = memory.record_hr(
        jobs.get(job_id), "邀请您于 2026年12月11日 14:20 面试。手机号 13800138000", Model(),
    )
    row = memory.messages(job_id)[0]
    proposal = json.loads(row["interview_hint"])
    assert proposal["scheduled_at"] == "2026-12-11T14:20:00+08:00"
    assert row["signal"] == "positive" and "线上" in row["suggestion"]
    assert memory.interviews(job_id) == []
    memory.set_signal(message_id, "neutral")
    when = datetime.fromisoformat(proposal["scheduled_at"])
    memory.add_interview(job_id, "scheduled", when, proposal["note"], source_message_id=message_id)
    with pytest.raises(ValueError, match="已经确认"):
        memory.add_interview(job_id, "scheduled", when, proposal["note"], source_message_id=message_id)
    assert memory.messages(job_id)[0]["signal"] == "neutral"


def test_v4_to_v5_retains_historical_content(tmp_path, monkeypatch):
    old, current = storage.MIGRATIONS[:-1], storage.MIGRATIONS
    monkeypatch.setattr(storage, "MIGRATIONS", old)
    paths = Paths(tmp_path)
    db = Database(paths.db)
    db.initialize()
    jobs = Jobs(db)
    ident = jobs.import_batch(json.loads(FIXTURE.read_text("utf-8")))[0]
    source = jobs.sources(ident)[0]
    resume = Knowledge(db).add("旧简历", "old.txt", b"old profile", [])
    aid = Outreach(db).draft(ident, source["id"], "greet", resume["id"], "历史文案", 1)
    with db.transaction() as conn:
        conn.execute("UPDATE applications SET status='approved' WHERE id=?", (aid,))
        conn.execute(
            "INSERT INTO messages(job_id,direction,content,signal,created_at) VALUES (?,'hr','历史回复','neutral','x')",
            (ident,),
        )
        conn.execute(
            "INSERT INTO interviews(job_id,stage,note,created_at) VALUES (?,'interviewed','历史面试','x')", (ident,)
        )
    monkeypatch.setattr(storage, "MIGRATIONS", current)
    db.initialize()
    backup = next((paths.data / "backups").glob("schema-v4-*.sqlite3"))
    assert Database(backup).one("PRAGMA user_version")["user_version"] == 4
    row = Outreach(db).applications()[0]
    assert (row["status"], row["message"], row["agent_key"]) == ("approved", "历史文案", "")
    assert Followup(db).messages(ident)[0]["content"] == "历史回复"
    assert Followup(db).interviews(ident)[0]["note"] == "历史面试"
    assert Knowledge(db).get(resume["id"])["content"] == b"old profile"
    Outreach(db).begin_handoff(
        row, kind="greet", source_id=row["source_id"], resume_id=resume["id"],
        message=row["message"], input_key="current",
    )
    assert Outreach(db).applications()[0]["status"] == "in_progress"

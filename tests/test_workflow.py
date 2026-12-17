import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from careeragent.config import Paths, Preferences
from careeragent.followup import Followup, suggest_reply
from careeragent.jobs import Jobs
from careeragent.knowledge import Knowledge
from careeragent.matching import analyze
from careeragent.outreach import Outreach, prepare_draft
from careeragent.storage import Database


@pytest.fixture
def workflow(tmp_path, configured_preferences):
    db = Database(tmp_path / "workflow.sqlite3")
    db.initialize()
    jobs = Jobs(db)
    data = json.loads((Path(__file__).parents[1] / "examples" / "jobs.synthetic.json").read_text("utf-8"))
    job_id, duplicate, _ = jobs.import_batch(data)
    assert job_id == duplicate
    job = jobs.get(job_id)
    pref = Preferences.load(Paths(tmp_path))
    jobs.save_analysis(job_id, job["revision"], "initial", analyze(job, pref, []))
    return db, jobs, job


def test_confirmation_snapshot_and_cross_source_duplicates(workflow):
    db, jobs, job = workflow
    knowledge = Knowledge(db)
    resume = knowledge.add(
        "仿真履历", "模拟.txt", "技能：Python、Isaac Lab".encode(), ["强化学习运动控制"]
    )
    suggested, body = prepare_draft(jobs, knowledge, job["id"], None, False)
    assert suggested == resume["id"] and "Python" in body
    outreach = Outreach(db)
    boss, zhilian = jobs.sources(job["id"])
    aid = outreach.draft(job["id"], boss["id"], "apply", resume["id"], body, job["revision"])
    original = outreach.applications()[0]
    outreach.draft(job["id"], boss["id"], "apply", resume["id"], body + "更新", job["revision"])
    with pytest.raises(ValueError, match="草稿已更新"):
        outreach.transition(aid, "approved", confirmed=True, reviewed=original)
    draft = outreach.applications()[0]
    with pytest.raises(ValueError):
        outreach.transition(aid, "in_progress", confirmed=True, reviewed=draft)
    with pytest.raises(ValueError):
        outreach.transition(aid, "approved", confirmed=False, reviewed=draft)
    outreach.transition(aid, "approved", confirmed=True, reviewed=draft)

    def attempt():
        try:
            outreach.transition(aid, "in_progress", confirmed=True, reviewed=draft)
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.submit(attempt), pool.submit(attempt)
        assert sorted([first.result(), second.result()]) == [False, True]
    with pytest.raises(ValueError, match="官网核实"):
        outreach.transition(aid, "cancelled", confirmed=True)
    outreach.transition(aid, "sent", confirmed=True)
    with pytest.raises(ValueError, match="已有同类操作"):
        outreach.draft(job["id"], zhilian["id"], "apply", resume["id"], "", job["revision"])
    assert [event["status"] for event in outreach.events(aid)][:3] == ["sent", "in_progress", "approved"]


def test_feedback_interview_and_hr_signals(workflow):
    db, jobs, job = workflow
    memory = Followup(db)
    direction = jobs.catalog()[0]["direction"]
    assert direction
    memory.add_feedback(job["id"], "accept", direction, "运动控制方向匹配")
    memory.add_feedback(job["id"], "reject", "", "通勤过长，方向偏好不变")
    assert memory.weights() == {}
    assert len(memory.feedback(job["id"])) == 2
    message_id = memory.add_message(job["id"], "hr", "请问明早方便面试吗？")
    analysis, reply, signal = suggest_reply(job, memory.messages(job["id"]), None)
    assert signal == "positive" and "时间" in reply
    memory.save_suggestion(message_id, analysis, reply)
    assert memory.messages(job["id"])[-1]["suggestion"] == reply
    assert memory.weights() == {}
    memory.set_signal(message_id, signal)
    with pytest.raises(ValueError):
        memory.add_interview(job["id"], "scheduled", None, "")
    date = datetime(2026, 12, 9, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    memory.add_interview(job["id"], "scheduled", date, "线上一面")
    memory.add_interview(job["id"], "offer", None, "收到录用通知")
    assert memory.interviews(job["id"])[0]["stage"] == "offer"
    assert memory.interviews(job["id"])[1]["scheduled_at"].endswith("+08:00")
    assert memory.weights() == {direction: 5}


def test_confirmed_greeting_records_message(workflow):
    db, jobs, job = workflow
    outreach = Outreach(db)
    source = jobs.sources(job["id"])[0]
    aid = outreach.draft(job["id"], source["id"], "greet", None, "您好，我对这个岗位感兴趣。", job["revision"])
    draft = outreach.applications()[0]
    outreach.transition(aid, "approved", confirmed=True, reviewed=draft)
    outreach.transition(aid, "in_progress", confirmed=True, reviewed=draft)
    assert Followup(db).messages(job["id"]) == []
    outreach.transition(aid, "sent", confirmed=True)
    assert Followup(db).messages(job["id"])[0]["content"] == draft["message"]

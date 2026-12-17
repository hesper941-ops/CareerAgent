import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from careeragent.agent import AnalysisAgent
from careeragent.config import Paths
from careeragent.jobs import Jobs
from careeragent.runner import Tasks, execute
from careeragent.storage import Database


def test_schedule_due_pause_and_exclusivity(tmp_path):
    db = Database(tmp_path / "runner.sqlite3")
    db.initialize()
    tasks = Tasks(db)
    base = datetime(2026, 12, 8, 2, tzinfo=UTC)
    tasks.update(paused=False, enabled=True, interval=10, now=base)
    assert tasks.claim("schedule", base + timedelta(minutes=9)) is None
    due = base + timedelta(minutes=10)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(tasks.claim, "schedule", due)
        second = pool.submit(tasks.claim, "schedule", due)
        claims = [first.result(), second.result()]
    assert sum(value is not None for value in claims) == 1
    active = next(value for value in claims if value is not None)
    assert tasks.claim("manual", due) is None
    tasks.update(paused=True, enabled=True, interval=10, now=due)
    assert tasks.claim("manual", due) is None
    assert not tasks.pulse(active)
    tasks.finish(active, "paused", "paused")
    tasks.update(paused=False, enabled=True, interval=10, now=due)
    assert tasks.claim("schedule", due) is None
    first_run = tasks.claim("manual", due)
    second_run = tasks.claim("manual", due + timedelta(minutes=5))
    assert first_run != second_run
    assert tasks.history()[1]["status"] == "interrupted"


@pytest.mark.usefixtures("configured_preferences")
def test_execute_caches_and_reports_updates(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    db = Database(paths.db)
    db.initialize()
    sample = json.loads((Path(__file__).parents[1] / "examples" / "jobs.synthetic.json").read_text("utf-8"))
    jobs, tasks = Jobs(db), Tasks(db)
    jobs.import_batch(sample)
    run = tasks.claim("manual")
    execute(db, paths, run)
    assert all(job["state"] == "recommended" for job in jobs.catalog())
    assert json.loads(tasks.history()[0]["summary"])["analyzed"] == 2
    execute(db, paths, tasks.claim("manual"))
    assert json.loads(tasks.history()[0]["summary"])["analyzed"] == 0

    original = AnalysisAgent.score

    def pause_mid_analysis(self, job):
        tasks.update(paused=True, enabled=False, interval=1)
        return original(self, job)

    monkeypatch.setattr(AnalysisAgent, "score", pause_mid_analysis)
    execute(db, paths, tasks.claim("manual"), force=True)
    assert tasks.history()[0]["status"] == "paused"
    assert json.loads(tasks.history()[0]["summary"])["analyzed"] == 0

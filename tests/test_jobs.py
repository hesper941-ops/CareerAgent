import json
from pathlib import Path

import pytest

from careeragent.config import Paths, Preferences
from careeragent.jobs import Jobs
from careeragent.matching import analyze
from careeragent.storage import Database


@pytest.fixture
def sample(tmp_path):
    db = Database(tmp_path / "jobs.sqlite3")
    db.initialize()
    sample_file = Path(__file__).resolve().parents[1] / "examples" / "jobs.synthetic.json"
    data = json.loads(sample_file.read_text(encoding="utf-8"))
    return Jobs(db), data, Preferences.load(Paths(tmp_path))


def test_cross_platform_dedupe_and_same_platform_variants(sample):
    jobs, items, _ = sample
    items[1]["area"] = "深圳市南山区科技园"
    one, duplicate, second = jobs.import_batch(items)
    assert one == duplicate and one != second
    assert {row["platform"] for row in jobs.sources(one)} == {"boss", "zhilian"}
    url = items[0]["url"] + "?ka=x&securityId=simulation"
    assert jobs.import_batch([items[0] | {"url": url}]) == [one]
    distinct = jobs.import_batch([items[0] | {"url": url.replace("DEMO_ROBOT", "DEMO_NEW")}])
    assert distinct != [one]
    assert len(jobs.catalog()) == 3


def test_import_is_atomic_and_hard_filters_take_priority(sample):
    jobs, items, pref = sample
    with pytest.raises(ValueError):
        jobs.import_batch([items[0], items[1] | {"url": "https://example.invalid"}])
    assert jobs.catalog() == []
    job_id = jobs.import_batch([items[0]])[0]
    job = jobs.get(job_id)
    model = object()
    assert analyze(job | {"city": "广州"}, pref, [], model).state == "filtered"
    assert analyze(job | {"employment": "社招正式"}, pref, [], model).state == "filtered"
    assert analyze(job | {"education": "硕士及以上"}, pref, [], model).state == "filtered"
    assert analyze(job | {"jd": "仅限应届毕业生"}, pref, [], model).state == "filtered"
    assert analyze(job | {"area": ""}, pref, []).state == "review"
    assert analyze(job | {"area": "南山区"}, pref, []).state == "review"
    assert analyze(job, pref, []).state == "recommended"


def test_model_validation_and_stale_results(sample):
    jobs, items, pref = sample
    job_id = jobs.import_batch([items[0]])[0]
    job = jobs.get(job_id)

    class Model:
        def __init__(self, score):
            self.score = score

        def complete(self, _instruction, data):
            assert data["experience"] == []
            assert "url" not in data["job"]
            return {"score": self.score, "reason": "有运动控制项目", "direction": "机器人算法"}

    match = analyze(job, pref, [], Model(82), weights={"机器人算法": 4})
    assert (match.score, match.source) == (86, "deepseek")
    assert analyze(job, pref, [], Model(150)).source == "fallback"
    assert jobs.save_analysis(job_id, job["revision"], "test-key", match)
    assert jobs.catalog()[0]["state"] == "recommended"
    jobs.import_batch([items[0] | {"jd": "补充岗位描述"}])
    assert jobs.catalog()[0]["state"] is None
    assert not jobs.save_analysis(job_id, job["revision"], "test-key", match)

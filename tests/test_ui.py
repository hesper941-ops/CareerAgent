import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from careeragent.config import Paths
from careeragent.jobs import Jobs
from careeragent.outreach import Outreach
from careeragent.storage import Database

APP = Path(__file__).parents[1] / "streamlit_app.py"


def labeled(widgets, label):
    return next(widget for widget in widgets if widget.label == label)


def test_dashboard_mock_workflow(tmp_path, monkeypatch):
    monkeypatch.setenv("CAREERAGENT_HOME", str(tmp_path))
    app = AppTest.from_file(str(APP), default_timeout=12).run()
    assert not app.exception
    db = Database(Paths(tmp_path).db)
    sample = APP.parent / "examples/jobs.synthetic.json"
    Jobs(db).import_batch(json.loads(sample.read_text(encoding="utf-8")))
    app.run()
    assert not app.exception
    assert len(Jobs(db).catalog()) == 2
    labeled(app.button, "生成个性化招呼语").click().run()
    assert not app.exception
    labeled(app.button, "加入待审核").click().run()
    assert not app.exception
    assert len(Outreach(db).applications()) == 1
    labeled(app.radio, "工作台").set_value("待审核").run()
    assert not app.exception
    labeled(app.checkbox, "我已核对平台、职位、文案和简历版本").check()
    labeled(app.button, "批准草稿").click().run()
    assert Outreach(db).applications()[0]["status"] == "approved"
    labeled(app.checkbox, "我会先核对官网操作历史，再逐项人工操作").check()
    labeled(app.button, "开始人工操作").click().run()
    assert Outreach(db).applications()[0]["status"] == "in_progress"
    labeled(app.checkbox, "我已在官网核实本次沟通或投递成功").check()
    labeled(app.button, "记录完成").click().run()
    assert not app.exception
    assert Outreach(db).applications()[0]["status"] == "sent"
    app = AppTest.from_file(str(APP), default_timeout=12).run()
    for page in ("投递记录", "沟通与面试", "简历知识库", "平台管理", "偏好与 API", "运行管理"):
        labeled(app.radio, "工作台").set_value(page).run()
        assert not app.exception, page

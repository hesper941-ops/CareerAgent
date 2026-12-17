import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from careeragent.config import Paths
from careeragent.jobs import Jobs
from careeragent.outreach import Outreach
from careeragent.runner import Tasks, execute
from careeragent.storage import Database

APP = Path(__file__).parents[1] / "streamlit_app.py"


def labeled(widgets, label):
    return next(widget for widget in widgets if widget.label == label)


def test_dashboard_mock_workflow(tmp_path, monkeypatch, configured_preferences):
    monkeypatch.setenv("CAREERAGENT_HOME", str(tmp_path))
    app = AppTest.from_file(str(APP), default_timeout=15).run()
    assert not app.exception
    paths = Paths(tmp_path)
    db = Database(paths.db)
    sample = APP.parent / "examples/jobs.synthetic.json"
    Jobs(db).import_batch(json.loads(sample.read_text(encoding="utf-8")))
    execute(db, paths, Tasks(db).claim("manual"))
    app.run()
    assert not app.exception
    assert len(Jobs(db).catalog()) == 2
    outreach = Outreach(db)
    assert len(outreach.applications()) == 2
    selected = outreach.applications()[0]["id"]
    labeled(app.button, "确认并打开官网").click().run()
    assert next(row["status"] for row in outreach.applications() if row["id"] == selected) == "in_progress"
    assert labeled(app.radio, "工作台").value == "求职进度"
    labeled(app.selectbox, "核实的官网结果").set_value("已核实成功")
    labeled(app.button, "登记官网结果").click().run()
    assert next(row["status"] for row in outreach.applications() if row["id"] == selected) == "sent"
    app = AppTest.from_file(str(APP), default_timeout=15).run()
    nav = labeled(app.radio, "工作台")
    assert nav.options == ["求职工作台", "求职进度", "个人资料", "系统设置"]
    for page in ("求职进度", "个人资料", "系统设置"):
        labeled(app.radio, "工作台").set_value(page).run()
        assert not app.exception, page

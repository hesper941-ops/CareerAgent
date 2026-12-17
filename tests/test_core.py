import io
import json
import sqlite3
from dataclasses import replace

import httpx
import pytest
from docx import Document

from careeragent import storage
from careeragent.config import DeepSeekSettings, Paths, Preferences
from careeragent.knowledge import Knowledge, extract_resume, redact_contact
from careeragent.llm import DeepSeek, LLMError
from careeragent.storage import Database


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "data" / "careeragent.sqlite3")
    database.initialize()
    return database


def test_preferences_and_api_settings(tmp_path, monkeypatch):
    for key in ("MODEL", "BASE_URL", "API_KEY"):
        monkeypatch.delenv("DEEPSEEK_" + key, raising=False)
    paths = Paths(tmp_path)
    defaults = Preferences.load(paths)
    assert not defaults.cities and not defaults.directions
    saved = replace(defaults, cities=("广州",), min_score=75)
    saved.save(paths)
    assert Preferences.load(paths) == saved
    settings = DeepSeekSettings("custom-model", "https://example.invalid/v1/", "x", True)
    settings.save(paths, "local-fake")
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=env-file-fake\n", encoding="utf-8")
    assert DeepSeekSettings.load(paths).api_key == "env-file-fake"
    monkeypatch.setenv("DEEPSEEK_API_KEY", "env-fake")
    effective = DeepSeekSettings.load(paths)
    assert (effective.api_key, effective.model, effective.base_url) == (
        "env-fake", "custom-model", "https://example.invalid/v1",
    )
    assert "env-fake" not in repr(effective)
    with pytest.raises(ValueError):
        DeepSeekSettings(base_url="https://user:password@example.invalid")


def test_resume_parse_and_versions(db):
    doc = Document()
    doc.add_heading("项目经历")
    doc.add_paragraph("ROS2 导航")
    doc.add_heading("专业技能")
    doc.add_paragraph("C++、Python")
    buffer = io.BytesIO()
    doc.save(buffer)
    profile = extract_resume("preview.docx", buffer.getvalue())
    assert profile.projects == "ROS2 导航"
    assert profile.skills == "C++、Python"
    store = Knowledge(db)
    row = store.add("机器人", "简历.docx", buffer.getvalue(), ["机器人算法"])
    assert row["version"] == 1
    assert store.add("机器人", "重复.docx", buffer.getvalue(), [])["id"] == row["id"]
    second = store.add("机器人", "简历.md", "# 技能\nPython".encode(), [])
    assert second["version"] == 2
    assert len(store.versions()) == 2
    assert store.versions(latest=True)[0]["id"] == second["id"]
    assert redact_contact("手机号 13800138000 demo@example.invalid") == "手机号 [手机] [邮箱]"
    with pytest.raises(ValueError):
        extract_resume("broken.pdf", b"broken")


def test_sqlite_backup_migration_and_rollback(db, monkeypatch):
    initial = len(storage.MIGRATIONS)
    Knowledge(db).add("演示", "preview.txt", b"Python", [])
    monkeypatch.setattr(storage, "MIGRATIONS", storage.MIGRATIONS + ((
        "CREATE TABLE later (id INTEGER PRIMARY KEY)",
    ),))
    db.initialize()
    backup = next((db.path.parent / "backups").glob("schema-v*.sqlite3"))
    older = Database(backup)
    assert older.one("PRAGMA user_version")["user_version"] == initial
    assert Knowledge(older).versions()[0]["label"] == "演示"
    monkeypatch.setattr(storage, "MIGRATIONS", storage.MIGRATIONS + ((
        "CREATE TABLE partial (id INTEGER PRIMARY KEY)", "INVALID SQL",
    ),))
    with pytest.raises(sqlite3.DatabaseError):
        db.initialize()
    assert db.one("SELECT name FROM sqlite_master WHERE name='partial'") is None
    assert db.one("PRAGMA user_version")["user_version"] == initial + 1


def test_deepseek_json_output_and_no_redirect():
    counts = []

    def respond(request):
        counts.append(request.url.path)
        payload = json.loads(request.content)
        assert request.headers["Authorization"] == "Bearer test-key"
        assert payload["response_format"]["type"] == "json_object"
        assert payload["model"] == "test-model"
        if len(counts) == 1:
            return httpx.Response(200, json={"choices": [{"message": {"content": "   "}}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"score": 78}'}}]})

    settings = DeepSeekSettings("test-model", "https://example.invalid/v1", "test-key", True)
    model = DeepSeek(settings, httpx.MockTransport(respond))
    assert model.complete("json score", {"jd": "模拟岗位"}) == {"score": 78}
    assert counts == ["/v1/chat/completions"] * 2
    blocked = DeepSeek(settings, httpx.MockTransport(
        lambda _: httpx.Response(307, headers={"location": "https://elsewhere.invalid"})
    ))
    with pytest.raises(LLMError, match="307"):
        blocked.complete("json", {})

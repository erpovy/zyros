from types import SimpleNamespace

import pytest

from zyros.memory import Memory, memory_context
from zyros.studio import Studio
from zyros.tasks import TaskCenter
from zyros.tools.registry import Registry


@pytest.fixture
def mem(tmp_path):
    memory = Memory(tmp_path / "memory.db")
    yield memory
    memory.close()


def test_persistent_preferences_are_scoped_and_deduplicated(tmp_path):
    path = tmp_path / "m.db"
    m = Memory(path)
    sid = m.current_session_id
    m.preferences(sid, "  ÇIKTI  biçimi ", "PDF")
    m.preferences(sid, "çıktı biçimi", "Excel")
    m.close()
    m = Memory(path)
    try:
        assert m.preferences(sid) == [{"key": "çıktı biçimi", "value": "Excel"}]
        assert m.facts() == []
        other = m.create_session("Başka")["id"]
        assert m.preferences(other) == [] and "Excel" not in m.prompt_block()
        with pytest.raises(ValueError):
            m.preferences(sid, "format", "CSV")
        m.switch_session(sid)
        assert "Excel" in m.prompt_block()
        m.delete_session(sid)
        assert not m._db.execute("SELECT * FROM preferences").fetchall()
    finally:
        m.close()


@pytest.mark.parametrize("key,value", [("", "a"), ("a", ""), ("a"*61, "x"), ("a","x"*301), (True, "b")])
def test_limits(mem, key, value):
    with pytest.raises(ValueError):
        mem.preferences(1, key, value)
    assert not mem.preferences(1)


def test_capacity_and_relevance(mem):
    for i in range(20):
        mem.preferences(1, f"ayar {i}", "katalog" if i == 9 else "çıktı")
    with pytest.raises(ValueError):
        mem.preferences(1, "limit", "x")
    assert len(mem.preferences(1)) == 20
    with memory_context("katalog oluştur"):
        block = mem.prompt_block()
        assert "katalog" in block and block.count("ayar ") == 6
    mem.preferences(1, "ayar 9", "değişti")
    assert len(mem.preferences(1)) == 20


def test_tools_obey_confirmation(mem):
    reg = Registry()
    mem.register(reg)
    reg.execute("set_project_preference", {"key": "dil", "value": "Türkçe"}, lambda _: True)
    reg.execute("forget_project_preference", {"key": "dil"}, lambda _: False)
    assert "Türkçe" in reg.execute("project_preferences", {}, lambda _: True)
    reg.execute("forget_project_preference", {"key": "dil"}, lambda _: True)
    assert not mem.preferences(1)


def test_summary_scope_and_no_payloads(mem, tmp_path):
    center = TaskCenter(tmp_path)
    steps = [{"tool": name, "args": {"text": "gizli"}} for name in ("web_export", "workflow_bundle")]
    for status in ("done", "done", "done", "paused"):
        job = center.create("gizli", 1, steps=steps)
        center.start(job)
        center.finish(status, "gizli")
    assert not center.project_summary(2, True)
    assert "önerisi" not in center.project_summary(1)
    summary = center.project_summary(1, True)
    assert "3 kez" in summary and job.id in summary and "gizli" not in summary
    mem.workflow_context = lambda sid: center.project_summary(sid, True)
    assert job.id not in mem.prompt_block()
    with memory_context("devam et"):
        assert job.id in mem.prompt_block()
        mem.create_session("Yeni")
        assert job.id not in mem.prompt_block()


def test_studio_edit_and_remove(mem, tmp_path):
    app = SimpleNamespace(memory=mem, center=TaskCenter(tmp_path), automation=SimpleNamespace(learning_enabled=False))
    studio = Studio(app)
    data = {"session": 1, "operation": "save", "key": "format", "value": "xlsx"}
    assert studio.action("preferences", data)["items"][0]["value"] == "xlsx"
    data["value"] = "pdf"
    assert studio.action("preferences", data)["items"] == [{"key": "format", "value": "pdf"}]
    data["operation"] = "remove"
    assert studio.action("preferences", data)["items"] == []


def test_deleted_project_id_is_not_reused(mem):
    old = mem.current_session_id
    mem.delete_session(old)
    assert mem.current_session_id != old
    with pytest.raises(ValueError):
        mem.preferences(old, "hedef", "eski")
    latest = mem.create_session()["id"]
    mem.delete_session(latest)
    assert mem.create_session()["id"] > latest


def test_project_history_only_relevant_user_messages(mem):
    mem.log("user", "Katalog fotoğrafları")
    sid = mem.create_session()["id"]
    mem.log("assistant", "Katalog fiyat")
    mem.log("user", "Katalog yazdır")
    mem.log("user", "Katalog fiyat listesi")
    mem.log("user", "Katalog fiyat listesi")
    mem.log("user", "Katalog hazırla")
    with memory_context("Katalog hazırla"):
        results = mem.project_history("katalog fiyat")
    assert [r["text"] for r in results] == ["Katalog fiyat listesi", "Katalog yazdır"]
    mem.delete_session(sid)
    assert mem.project_history("fiyat") == []

"""Masaüstü köprüsünden araç çağrısına kadar görev merkezi bütünleşme testleri."""
import json
import re
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from zyros import app, mcp_client, prefs
from zyros.__main__ import HudApi
from zyros.permissions import Permissions
from zyros.tasks import TaskCenter, failure, register_workflow, validate_steps
from zyros.tools import system
from zyros.tools.registry import Tool, schema


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    z = app.Zyros(lambda *a: None, voice=False)
    z.brain = SimpleNamespace(label="Test", reset=lambda: None, respond=lambda text, emit: "Yanıt " + text)
    z.confirm = lambda q: True
    z.registry.on_input = None
    system.register(z.registry)
    z._register_selection_tool()
    z.automation.register(z.registry)
    register_workflow(z.registry, z.dispatch)
    api = HudApi()
    api._zyros = z
    try:
        yield api
    finally:
        z.shutdown()


def test_studio_builtin_read(desktop, tmp_path):
    from openpyxl import Workbook
    z = desktop._zyros
    skills = app.SkillManager(app.settings.skills_dir, z.registry, z.confirm, builtin_root=app.BUILTIN_SKILLS_DIR)
    skills.load_all()
    p = tmp_path / "sales.xlsx"
    w = Workbook()
    w.active.append(["Ürün", "Ürün"])
    w.active.append([1, 2])
    w.save(p)
    data = z.studio.select([p])
    desktop.studio_action("run", data)
    z.studio.pool.shutdown()
    result = desktop.studio_action("list", {})[0]["result"]
    assert "1 bulgu" in result and "HATA" not in result, result


def finished(api, job):
    z = api._zyros
    assert z.busy.acquire(timeout=6), "İş kuyruğu kilitli kaldı"
    z.busy.release()
    return next(r for r in api.task_action("list") if r["id"] == job)


def test_pause_queue_resume_and_cancel(desktop):
    z = desktop._zyros
    entered = threading.Event()
    resume = threading.Event()
    calls = []

    def step(value):
        calls.append(value)
        entered.set()
        assert resume.wait(5)
        return "tamam"

    z.registry.add(Tool("step", "", schema({"value": {"type": "integer"}}), step))
    job = z.dispatch("İki adım", [{"tool": "step", "args": {"value": n}} for n in (1, 2)])
    assert entered.wait(3)
    try:
        second = z.submit("Sonraki komut")
        removed = z.submit("İptal edilecek komut")
        assert desktop.task_action("pause", job)
        assert desktop.task_action("pause", second)
        assert desktop.task_action("cancel", removed)
        assert z.center.status(removed)["status"] == "cancelled"
    finally:
        resume.set()
    row = finished(desktop, job)
    assert row["status"] == "paused" and row["cursor"] == 1
    assert calls == [1]
    assert desktop.task_action("resume", job) == job
    assert finished(desktop, job)["status"] == "done"
    assert calls == [1, 2]
    desktop.task_action("resume", second)
    assert finished(desktop, second)["result"] == "Yanıt Sonraki komut"
    with pytest.raises(ValueError):
        desktop.task_action("resume", job)


def test_restarting_does_not_replay_automatically(tmp_path):
    first = TaskCenter(tmp_path)
    job = first.create("Devam", 1, steps=[{"tool": "wait", "args": {"seconds": 1}}])
    first.start(job)
    attached = first.create("Dosya", 1, attachments=[{"path": "gizli.png"}])
    other = first.create("Bekliyor", 2)
    db = TaskCenter(tmp_path)
    assert db.status(job.id)["status"] == "interrupted"
    assert db.status(other.id)["status"] == "interrupted"
    with pytest.raises(ValueError):
        db.resume(job.id, 2)
    with pytest.raises(ValueError):
        db.resume(attached.id, 1)
    assert db.resume(job.id, 1).title == "Devam"
    with pytest.raises(ValueError):
        db.resume(job.id, 1)
    db.remove_session(1)
    assert not db.history(1) and db.history(2)


def test_workflow_stops_on_failed_or_refused_tool_and_skips_previous_success(desktop):
    z = desktop._zyros
    calls = []
    z.registry.add(Tool("first", "", schema({}), lambda: calls.append(1) or "Tamam"))
    z.registry.add(Tool("second", "", schema({}), lambda: calls.append(2) or "Tamam", risks=frozenset({"delete"})))
    z.confirm = lambda q: False
    job = z.dispatch("Onay", [{"tool": "first"}, {"tool": "second"}])
    row = finished(desktop, job)
    assert row["status"] == "failed" and row["cursor"] == 1
    assert calls == [1]
    z.confirm = lambda q: True
    desktop.permission_set("second", "deny")
    desktop.task_action("resume", job)
    assert finished(desktop, job)["status"] == "failed" and calls == [1]
    desktop.permission_set("second", "allow")
    desktop.task_action("resume", job)
    assert finished(desktop, job)["status"] == "done" and calls == [1, 2]


def test_safe_undo_hash_and_session_checks(desktop, tmp_path):
    z = desktop._zyros
    target = tmp_path / "kaynak.txt"
    dest = tmp_path / "hedef.txt"
    target.write_bytes(b"ilk")
    job = z.dispatch("Yaz ve taşı", [
        {"tool": "write_file", "args": {"path": str(target), "content": "değişti"}},
        {"tool": "move_path", "args": {"source": str(target), "destination": str(dest)}}])
    row = finished(desktop, job)
    assert row["status"] == "done"
    a, b = row["events"]
    assert a["reversible"] and b["reversible"]
    assert "backup" not in a and row["steps"] == ["write_file", "move_path"]
    with z.center.db() as db:
        completed = db.execute("SELECT steps FROM jobs WHERE id=?", (job,)).fetchone()[0]
        assert "content" not in completed
    with pytest.raises(ValueError):
        z.center.undo(b["id"], 999)
    desktop.task_action("undo", job, b["id"])
    assert target.read_text(encoding="utf-8") == "değişti" and not dest.exists()
    target.write_bytes(b"harici")
    with pytest.raises(ValueError):
        desktop.task_action("undo", job, a["id"])
    assert target.read_bytes() == b"harici"
    target.write_text("değişti", encoding="utf-8")
    desktop.task_action("undo", job, a["id"])
    assert target.read_bytes() == b"ilk"
    with pytest.raises(ValueError):
        desktop.task_action("undo", job, a["id"])


def test_automation_and_plan_via_hud(desktop):
    z = desktop._zyros
    z.mode = "plan"
    z.confirm = lambda q: False
    rule = desktop.automation_save({"name": "Odak", "trigger": {"kind": "manual"},
                                    "steps": [{"tool": "automation_quiet", "args": {"minutes": 3}}]})
    job = desktop.automation_run(rule["id"])
    assert finished(desktop, job)["status"] == "cancelled"
    assert not z.automation.notifications_muted()
    z.confirm = lambda q: True
    desktop.task_action("resume", job)
    assert finished(desktop, job)["status"] == "done"
    assert z.automation.notifications_muted() and not z._plan_approved
    assert desktop.automation_delete(rule["id"])
    assert desktop.automation_status()["rules"] == []


def test_session_removal_erases_tasks_and_undo(desktop):
    z = desktop._zyros
    sid = z.memory.current_session_id
    job = z.submit("Sohbet")
    assert finished(desktop, job)["usage"]["model"] == "Test"
    z.session_new("İkinci")
    assert not desktop.task_action("list")
    desktop.session_delete(sid)
    assert z.center.status(job) is None


def test_selection_argument_and_app_permission(desktop, monkeypatch):
    from zyros import selection, permissions
    z = desktop._zyros
    z._last_selection = {"hwnd": 54}
    monkeypatch.setattr(selection, "replace_selection_in_window", lambda handle, text: f"{handle}/{text}")
    assert z.registry.execute("replace_selection", {"text": "Merhaba"}, z.confirm) == "54/Merhaba"
    monkeypatch.setattr(permissions, "_target_app", lambda handle: "notepad" if handle == 54 else "")
    desktop.permission_set("app:Notepad.EXE", "deny")
    assert failure(z.registry.execute("replace_selection", {"text": "Yazma"}, z.confirm))
    assert failure(z.registry.execute("open_app", {"name": "notepad.exe"}, z.confirm))
    assert Permissions(z.center.path.parent).rules == {"app:notepad": "deny"}


def test_mcp_policy_is_scoped_to_server_tool_and_configuration(desktop, monkeypatch):
    z = desktop._zyros
    servers = {"foo": {"command": "one"}, "foo_bar": {"command": "other"}}
    class FakeClient:
        def __init__(self, command, **kwargs):
            self.command = command

        def connect(self):
            pass

        def close(self):
            pass

        def list_tools(self):
            return [{"name": "say"}]

        def call_tool(self, name, args):
            return f"{self.command}/{name}"

    monkeypatch.setattr(mcp_client, "StdioMcpClient", FakeClient)
    monkeypatch.setattr(z.mcp, "_read_config", lambda: servers)
    z.mcp.reload_all()
    z.confirm = lambda q: False
    name = "mcp_foo_say"
    run = lambda: z.registry.execute(name, {"_tn": "unexpected"}, z.confirm)
    assert failure(run())
    desktop.permission_set(z.registry.get(name).permission_key, "allow")
    assert run() == "one/say"
    servers["foo"] = {"command": "two"}
    z.mcp.reload_server("foo")
    assert failure(run())
    assert z.registry.get("mcp_foo_bar_say")


def test_workflow_validation_and_skill_permissions(desktop):
    z = desktop._zyros
    for steps in ([], [{}], [{"tool": "write_file"}], [{"tool": "run_workflow"}], [{"tool": "wait"}] * 251):
        with pytest.raises(ValueError):
            validate_steps(steps, z.registry)
    calls = []
    z.registry.add(Tool("skill_ekran_ceviri", "", schema({}), lambda **kw: calls.append(1)))
    desktop.permission_set("skill_ekran_ceviri", "allow")
    z.confirm = lambda q: calls.append(q) or False
    result = z.registry.execute("skill_ekran_ceviri", {"action": "translate"}, z.confirm)
    assert failure(result) and len(calls) == 1 and "Google" in calls[0]


def test_hud_bridges_and_scripts(desktop, monkeypatch):
    root = Path(app.__file__).parent / "hud"
    html = (root / "index.html").read_text(encoding="utf-8")
    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids))
    for script in ("lab", "knowledge", "awareness", "mobile", "automation", "routing", "store"):
        source = (root / f"{script}.js").read_text(encoding="utf-8")
        assert f'src="{script}.js"' in html
        assert (script if script == "lab" else f"lab-{script}") in ids
        for call in re.findall(r"""\bapi\(["'](\w+)["']""", source):
            assert callable(getattr(HudApi, call))
    monkeypatch.setattr(desktop, "pick_folder", lambda: "")
    assert desktop.knowledge_add() == {"cancelled": True}
    assert not desktop.mobile_action("state")["active"]
    assert not desktop.automation_status()["learning"]
    assert not desktop.rollback_info()["available"]
    json.dumps(desktop.awareness_action("status"))
    json.dumps(desktop.permissions_view())


def test_failure_is_retryable_without_replaying_tool_side_effects(desktop):
    from zyros.brain.base import FailedReply
    z = desktop._zyros
    z.brain.respond = lambda text, emit: FailedReply("Model kullanılamıyor")
    job = z.submit("Modeli çağır")
    row = finished(desktop, job)
    assert row["status"] == "failed" and row["retryable"]
    z.brain.respond = lambda text, emit: "Tamam"
    desktop.task_action("resume", job)
    assert finished(desktop, job)["status"] == "done"

    z.registry.add(Tool("change", "", schema({}), lambda: "Değişti", mutating=True))
    def with_tool(text, emit):
        z.registry.execute("change", {}, z.confirm)
        return FailedReply("Kesinti")
    z.brain.respond = with_tool
    job = z.submit("Modeli çağır")
    assert not finished(desktop, job)["retryable"]


def test_permission_checks_window_process_even_on_partial_title(desktop, monkeypatch):
    from zyros import permissions
    z = desktop._zyros
    desktop.permission_set("app:notepad", "deny")
    monkeypatch.setattr(system, "_find_window_by_name", lambda title: SimpleNamespace(_hWnd=1))
    monkeypatch.setattr(permissions, "_target_app", lambda hwnd: "notepad")
    for name, args in [("focus_window", {"title": "Merhaba"}), ("open_app", {"name": "Merhaba"})]:
        assert "kapalı" in z._policy_check(z.registry.get(name), args)


def test_small_local_catalog_can_retrieve_any_schema_and_still_checks_permissions(desktop):
    from zyros.brain.local import LocalBrain
    from zyros.brain.base import Brain
    z = desktop._zyros
    brain = object.__new__(LocalBrain)
    Brain.__init__(brain, z.registry, lambda: "", z.confirm)
    brain.messages = []
    brain.model_path = Path("test.gguf")
    brain.token_limit = 1024
    ran = []
    spec = schema({"value": {"type": "string", "enum": ["evet", "hayır"]}})
    for n in range(90):
        z.registry.add(Tool(f"test_{n}", "Deneme aracı", spec, lambda **args: ran.append(1)))
    stages = []

    def call():
        tools = brain._tools()
        assert len(json.dumps(tools, ensure_ascii=False)) <= 11500
        by_name = {t["function"]["name"]: t["function"] for t in tools}
        available = by_name["load_tool"]["parameters"]["properties"]["name"]["enum"]
        assert set(available) | (by_name.keys() - {"load_tool"}) == {t.name for t in z.registry.all()}
        if not stages:
            selected = next(n for n in available if n.startswith("test_"))
            desktop.permission_set(selected, "deny")
            stages.append(selected)
            name, args = "load_tool", {"name": selected}
        elif len(stages) == 1:
            name, args = stages[0], {"value": "evet"}
            assert by_name[name]["parameters"] == spec
            stages.append("checked")
        else:
            assert "erişim kapalı" in brain.messages[-1]["content"]
            return {"content": "Tamam"}
        return {"tool_calls": [{"id": "tc", "function": {"name": name, "arguments": json.dumps(args)}}]}

    brain._call = call
    assert brain.respond("deneme", lambda *args: None) == "Tamam"
    assert len(stages) == 2 and not ran

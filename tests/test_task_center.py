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


def test_hands_free_navigation(desktop):
    z = desktop._zyros
    events = []
    z.ui = lambda event, data: events.append((event, data))
    z.submit = lambda text: pytest.fail(text)
    z.on_heard("geçmişi aç")
    assert events[-1][0] == "heard_ignored"
    for command, view in [("sesli moda geç", "home"), ("geçmişi aç", "history"),
                          ("open cockpit", "cockpit"), ("komutları göster", "help"),
                          ("ayarları aç", "settings"), ("paneli kapat", "close")]:
        z.on_heard("Zyros, " + command)
        assert events[-1] == ("voice_view", {"view": view})
    for command, direction in [("paneli yukarı kaydır", "up"), ("scroll panel down", "down"),
                               ("panelin başına git", "start"), ("go to panel end", "end")]:
        z.on_heard("Zyros, " + command)
        assert events[-1] == ("voice_scroll", {"direction": direction})
    z.on_heard("Zyros sesli yanıtı kapat")
    assert z.tts_muted
    z.on_heard("Zyros sesli yanıtı aç")
    assert not z.tts_muted
    z._confirm_pending = True
    try:
        z.on_heard("Zyros kokpiti aç")
        assert events[-1][0] == "dictation"
    finally:
        z._confirm_pending = False


def test_history_batches_selected_events(tmp_path, monkeypatch):
    from contextlib import contextmanager

    center = TaskCenter(tmp_path)
    assert center.history(1) == []
    with center.db() as db:
        db.executemany("INSERT INTO jobs(id,session,created,status,steps) VALUES(?,?,?,'done','[]')",
                       [(str(i), 1, i) for i in range(101)] + [("other", 2, 102)])
        db.executemany("INSERT INTO events(job,tool,digest) VALUES(?,?,?)", [
            ("100", "first", "private"), ("other", "hidden", None),
            ("99", "middle", None), ("100", "last", None), ("0", "old", None)])
    statements = []
    connect = center.db

    @contextmanager
    def traced():
        with connect() as db:
            db.set_trace_callback(statements.append)
            yield db

    monkeypatch.setattr(center, "db", traced)
    rows = center.history(1)
    assert len([sql for sql in statements if sql.strip().startswith("SELECT")]) == 2
    assert [r["id"] for r in rows] == [str(i) for i in range(100, 0, -1)]
    assert [e["tool"] for e in rows[0]["events"]] == ["first", "last"]
    assert [e["tool"] for e in rows[1]["events"]] == ["middle"]
    assert all(not r["events"] for r in rows[2:])
    first = rows[0]["events"][0]
    assert first["reversible"] and not {"job", "digest", "backup", "dest"} & first.keys()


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


def test_linked_file_steps_and_reverse_undo(desktop, tmp_path):
    z = desktop._zyros
    src, dst = tmp_path / "ürün.txt", tmp_path / "son.txt"
    job = z.dispatch("Dosya", [
        {"tool": "write_file", "args": {"path": str(src), "content": "HATA: örnek\nsatır"}},
        {"tool": "move_path", "from_step": 1, "args": {"destination": str(dst)}},
        {"tool": "read_file", "from_step": 2},
    ])
    row = finished(desktop, job)
    assert row["status"] == "done" and row["cursor"] == 3
    assert [event["step_no"] for event in row["events"]] == [1, 2, 3]
    assert dst.read_text(encoding="utf-8") == "HATA: örnek\nsatır"
    move, write = row["events"][1], row["events"][0]
    desktop.task_action("undo", job, move["id"])
    desktop.task_action("undo", job, write["id"])
    assert not src.exists() and not dst.exists()
    assert next(tmp_path.glob(".zyros-undo-*")).read_text(encoding="utf-8").startswith("HATA:")


@pytest.mark.parametrize("ref", [True, 0, -1, 2, 3, "1", None, 1.5])
def test_invalid_dependency_rejected_before_any_work(desktop, tmp_path, ref):
    path = tmp_path / "never.txt"
    with pytest.raises(ValueError):
        desktop._zyros.dispatch("Plan", [
            {"tool": "write_file", "args": {"path": str(path), "content": "x"}},
            {"tool": "read_file", "from_step": ref}])
    assert not path.exists() and not desktop.task_action("list")


def test_restart_checks_output_and_scopes_status(desktop, tmp_path):
    z = desktop._zyros
    sid = z.memory.current_session_id
    target = tmp_path / "önce.txt"
    desktop.permission_set("read_file", "deny")
    job = z.dispatch("Devam", [
        {"tool": "write_file", "args": {"path": str(target), "content": "gizli", "append": True}},
        {"tool": "read_file", "from_step": 1}])
    assert finished(desktop, job)["cursor"] == 1
    z.center = TaskCenter(tmp_path)
    register_workflow(z.registry, z.dispatch, lambda job_id="": z.center.workflow_status(sid, job_id))
    summary = json.loads(z.registry.execute("workflow_status", {}, z.confirm))
    assert summary["id"] == job and summary["next_tool"] == "read_file" and summary["resumable"]
    assert "gizli" not in str(summary) and failure(z.center.workflow_status(sid + 1, job))
    desktop.permission_set("read_file", "allow")
    target.write_bytes(b"changed")
    desktop.task_action("resume", job)
    row = finished(desktop, job)
    assert row["status"] == "failed" and "değişmiş" in row["result"]
    target.write_bytes(b"gizli")
    desktop.task_action("resume", job)
    assert finished(desktop, job)["status"] == "done"
    assert target.read_bytes() == b"gizli"


@pytest.mark.parametrize("errors,expected", [(1, "done"), (2, "done"), (3, "failed")])
def test_bounded_read_retry_and_log(desktop, errors, expected):
    z = desktop._zyros
    calls = []
    def read(path):
        calls.append(path)
        if len(calls) <= errors:
            raise TimeoutError("geçici")
        return "HATA: " + "a" * 13000
    z.registry.add(replace(z.registry.get("read_file"), func=read))
    job = z.dispatch("Oku", [{"tool": "read_file", "args": {"path": "a"}}])
    row = finished(desktop, job)
    assert row["status"] == expected and len(calls) == min(3, errors + 1)
    assert [e["step_no"] for e in row["events"]] == [1] * len(calls)
    assert row["cursor"] == int(expected == "done")


def test_permanent_error_has_no_automatic_retry(desktop, tmp_path):
    job = desktop._zyros.dispatch("Oku", [{"tool": "read_file", "args": {"path": str(tmp_path / "missing")}}])
    row = finished(desktop, job)
    assert len(row["events"]) == 1 and row["status"] == "failed" and row["retryable"]


@pytest.mark.parametrize("raise_error", [True, False])
def test_wrong_or_uncertain_write_stops_plan(desktop, tmp_path, raise_error):
    z = desktop._zyros
    def broken(path, content):
        Path(path).write_bytes(b"partial")
        if raise_error:
            raise TimeoutError()
        return "Başarılı"
    z.registry.add(replace(z.registry.get("write_file"), func=broken))
    job = z.dispatch("Yaz", [
        {"tool": "write_file", "args": {"path": str(tmp_path / "a"), "content": "ok"}},
        {"tool": "read_file", "from_step": 1}])
    row = finished(desktop, job)
    assert row["status"] == "failed" and row["cursor"] == 0 and not row["retryable"]
    assert len(row["events"]) == 1 and not row["events"][0]["ok"]
    with pytest.raises(ValueError):
        desktop.task_action("resume", job)


def test_cancel_while_confirming_does_not_write(desktop, tmp_path):
    z = desktop._zyros
    target = tmp_path / "a"
    target.write_bytes(b"original")
    z.confirm = lambda q: z._task_cancel.set() or True
    job = z.dispatch("Yaz", [{"tool": "write_file", "args": {"path": str(target), "content": "new"}}])
    assert finished(desktop, job)["status"] == "cancelled"
    assert target.read_bytes() == b"original"


def test_invalid_write_preserves_existing_content(desktop, tmp_path):
    target = tmp_path / "a"
    target.write_bytes(b"ok")
    args = {"path": str(target), "content": None}
    with pytest.raises(ValueError):
        desktop._zyros.dispatch("Yaz", [{"tool": "write_file", "args": args}])
    with pytest.raises(ValueError):
        system.write_file(**args)
    assert target.read_bytes() == b"ok"


def test_pause_between_web_attempts(desktop):
    import httpx
    z = desktop._zyros
    calls = []
    def fetch(url):
        calls.append(url)
        if len(calls) == 1:
            assert z.center.pause(z.center.current)
            raise httpx.ReadTimeout("geçici")
        return "Tamam"
    z.registry.add(replace(z.registry.get("fetch_page"), func=fetch))
    job = z.dispatch("Sayfa", [{"tool": "fetch_page", "args": {"url": "https://example.org"}}])
    assert finished(desktop, job)["status"] == "paused" and len(calls) == 1
    desktop.task_action("resume", job)
    assert finished(desktop, job)["status"] == "done" and len(calls) == 2


def test_journal_failure_blocks_next_step(desktop, monkeypatch, tmp_path):
    z = desktop._zyros
    def broken(*args):
        raise OSError("disk")
    monkeypatch.setattr(z.center, "after_tool", broken)
    job = z.dispatch("Kayıt", [
        {"tool": "write_file", "args": {"path": str(tmp_path / name), "content": "x"}}
        for name in ("a", "b")])
    row = finished(desktop, job)
    assert row["status"] == "failed" and not row["retryable"] and row["cursor"] == 0
    assert (tmp_path / "a").exists() and not (tmp_path / "b").exists()

def test_bundle_restart_and_undo(desktop, tmp_path):
    from zipfile import ZipFile
    z = desktop._zyros
    register_workflow(z.registry, z.dispatch, center=z.center)
    files = [tmp_path / "a" / "ürün.txt", tmp_path / "b" / "ürün.txt"]
    for f in files:
        f.parent.mkdir()
    out = tmp_path / "paket.zip"
    steps = [{"tool": "write_file", "args": {"path": str(f), "content": str(i), "append": True}}
             for i, f in enumerate(files)]
    steps.append({"tool": "workflow_bundle", "args": {"steps": [1, 2], "destination": str(out)}})
    desktop.permission_set("workflow_bundle", "deny")
    job = z.dispatch("Paket", steps)
    assert finished(desktop, job)["cursor"] == 2 and not out.exists()
    z.center = TaskCenter(tmp_path)
    register_workflow(z.registry, z.dispatch, center=z.center)
    desktop.permission_set("workflow_bundle", "allow")
    desktop.task_action("resume", job)
    row = finished(desktop, job)
    assert row["status"] == "done", row
    with ZipFile(out) as archive:
        assert archive.read("001/ürün.txt") == b"0"
        assert archive.read("002/ürün.txt") == b"1"
    desktop.task_action("undo", job, row["events"][-1]["id"])
    assert not out.exists() and all(f.exists() for f in files)


@pytest.mark.parametrize("refs", [[], [1, 1], [True], [2], [0], ["1"], [None]])
def test_bundle_rejects_invalid_predecessors(desktop, tmp_path, refs):
    z = desktop._zyros
    register_workflow(z.registry, z.dispatch, center=z.center)
    with pytest.raises(ValueError):
        z.dispatch("Paket", [
            {"tool": "write_file", "args": {"path": str(tmp_path/"x"), "content": "x"}},
            {"tool": "workflow_bundle", "args": {"steps": refs, "destination": str(tmp_path/"x.zip")}}])
    assert not (tmp_path/"x").exists()


def test_bundle_rejects_changed_output(desktop, tmp_path):
    z = desktop._zyros
    register_workflow(z.registry, z.dispatch, center=z.center)
    path, out = tmp_path/"x", tmp_path/"x.zip"
    z.registry.add(Tool("edit", "", schema({}), lambda: path.write_bytes(b"changed")))
    job = z.dispatch("Paket", [
        {"tool": "write_file", "args": {"path": str(path), "content": "x"}},
        {"tool": "edit", "args": {}},
        {"tool": "workflow_bundle", "args": {"steps": [1], "destination": str(out)}}])
    row = finished(desktop, job)
    assert row["status"] == "failed" and not out.exists() and row["retryable"]
    path.write_bytes(b"x")
    desktop.task_action("resume", job)
    row = finished(desktop, job)
    assert row["status"] == "done" and out.exists()
    assert [e["step_no"] for e in row["events"]] == [1, 2, 3, 3]


def test_linked_office_archive_workflow(desktop, tmp_path, monkeypatch):
    from zyros import office, web
    from zyros.builtin_skills.arsiv_islem import skill as archive
    from zipfile import ZipFile

    z = desktop._zyros
    web.register(z.registry, z._task_cancel)
    office.register(z.registry, z._task_cancel)
    register_workflow(z.registry, z.dispatch, center=z.center)
    z.registry.add(Tool("skill_arsiv_islem", "", schema({"action": {}, "source": {}}), archive.run))
    address = "https://example.org/"
    sample = web.parse(address, "<title>Kaynak</title><p>Deneme</p>", "text/html", "text")
    monkeypatch.setattr(web, "collect", lambda *args: {"sources": [sample], "errors": []})
    report = tmp_path/"rapor.zip"
    out = tmp_path/"son.zip"
    steps = [
        {"tool": "web_export", "args": {"urls": [address], "destination": str(report)}},
        {"tool": "skill_arsiv_islem", "from_step": 1, "args": {"action": "verify"}},
        {"tool": "office_batch", "args": {"action": "word", "destination": str(tmp_path/"a.docx"),
                                         "fields": {"title": "Deneme", "text": "Deneme"}}},
        {"tool": "office_batch", "from_step": 3, "args": {"action": "word", "destination": str(tmp_path/"b.docx"),
                                                         "fields": {}}},
        {"tool": "workflow_bundle", "args": {"steps": [1, 4], "destination": str(out)}},
        {"tool": "skill_arsiv_islem", "from_step": 5, "args": {"action": "verify"}},
    ]
    row = finished(desktop, z.dispatch("Rapor", steps))
    assert row["status"] == "done", row["result"]
    with ZipFile(out) as bundle:
        assert bundle.namelist() == ["001/rapor.zip", "004/b.docx"]


def test_voice_reader_moves_without_running_the_original_task(desktop, monkeypatch):
    z = desktop._zyros
    spoken, commands = [], []
    monkeypatch.setattr(z, "speaker", SimpleNamespace(
        say=lambda text, **kw: spoken.append(text), speaking=threading.Event(), stop=lambda: None))
    monkeypatch.setattr(z.awareness, "local_reply", lambda cmd: commands.append(cmd) or "İlk bilgi. İkinci bilgi. Son bilgi.")
    assert finished(desktop, z.submit("Özetle"))["status"] == "done"
    history = z.memory.recent_log()
    for command, expected in [("Yanıtı bölüm bölüm oku", "İlk bilgi."),
                              ("Sonraki bölümü oku", "İkinci bilgi."),
                              ("Read previous section", "İlk bilgi."),
                              ("Son bölümü oku", "Son bilgi."),
                              ("Bu bölümü tekrarla", "Son bilgi.")]:
        assert finished(desktop, z.submit(command))["status"] == "done"
        assert spoken[-1] == expected
    assert finished(desktop, z.submit("Read next section"))["status"] == "failed"
    assert len(spoken) == 7 and spoken[-1] != "Son bilgi."
    assert finished(desktop, z.submit("Read previous section"))["status"] == "done"
    assert spoken[-1] == "İkinci bilgi."
    assert commands == ["Özetle"] and history == z.memory.recent_log()
    z.session_new("Başka sohbet")
    assert finished(desktop, z.submit("İlk bölümü oku"))["status"] == "failed"
    assert len(spoken) == 8


def test_replay_uses_last_answer_without_repeating_action(desktop, monkeypatch):
    z = desktop._zyros
    spoken, commands = [], []
    monkeypatch.setattr(z, "speaker", SimpleNamespace(
        say=lambda text, **kw: spoken.append(text), speaking=threading.Event(), stop=lambda: None))
    monkeypatch.setattr(z.awareness, "local_reply", lambda cmd: commands.append(cmd) or "Sonuç hazır.")
    first = finished(desktop, z.submit("İlk komut"))
    assert first["status"] == "done"
    history = z.memory.recent_log()
    repeat = finished(desktop, z.submit("Tekrar söyle"))
    assert repeat["status"] == "done"
    assert commands == ["İlk komut"]
    assert spoken == ["Sonuç hazır.", "Sonuç hazır."]
    assert history == z.memory.recent_log()
    z.session_new("İkinci")
    assert finished(desktop, z.submit("Son cevabı tekrar oku"))["status"] == "failed"
    assert len(spoken) == 2

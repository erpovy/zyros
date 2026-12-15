"""Gözcü ve koşullu akışlar yalnızca geçici klasörler ve sahte araçlarla sınanır."""
import datetime as dt
import json

import pytest

from zyros.automation import AutomationManager
from zyros.tools.registry import Registry
from zyros.watchers import WatcherManager

MONDAY = dt.datetime(2026, 6, 1, 9, 0, 15).timestamp()
NOTICE = {"tool": "automation_notify", "args": {"message": "Hazır"}}


def manager(tmp_path, **kwargs):
    jobs, alerts = [], []

    def dispatch(name, steps):
        jobs.append((name, steps))
        return str(len(jobs))

    auto = AutomationManager(tmp_path, dispatch, lambda *a: alerts.append(a), **kwargs)
    return auto, jobs, alerts


def save(auto, kind, steps=None, conditions=None, **trigger):
    return auto.save({"name": "Deneme", "trigger": {"kind": kind, **trigger},
                      "conditions": conditions or {}, "steps": steps or [NOTICE]})["id"]


def test_full_snapshot_migrates_old_truncated_state_and_keeps_deletions(tmp_path):
    folder = tmp_path / "Gelen"
    folder.mkdir()
    for i in range(255):
        (folder / f"{i:03}.pdf").touch()
    watchers = WatcherManager(tmp_path)
    rule = watchers.add_rule("folder_watch", folder=str(folder), auto_sort=True)
    truncated = sorted(p.name for p in folder.iterdir())[-200:]
    watchers.state_path.write_text(json.dumps({"seen_folders": {rule["id"]: truncated}}))
    assert not watchers.check_once()
    assert not WatcherManager(tmp_path).check_once()
    assert len(list(folder.glob("*.pdf"))) == 255
    assert not (folder / "Belgeler").exists()
    (folder / "007.pdf").unlink()
    assert not watchers.check_once()
    (folder / "007.pdf").touch()
    assert len(watchers.check_once()) == 1
    assert len(list(folder.glob("*.pdf"))) == 254
    assert watchers.undo_count() == 1
    watchers = WatcherManager(tmp_path)
    assert "1 dosya geri alındı" in watchers.undo()
    assert not watchers.check_once()
    assert len(list(folder.glob("*.pdf"))) == 255


def test_sort_name_collision_modified_file_and_toggle(tmp_path):
    folder = tmp_path / "Gelen"
    folder.mkdir()
    dest = folder / "Belgeler"
    dest.mkdir()
    (dest / "a.txt").write_text("eski")
    watchers = WatcherManager(tmp_path)
    rid = watchers.add_rule("folder_watch", folder=str(folder), auto_sort=True)["id"]
    assert not watchers.check_once()
    watchers.toggle_rule(rid)
    (folder / "disabled.txt").touch()
    watchers.toggle_rule(rid)
    assert not watchers.check_once()
    for name in ("a.txt", "b.txt", "geçici.part"):
        (folder / name).touch()
    assert watchers.check_once()
    assert (folder / "disabled.txt").exists() and (folder / "geçici.part").exists()
    assert (dest / "a.txt").read_text() == "eski"
    (folder / "a.txt").write_text("çakışma", encoding="utf-8")
    (dest / "b.txt").write_text("changed")
    assert "2 dosya atlandı" in watchers.undo(rid)
    assert (folder / "a.txt").read_text(encoding="utf-8") == "çakışma"
    assert (dest / "b.txt").read_text() == "changed"
    (folder / "a.txt").unlink()
    assert "1 dosya geri alındı" in watchers.undo(rid)
    assert not watchers.check_once()
    assert (folder / "a.txt").read_text() == ""


def test_invoice_batch_is_restart_safe_reversible_and_new_only(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "fatura-0.pdf").touch()
    auto, jobs, _ = manager(tmp_path)
    rid = save(auto, "folder_create", folder=str(inbox), conditions={"ext": "pdf, docx", "contains": "fatura"},
               steps=[{"tool": "automation_organize", "args": {}}, NOTICE])
    with pytest.raises(ValueError):
        auto.run(rid)
    for name in ["FATURA-1.PDF", "other.pdf", "fatura.xml"]:
        (inbox / name).touch()
    assert auto.check_once(MONDAY) == ["1"]
    assert jobs[0][1][1] == NOTICE
    auto, _, _ = manager(tmp_path)
    reg = Registry()
    auto.register(reg)
    batch = jobs[0][1][0]["args"]
    assert "1 dosya taşındı" in reg.execute("automation_organize", batch, lambda q: False)
    assert reg.execute("automation_organize", batch, lambda q: False).startswith("HATA")
    assert (inbox / "Faturalar/2026-06-01/FATURA-1.PDF").exists()
    assert all((inbox / name).exists() for name in ("fatura-0.pdf", "other.pdf", "fatura.xml"))
    assert not auto.check_once()
    assert "1 dosya geri alındı" in auto.watchers.undo()
    assert not manager(tmp_path)[0].check_once()


def test_stale_or_cancelled_batches_do_not_move_files(tmp_path):
    folder = tmp_path / "input"
    folder.mkdir()
    auto, jobs, _ = manager(tmp_path)
    rid = save(auto, "folder_create", folder=str(folder), steps=[{"tool": "automation_organize"}])
    reg = Registry()
    auto.register(reg)
    (folder / "invoice.pdf").touch()
    assert auto.check_once()
    (folder / "invoice.pdf").write_text("changed")
    assert reg.execute("automation_organize", jobs[0][1][0]["args"], bool).startswith("HATA")
    (folder / "second.pdf").touch()
    assert auto.check_once()
    auto.delete(rid)
    assert reg.execute("automation_organize", jobs[1][1][0]["args"], bool).startswith("HATA")
    assert not (folder / "Faturalar").exists()


def test_changes_filters_and_reactivation(tmp_path):
    folder = tmp_path / "inbox"
    folder.mkdir()
    auto, jobs, _ = manager(tmp_path)
    path = folder / "deneme.pdf"
    path.touch()
    rule = save(auto, "folder_change", folder=str(folder), conditions={
        "days": [0], "start": "22:00", "end": "09:00", "ext": ".pdf"})
    (folder / "test.txt").touch()
    assert not auto.check_once(MONDAY)
    path.write_text("x")
    assert not auto.check_once(MONDAY - 86400)
    path.write_text("xx")
    assert not auto.check_once(MONDAY + 3600)
    path.write_text("xxx")
    assert auto.check_once(MONDAY) == ["1"]
    assert not auto.check_once(MONDAY + 1)
    assert not auto.toggle(rule)["enabled"]
    path.write_text("xxxx")
    assert auto.toggle(rule)["enabled"]
    assert not auto.check_once(MONDAY + 2)
    assert len(jobs) == 1


def test_app_launch_threshold_and_schedule_edges_survive_restart(tmp_path):
    processes = set()
    metrics = {"battery_low": 30}
    kwargs = dict(apps_provider=lambda: processes, watchers=WatcherManager(tmp_path, metrics_provider=lambda: metrics))
    auto, jobs, _ = manager(tmp_path, **kwargs)
    save(auto, "app_start", app="Code")
    save(auto, "system_threshold", metric="battery_low", threshold=20)
    save(auto, "schedule", time="09:00")
    assert not auto.check_once(MONDAY - 60)
    processes.add("Code.EXE")
    metrics["battery_low"] = 20
    assert len(auto.check_once(MONDAY)) == 3
    auto, jobs, _ = manager(tmp_path, **kwargs)
    assert not auto.check_once(MONDAY + 10)
    assert len(auto.check_once(MONDAY + 86400)) == 1
    processes.clear()
    metrics["battery_low"] = 50
    assert not auto.check_once(MONDAY + 86460)
    processes.add("CODE")
    metrics["battery_low"] = 15
    assert len(auto.check_once(MONDAY + 86463)) == 2


def test_tool_registration_dispatch_edit_and_notifications(tmp_path):
    auto, jobs, alerts = manager(tmp_path)
    reg = Registry()
    auto.register(reg)

    def call(action, **kwargs):
        return reg.execute("manage_automations", {"action": action, **kwargs}, bool)

    steps = [{"tool": "skill_gunluk_brifing_rutin", "args": {"action": "run_routine", "name": "özel"}},
             {"tool": "automation_quiet", "args": {"minutes": 10}}, NOTICE]
    saved = json.loads(call("save", name="Akşam", trigger={"kind": "manual"}, steps=steps))
    rid = saved["id"]
    call("save", rule_id=rid, name="Sabah", trigger={"kind": "manual"}, steps=steps)
    assert len(json.loads(call("list"))) == 1
    assert "kuyruğuna" in call("run", rule_id=rid)
    assert jobs == [("Sabah", steps)]
    assert not alerts
    for s in steps[1:]:
        reg.execute(s["tool"], s["args"], bool)
    assert alerts == [("Otomasyon", "Hazır")]
    assert manager(tmp_path)[0].notifications_muted()
    reg.execute("automation_quiet", {"minutes": 0}, bool)
    assert not auto.notifications_muted()
    assert not json.loads(call("toggle", rule_id=rid))["enabled"]
    call("delete", rule_id=rid)
    assert json.loads(call("list")) == []


def test_learning_is_opt_in_counts_only_safe_steps_and_never_creates_rules(tmp_path):
    auto, jobs, _ = manager(tmp_path)
    for _ in range(3):
        auto.observe("open_app", {"name": "chrome"})
    assert not auto.status()["learning"] and not auto.status()["suggestions"]
    auto.set_learning(True)
    for _ in range(3):
        auto.observe("open_app", {"name": "Chrome"})
        auto.observe("set_volume", {"percent": 30})
        auto.observe("type_text", {"text": "SENSITIVE"})
        auto.observe("open_app", {"name": "SENSITIVE"})
        auto.observe("set_volume", {"percent": 40, "token": "SENSITIVE"})
        auto.observe("skill_pomodoro_odak", {"action": "start", "task": "SENSITIVE"})
    assert "SENSITIVE" not in auto.path.read_text(encoding="utf-8")
    state = manager(tmp_path)[0].status()
    assert state["learning"] and state["suggestions"][0]["count"] == 3
    assert len(state["suggestions"][0]["steps"]) == 2
    assert not jobs and not state["rules"]
    auto.set_learning(False)
    assert not auto.status()["suggestions"] and "chrome" not in auto.path.read_text(encoding="utf-8")


def test_backup_and_invalid_steps(tmp_path):
    auto, jobs, _ = manager(tmp_path)
    path = tmp_path / "source"
    path.mkdir()
    args = {"action": "backup", "path": str(path), "destination": str(tmp_path / "destination")}
    step = {"tool": "skill_akilli_yedek", "args": args}
    auto.run(save(auto, "manual", steps=[step]))
    assert jobs[0][1] == [step]
    for bad in ({"tool": "run_powershell"}, {"tool": "automation_organize"},
                {"tool": "set_volume", "args": {"percent": True}},
                {**step, "args": {**args, "action": "restore"}},
                {**step, "args": {**args, "destination": str(path / "inside")}}):
        with pytest.raises(ValueError):
            save(auto, "manual", steps=[bad])
    with pytest.raises(ValueError):
        save(auto, "schedule", time="24:60")


def test_queue_failure_retries_without_losing_file_event(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    auto, jobs, _ = manager(tmp_path)
    save(auto, "folder_create", folder=str(inbox))
    (inbox / "file.pdf").touch()

    def reject(*args):
        raise ValueError("Dolu")

    dispatch, auto.dispatch = auto.dispatch, reject
    assert auto.check_once() == []
    assert auto.status()["rules"][0]["error"] == "Dolu"
    auto.dispatch = dispatch
    assert auto.check_once() == ["1"]
    assert "error" not in auto.status()["rules"][0]


def test_internal_snapshots_do_not_trigger_or_move_themselves(tmp_path):
    auto, jobs, _ = manager(tmp_path)
    watchers = auto.watchers
    watchers.add_rule("folder_watch", folder=str(tmp_path), auto_sort=True)
    assert not watchers.check_once()
    save(auto, "folder_change", folder=str(tmp_path))
    assert not auto.check_once()
    assert not watchers.check_once()
    (tmp_path / "normal.txt").touch()
    assert auto.check_once()
    assert not auto.check_once()
    assert watchers.check_once()
    assert (tmp_path / "Belgeler" / "normal.txt").exists()
    assert not watchers.check_once()
    assert not auto.check_once()
    assert len(jobs) == 1 and auto.path.exists() and watchers.rules_path.exists()


def test_schedule_and_app_baselines_are_seeded_on_save(tmp_path):
    processes = {"Existing.exe"}
    auto, jobs, _ = manager(tmp_path, apps_provider=lambda: processes)
    rid = save(auto, "schedule", time="09:00")
    save(auto, "app_start", app="existing")
    save(auto, "app_start", app="new")
    processes.add("New.exe")
    assert len(auto.check_once(MONDAY)) == 2
    auto.toggle(rid)
    auto.toggle(rid)
    assert not auto.check_once(MONDAY + 5)
    assert len(jobs) == 2


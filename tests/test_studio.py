from pathlib import Path
from types import SimpleNamespace
import threading

import pytest
from openpyxl import Workbook
from PIL import Image

from zyros import routing
from zyros.memory import Memory
from zyros.studio import Studio, plan, split_request, classify
from zyros.tasks import TaskCenter
from zyros.builtin_skills.excel_islem.skill import run as excel


def test_project_isolation(tmp_path):
    db = tmp_path / "memory.db"
    m = Memory(db)
    sid = m.current_session_id
    m.project("İzmir projesi", sid)
    m.create_session("Yeni")
    assert "İzmir" not in m.prompt_block()
    with pytest.raises(ValueError):
        m.project("Hatalı", sid)
    m.close()
    m = Memory(db)
    m.switch_session(sid)
    assert "İzmir" in m.prompt_block()
    m.delete_session(sid)
    assert "İzmir" not in m.prompt_block()
    m.close()


def test_monthly_rollover_and_limits(tmp_path, monkeypatch):
    router = routing.RoutingManager(tmp_path)
    router._config = routing._validated(dict(monthly_usd=1, monthly_tokens=100000, claude_input=20, claude_output=40))
    assert router._limit("gemini")
    assert not router._limit("claude")
    router.monthly("claude", 20000, 15000)
    assert "harcama" in router._limit("claude")
    assert not router._limit("local")
    assert routing.RoutingManager(tmp_path).monthly()["usd"] == 1
    router.monthly("claude", 70000, 0)
    assert "token" in router._limit("claude")
    monkeypatch.setattr(routing.time, "strftime", lambda _: "2050-04")
    assert not router._limit("claude")
    for key in ("monthly_usd", "monthly_tokens"):
        with pytest.raises(ValueError):
            routing._validated({key: -1})


def test_two_documents_parallel_and_scoped(tmp_path):
    barrier = threading.Barrier(2)
    def run(name, args, confirm):
        if args["action"] == "info":
            barrier.wait(5)
        return "belge"
    app = SimpleNamespace(memory=SimpleNamespace(current_session_id=1), _stopped=threading.Event(),
                          registry=SimpleNamespace(execute=run))
    worker = Studio(app)
    paths = [tmp_path / name for name in ("a.pdf", "b.pdf")]
    for p in paths:
        p.touch()
    selected = worker.select(paths)
    app.memory.current_session_id = 2
    with pytest.raises(ValueError):
        worker.action("run", selected)
    app.memory.current_session_id = 1
    assert worker.action("run", selected)
    worker.pool.shutdown()
    rows = worker.action("list", {})
    assert len(rows) == 2 and all(r["result"] == "belge\n\nbelge" for r in rows)
    worker.forget(1)
    assert not worker.action("list", {})


def test_file_plan_and_classification(tmp_path):
    assert split_request("Araştır sonra özetle; raporla") == ["Araştır","özetle","raporla"]
    assert len(split_request("Satışları analiz et")) == 4
    assert split_request("Saati söyle") == ["Saati söyle"]
    assert len(plan([Path("kitap.xlsx")], "ürün")[0]["steps"]) == 3
    with pytest.raises(ValueError):
        plan([Path("unknown.exe")], "")
    p = tmp_path / "image.png"
    Image.new("RGB", (20,20), "white").save(p)
    assert "Tek renk" in classify(p, SimpleNamespace(brain_choice="claude"))
    w = Workbook()
    w.active.append(["Başlık","Başlık"])
    w.create_sheet("Özet")["A3"] = "#REF!"
    w.save(tmp_path/"book.xlsx")
    assert "2 bulgu" in excel("audit", str(tmp_path/"book.xlsx"))


def test_new_document_undo_keeps_content(tmp_path):
    c = TaskCenter(tmp_path)
    j = c.create("Word", 1)
    c.start(j)
    file = tmp_path / "a.docx"
    token = c.before_tool("skill_word_belge", {"destination": str(file)})
    file.write_bytes(b"test")
    c.after_tool("skill_word_belge", "OK", token)
    c.finish("done", "OK")
    event = c.history(1)[0]["events"][0]
    c.undo(event["id"],1)
    assert not file.exists()
    assert Path(c.history(1)[0]["events"][0]["detail"]).read_bytes() == b"test"

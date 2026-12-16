import threading
from types import SimpleNamespace

import pytest

from zyros.memory import Memory, memory_context
from zyros.tasks import TaskCenter


def test_long_term_project_recall_and_context_reset(tmp_path):
    path = tmp_path / "memory.db"
    mem = Memory(path)
    mem.remember("İZMİR kataloğu için mavi kapak", category="proje")
    mem.remember("Kısa cevapları tercih ederim", category="tercih")
    for i in range(70):
        mem.remember(f"Arşiv {i}")
    mem.close()
    mem = Memory(path)
    try:
        assert "mavi kapak" not in mem.prompt_block()
        with memory_context("İzmir kataloğu hazırla"):
            block = mem.prompt_block()
            assert "mavi kapak" in block.splitlines()[0]
            assert "Kısa cevapları" in block
            assert len(block.splitlines()) <= 12
            with memory_context("arşiv"):
                assert "mavi kapak" not in mem.prompt_block()
            assert block == mem.prompt_block()
        assert "mavi kapak" not in mem.prompt_block()
        for i in range(15):
            mem.remember(f"Uzun {i} " + "a" * 700)
        with memory_context("uzun"):
            assert 0 < len(mem.prompt_block()) <= 3000
    finally:
        mem.close()


@pytest.mark.parametrize("mutating,completed", [(True, False), (False, False), (True, True)])
def test_restart_at_tool_boundary(tmp_path, mutating, completed):
    center = TaskCenter(tmp_path)
    steps = [{"tool": name, "args": {}} for name in ("first", "second")]
    job = center.create("Deneme", 1, steps=steps)
    center.start(job)

    def execute(name, args, confirm):
        token = center.before_tool(name, args, mutating)
        if completed:
            inner = center.before_tool("inner", {}, False)
            center.after_tool("inner", "OK", inner)
            assert center.history(1)[0]["cursor"] == 0
            center.after_tool(name, "OK", token)
        raise InterruptedError

    with pytest.raises(InterruptedError):
        center.run_steps(steps, 0, SimpleNamespace(execute=execute), None,
                         threading.Event(), lambda *_: None)
    reopened = TaskCenter(tmp_path)
    row = reopened.history(1)[0]
    assert row["status"] == "interrupted"
    if mutating and not completed:
        assert not row["retryable"]
        with pytest.raises(ValueError):
            reopened.resume(job.id, 1)
    else:
        _, cursor = reopened.start(reopened.resume(job.id, 1))
        assert cursor == int(completed)

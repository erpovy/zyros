"""Model yönlendirme, maliyet ve kaynak sınırları. Ağ veya gerçek model kullanılmaz."""
from __future__ import annotations

import json
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from zyros import fastpath, routing, safety
from zyros.brain import local
from zyros.brain.base import TASK_CANCELLED_REPLY, Brain
from zyros.tools.registry import Registry, Tool, schema


def emit(*_):
    pass


class FakeBrain(Brain):
    label = "Test"

    def __init__(self):
        super().__init__(Registry(), lambda: "özel bellek", safety.deny_all)
        self.messages = ["özel geçmiş"]

    def respond(self, text, emit, images=None):
        self.messages.append((text, images))
        self._count_usage({"prompt_tokens": 2000, "completion_tokens": 500}, text, "tamam")
        return text


@pytest.fixture
def manager(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Gerçek ağ veya model çağrısı")

    monkeypatch.setattr(local.httpx, "get", unexpected)
    monkeypatch.setattr(local.httpx, "post", unexpected)
    monkeypatch.setattr(local.httpx, "stream", unexpected)
    monkeypatch.setattr(local, "start_server", unexpected)
    monkeypatch.setattr(routing, "settings", replace(routing.settings, llama_url="http://127.0.0.1:8090"))
    monkeypatch.setattr(routing, "hardware_info", lambda profile: routing.resource_limits(10, 8, 16, 12, {}, profile))
    return routing.RoutingManager(tmp_path)


def test_manual_default_and_explicit_cloud(manager):
    brain = FakeBrain()
    assert manager.prefix() == ""
    assert manager.action("state")["settings"]["mode"] == "manual"
    assert manager.respond(brain, "claude", "özel belge", "ekli görev", emit, images=["ABC"]) == "ekli görev"
    assert brain.messages[-1] == ("ekli görev", ["ABC"])
    assert manager.last_usage()["cost"] is None
    assert routing.choose_route("local", "detaylı analiz yap", "auto")[0] == "local"
    assert routing.choose_route("gemini", "detaylı analiz yap", "private")[0] == "local"
    assert routing.choose_route("claude", "selam", "auto")[0] == "local"
    assert routing.choose_route("gemini", "detaylı analiz yap", "auto")[0] == "gemini"
    assert routing.choose_route("claude", "araştır", "auto", attachments=True)[0] == "local"


@pytest.mark.parametrize("content", [
    "ŞİFREMİ", "pano geçmişini", "API_KEY", "IBAN", "ekranı", "bilgi tabanımı",
    "kimliğimi", r"C:\Belgelerim", "ad@example.com", "+90 (555) 222 3344", "kişisel notlarımı",
])
def test_privacy_beats_complexity(content):
    assert routing.choose_route("gemini", content + " ayrıntılı analiz et", "auto")[0] == "local"


def test_cloud_has_no_local_context_or_desktop_tools(manager, monkeypatch):
    manager.action("save", {"mode": "auto", "profile": "coding", "gemini_input": 2, "gemini_output": 4})
    brain = FakeBrain()
    for name in ("get_datetime", "web_search", "read_file", "look_at_screen"):
        brain.registry.add(Tool(name, "", schema({}), lambda: "ok"))
    brain.registry.policy_check = lambda *_: "engel"
    import getpass
    monkeypatch.setattr(getpass, "getuser", lambda: pytest.fail("Kullanıcı adı okunmamalı"))
    prompt = manager.prefix() + "bir algoritma tasarla"
    result = manager.respond(brain, "gemini", "algoritma tasarla", "pencere adı", emit, cloud_prompt=prompt)
    assert result == prompt
    cloud = manager._cloud
    assert cloud.messages == [(prompt, None)] and cloud.facts() == ""
    assert "özel bellek" not in cloud._system_prompt()
    assert {t.name for t in cloud.registry.all()} == {"get_datetime", "web_search"}
    assert cloud.registry.execute("web_search", {}, safety.deny_all) == "engel"
    assert brain.messages == ["özel geçmiş"] and brain.facts() == "özel bellek"
    assert manager.last_usage()["cost"] == pytest.approx(0.006)
    assert manager.last_usage()["ms"] >= 0
    assert "pencere" not in json.dumps(manager.last_usage())
    manager.reset()
    assert manager._cloud is None


def test_no_cloud_fallback_or_remote_endpoint(manager, monkeypatch):
    brain = FakeBrain()
    manager.action("save", {"mode": "auto"})
    unavailable = Mock(side_effect=RuntimeError("kapalı"))
    monkeypatch.setattr(manager, "_local_brain", unavailable)
    assert "buluta gönderilmedi" in manager.respond(brain, "gemini", "ekranı analiz et", "özel", emit)
    monkeypatch.setattr(routing, "settings", replace(routing.settings, llama_url="http://other.test:8090"))
    assert "İstek gönderilmedi" in manager.respond(brain, "gemini", "selam", "özel", emit)
    with pytest.raises(RuntimeError):
        manager.see(brain, "gemini", "bak", "ABC")
    unavailable.assert_called_once()
    assert brain.messages == ["özel geçmiş"]
    assert manager.last_usage()["calls"] == 0


def test_attachments_and_screen_go_to_auxiliary_model(manager, monkeypatch):
    brain, aux = FakeBrain(), FakeBrain()
    aux.model_path, aux.mmproj = Path("test.gguf"), Path("mmproj.gguf")
    aux.see, aux.close = Mock(return_value="gördüm"), Mock()
    build = Mock(return_value=aux)
    monkeypatch.setattr(local, "LocalBrain", build)
    manager.action("save", {"mode": "auto", "adaptive": True, "profile": "gaming"})
    assert manager.respond(brain, "gemini", "analiz et", "özel", emit, images=["ABC"]) == "özel"
    assert aux.messages[-1] == ("özel", ["ABC"])
    assert aux.token_limit == 1024 and aux.loopback_only
    assert manager.see(brain, "gemini", "bak", "ABC") == "gördüm"
    build.assert_called_once_with(brain.registry, brain.facts, brain.confirm, replace_server=False)
    aux.mmproj = None
    assert "buluta gönderilmedi" in manager.respond(brain, "gemini", "analiz et", "özel", emit, images=["ABC"])
    assert manager.last_usage()["calls"] == 0
    assert brain.messages == ["özel geçmiş"]
    manager.reset()
    aux.close.assert_called_once()


def test_configuration_round_trip_and_recovery(manager, tmp_path):
    for profile in ("work", "gaming", "coding", "design", "personal"):
        state = manager.action("save", {"mode": "auto", "profile": profile, "idle_minutes": 3})
        assert state["ok"] and state["profiles"][profile]["name"] in manager.prefix()
        assert routing.RoutingManager(tmp_path).prefix() == manager.prefix()
    for bad in ({"mode": "unknown"}, {"idle_minutes": -1}, {"idle_minutes": True}, {"adaptive": 1},
                {"profile": "??? "}, {"claude_input": float("nan")}, {"gemini_input": -1}, {"unknown": 1}):
        assert not manager.action("save", bad)["ok"]
    assert routing.RoutingManager(tmp_path).action("state")["settings"] == state["settings"]
    (tmp_path / "routing.json").write_text("{", encoding="utf-8")
    assert routing.RoutingManager(tmp_path).action("state")["settings"]["mode"] == "private"


def test_usage_tool_calls_and_fast_task(manager):
    brain = FakeBrain()
    brain.start_usage()
    brain._count_usage(SimpleNamespace(input_tokens=100, output_tokens=5, cache_read_input_tokens=10,
                                       cache_creation_input_tokens=15), "", "")
    brain._count_usage({"prompt_tokens": 50, "completion_tokens": 2}, "", "")
    assert brain.usage == {"calls": 2, "input_tokens": 175, "output_tokens": 7, "estimated": False}
    brain._count_usage(None, "12345", "abc")
    assert brain.usage["estimated"] and brain.usage["input_tokens"] == 177 and brain.usage["output_tokens"] == 8
    manager.record_fast(11)
    assert manager.last_usage()["provider"] == "fast" and manager.last_usage()["ms"] == 11
    assert manager.last_usage()["cost"] == 0


def test_adaptive_sizing():
    gpu = {"vram": 16, "free": 12, "load": 12}
    normal = routing.resource_limits(20, 8, 32, 16, gpu, "default")
    assert "12B" in normal["model"] and normal["threads"] == 7
    assert "1–3B" in routing.resource_limits(20, 2, 6, 4, {}, "work")["model"]
    for cpu, free, card in ((95, 16, gpu), (12, 2, gpu), (10, 16, dict(gpu, load=88)), (10, 16, dict(gpu, free=1))):
        limited = routing.resource_limits(cpu, 8, 32, free, card, "default")
        assert all(limited[k] < normal[k] for k in ("threads", "batch", "ubatch", "context", "tokens"))


def test_server_launch_receives_adaptive_limits(tmp_path, monkeypatch):
    model = tmp_path / "stub.gguf"
    model.touch()
    monkeypatch.setattr(local, "settings", replace(local.settings, data_dir=tmp_path, llama_threads=0,
                                                   llama_ctx=16384, llama_batch=1024, llama_ubatch=256))
    monkeypatch.setattr(local, "current_llama_server", lambda: model)
    monkeypatch.setattr(local, "_gpu_vram_gb", lambda: None)
    monkeypatch.setattr(local, "_physical_threads", lambda: 8)
    monkeypatch.setattr(local, "server_alive", Mock(side_effect=[False, True]))
    starter = Mock()
    starter.return_value.poll.return_value = None
    monkeypatch.setattr(local.subprocess, "Popen", starter)
    monkeypatch.setattr(routing, "hardware_info", lambda profile: routing.resource_limits(92, 8, 32, 16, {}, profile))
    assert not routing.launch_limits(tmp_path)
    routing.RoutingManager(tmp_path).action("save", {"adaptive": True})
    local.start_server(model)
    args = starter.call_args.args[0]
    for flag, count in {"-t": 4, "-c": 8192, "-b": 256, "-ub": 64}.items():
        assert args[args.index(flag) + 1] == str(count)


def test_idle_unloads_only_owned_process_and_keeps_conversation(manager, monkeypatch):
    process = Mock()
    process.poll.return_value = None
    starter = Mock(side_effect=[process, RuntimeError("port dolu"), None])
    monkeypatch.setattr(local, "start_server", starter)
    monkeypatch.setattr(local, "server_alive", lambda: False)
    monkeypatch.setattr(local, "current_model", lambda: Path("test.gguf"))
    monkeypatch.setattr(local, "find_mmproj", lambda _: None)
    monkeypatch.setattr(local, "local_api_key", lambda: "test")
    brain = local.LocalBrain(Registry(), lambda: "", safety.deny_all)
    brain.messages = [{"role": "user", "content": "geçmiş"}]
    brain._call = lambda: {"content": "tamam"}
    manager._last_local -= 90
    manager.tick(brain)
    process.terminate.assert_not_called()
    manager.action("save", {"idle_minutes": 1})
    manager.tick(brain)
    process.terminate.assert_called_once()
    assert "açılamadı" in manager.respond(brain, "local", "soru", "soru", emit)
    assert manager.respond(brain, "local", "soru", "soru", emit) == "tamam"
    assert brain.messages[0]["content"] == "geçmiş"
    assert starter.call_count == 3 and not starter.call_args.kwargs["replace_server"]
    assert not brain.unload()  # Yeniden bağlanılan sunucu başkasının.
    brain.close()
    assert not brain._sleeping


def test_running_task_cannot_be_unloaded_or_reconfigured(manager):
    manager.action("save", {"idle_minutes": 1})
    manager._last_local -= 100
    entered = threading.Event()
    brain = FakeBrain()
    brain.model_path = Path("test.gguf")
    brain.unload = Mock()

    def wait_for_cancel(*args):
        entered.set()
        brain._cancel.wait(3)
        return TASK_CANCELLED_REPLY

    brain.respond = wait_for_cancel
    task = threading.Thread(target=manager.respond, args=(brain, "local", "deneme", "deneme", emit))
    task.start()
    try:
        assert entered.wait(2)
        manager.tick(brain)
        brain.unload.assert_not_called()
        assert not manager.action("save", {"mode": "auto"})["ok"]
    finally:
        manager.cancel()
        task.join(3)
    assert brain.is_cancelled() and not task.is_alive()


def test_fastpath_rechecks_policy_and_never_caches_dynamic_text():
    match = fastpath.match_command("Hesap makinesini aç")
    assert match[:2] == ("open_app", {"name": "calc"})
    match[1]["name"] = "changed"
    before = fastpath.cache_stats()
    assert fastpath.match_command("HESAP MAKİNESİNİ AÇ!")[1] == {"name": "calc"}
    assert fastpath.cache_stats()["hits"] == before["hits"] + 1
    assert fastpath.match_command("Ekran parlaklığını yüzde 30 yap")[1] == {"brightness": 30}
    assert fastpath.match_command("Pomodoro durumu")[1] == {"action": "status"}
    assert fastpath.match_command("Koyu temaya geç ve saati söyle") is None
    stats = fastpath.cache_stats()
    for _ in range(2):
        assert fastpath.match_command("5 dakika sonra raporumu hatırlat")[1]["message"] == "raporumu"
        assert fastpath.match_command("Spotify'da özel şarkımı çal")[1]["query"] == "özel şarkımı"
    assert fastpath.cache_stats() == stats
    reg = Registry()
    run = Mock(return_value="açıldı")
    reg.add(Tool("open_app", "", schema({"name": {}}), run))
    assert fastpath.try_fastpath("Hesap makinesini aç", reg, emit, safety.deny_all) == "açıldı"
    reg.policy_check = lambda *_: "HATA: engellendi"
    assert fastpath.try_fastpath("Hesap makinesini aç", reg, emit, safety.deny_all) == "HATA: engellendi"
    run.assert_called_once_with(name="calc")

import io
import sys
from dataclasses import replace
from unittest.mock import Mock

import pytest

from zyros import __main__ as cli
from zyros.brain import local
from zyros.builtin_skills.spotify_play import skill as spotify


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1254"])
def test_turkish_text_pipe(monkeypatch, encoding):
    raw = "Bugün günlerden ne?\r\nhayır\n".encode(encoding)
    stream = io.TextIOWrapper(io.BytesIO(raw), encoding="cp1254")
    monkeypatch.setattr(sys, "stdin", stream)
    assert cli._text_input("").strip() == "Bugün günlerden ne?"
    assert cli._text_input("").strip() == "hayır"
    with pytest.raises(EOFError):
        cli._text_input("")


@pytest.mark.parametrize("force_cpu", [True, False])
def test_cpu_retry_after_timeout(tmp_path, monkeypatch, force_cpu):
    model = tmp_path / "model.gguf"
    model.touch()
    monkeypatch.setenv("ZYROS_LLAMA_CPU_ONLY", str(int(force_cpu)))
    monkeypatch.setattr(local, "settings", replace(local.settings, data_dir=tmp_path))
    monkeypatch.setattr(local, "current_llama_server", lambda: model)
    monkeypatch.setattr(local, "_gpu_vram_gb", lambda: None)
    monkeypatch.setattr(local, "server_alive", Mock(side_effect=[False, True]))
    clock = [0, 1] if force_cpu else [0, 121, 122, 123]
    monkeypatch.setattr(local, "time", Mock(monotonic=Mock(side_effect=clock)))
    first, cpu = Mock(), Mock()
    cpu.poll.return_value = None
    spawn = Mock(side_effect=[cpu] if force_cpu else [first, cpu])
    monkeypatch.setattr(local.subprocess, "Popen", spawn)
    assert local.start_server(model, api_key="test") is cpu
    if not force_cpu:
        first.terminate.assert_called_once()
        first.wait.assert_called_once_with(timeout=local.STOP_TIMEOUT)
        assert "--device" not in spawn.call_args_list[0].args[0]
    args = spawn.call_args.args[0]
    assert args[args.index("--device") + 1] == "none"
    assert args[args.index("--api-key") + 1] == "test"
    assert args[args.index("--fit") + 1] == "off"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
@pytest.mark.parametrize("players,expected", [
    ("", "açık değil"),
    ("[pscustomobject]@{ MainWindowHandle=1; MainWindowTitle='Artist - Track' }",
     "Spotify pencere başlığı · Artist - Track · Oynatma durumu doğrulanamadı."),
])
def test_spotify_read_only_fallback(monkeypatch, players, expected):
    script = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
function Wait-Operation { throw 'offline' }
function Get-Process { """ + players + """ }
""" + spotify._SCRIPT.split("$manager = $null", 1)[1].replace("($managerType::RequestAsync())", "$null")
    monkeypatch.setattr(spotify, "_SCRIPT", script)
    assert expected in spotify.run(action="now_playing")


def test_cleanup_only_targets_own_server(monkeypatch):
    import psutil

    def server(port, key):
        proc = Mock(info={"name": "llama-server.exe"})
        proc.cmdline.return_value = ["llama-server.exe", "--port", port, "--alias", "zyros-local",
                                      "--api-key", key]
        return proc

    own = server("8090", "own")
    foreign = server("8090", "other")
    different_port = server("18090", "own")
    monkeypatch.setattr(local, "_existing_api_key", lambda: "own")
    monkeypatch.setattr(local, "server_alive", lambda: False)
    monkeypatch.setattr(psutil, "process_iter", lambda _: [foreign, different_port, own])
    assert local._stop_zyros_server("8090")
    foreign.terminate.assert_not_called()
    different_port.terminate.assert_not_called()
    own.terminate.assert_called_once()

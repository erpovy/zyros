"""Yalnızca yapay pencere, görüntü, ses ve tuşlarla yerel regresyon testleri."""
from __future__ import annotations

import json
import sys
import threading
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import numpy as np
import pytest
from PIL import Image

from zyros import context_assist as assist, ocr, vision
from zyros.tools.registry import Registry, Tool
from zyros.voice import dialogue, listener, speech


@pytest.fixture(autouse=True)
def isolated_voice(monkeypatch):
    monkeypatch.setattr(dialogue, "profile", dialogue.VoiceProfile())
    monkeypatch.setattr(dialogue, "playback", dialogue.PlaybackReference())
    monkeypatch.setattr(dialogue, "timings", dialogue.Timings())


@pytest.fixture
def screen(tmp_path, monkeypatch):
    fake = SimpleNamespace(
        window=Mock(return_value=assist.Window(42, "code", (-300, 20, 840, 620))),
        overlay=Mock(return_value=None), elements=Mock(return_value=[]),
        capture=Mock(side_effect=lambda box: Image.new("RGB", box[2:], "gray")),
        ocr=Mock(return_value=[]), notify=Mock(), confirm=Mock(return_value=False),
    )
    monkeypatch.setattr(assist, "_window", fake.window)
    monkeypatch.setattr(assist, "_overlay", fake.overlay)
    monkeypatch.setattr(assist, "_capture", fake.capture)
    monkeypatch.setattr(vision, "uia_elements", fake.elements)
    monkeypatch.setattr(ocr, "recognize_image", fake.ocr)
    fake.ctx = assist.ContextAssist(tmp_path, fake.notify, fake.confirm)
    fake.registry = Registry()
    fake.ctx.register(fake.registry)
    yield fake
    fake.ctx.close()


def line(text):
    return ocr.OcrLine(text, (-40, 100, 30, 119))


def test_opt_in_and_revocation(screen, tmp_path):
    ctx = screen.ctx
    for action in ("inspect", "app", "select", "highlight", "live"):
        assert not ctx.action(action)["ok"]
    for payload in ({"enabled": 1}, {"enabled": "false"}, {"screen": True}, []):
        assert not ctx.action("configure", payload)["ok"]
    assert ctx.local_reply("Burada projede ara") == assist._DISABLED
    assert ctx.local_reply("Ekrandaki hatayı açıkla.") == assist._DISABLED
    assert not ctx.action("configure", {"live": True, "share": True})["live"]
    ctx.check_once()
    assert not ctx.context("Yardım")
    ctx.action("configure", {"enabled": True})
    ctx.check_once()
    assert not ctx.context("Yardım")
    assert "kapalı" in screen.registry.execute("highlight_ui_target", {"target": "Ara"}, screen.confirm)
    screen.window.assert_not_called()
    screen.capture.assert_not_called()
    assert "VS Code" in ctx.local_reply("Hangi uygulama açık?")
    ctx.action("configure", {"live": True, "share": True})
    assert "projede ara" in ctx.context("Yardım")
    screen.window.return_value = replace(screen.window.return_value, process="private")
    assert not ctx.context("Yardım")
    assert "kapattım" in ctx.local_reply("Ekran takibini kapat.")
    state = ctx.action("status")
    assert not any(state[k] for k in ("enabled", "live", "share", "last"))
    assert not list(tmp_path.iterdir())
    ctx.close()
    assert not ctx.action("configure", {"enabled": True})["ok"]


@pytest.mark.parametrize(("text", "hint"), [
    ("0 errors", ""), ("Hata bulunamadı.", ""), ("No errors.", ""),
    ("0x80070005", "Erişim"), ("ModuleNotFoundError", "modülü"),
    ("ERR_NAME_NOT_RESOLVED", "Bağlantı"), ("Dosya bulunamadı", "Dosya"),
    ("SyntaxError", "söz dizimi"), ("404 Not Found", "sayfa"),
])
def test_turkish_and_english_errors(text, hint):
    advice = assist.error_advice([line(text)])
    assert hint in advice if hint else not advice


def test_selection_uses_only_requested_box_and_discards_ocr_text(screen):
    ctx = screen.ctx
    ctx.action("configure", {"enabled": True, "share": True})
    assert not ctx.action("select")["ok"]
    screen.capture.assert_not_called()
    region = (-132, 120, 200, 80)
    screen.overlay.return_value = region
    screen.ocr.return_value = [line("Permission denied secret.txt")]
    result = ctx.action("select")
    assert "Erişim" in result["last"]["result"]
    assert "secret.txt" in result["excerpt"]
    assert "secret.txt" not in json.dumps(ctx.action("status")) + ctx.context("Yardım")
    screen.capture.assert_called_once_with(region)
    assert screen.ocr.call_args.kwargs == {"origin": region[:2], "screen_size": region[2:]}
    assert "secret.txt" not in ctx.local_reply("Ekrandaki hata ne?")
    screen.ocr.return_value = []
    assert "Metin okunamadı" in ctx.local_reply("Ekrandaki hata ne?")


def test_selection_is_clipped_to_window_and_never_falls_back_to_full_screen(monkeypatch):
    from PIL import ImageGrab

    process = Mock(return_value=SimpleNamespace(stdout="-400,10,200,80"))
    grab = Mock()
    monkeypatch.setattr(assist.subprocess, "run", process)
    monkeypatch.setattr(vision, "hide_own_windows", Mock())
    monkeypatch.setattr(ImageGrab, "grab", grab)
    box = assist._overlay((-300, 20, 840, 620), True)
    assert box == (-300, 20, 100, 70)
    assert process.call_args.kwargs["env"]["ZYROS_FRAME"] == "-300,20,840,620,1"
    assist._capture(box)
    grab.assert_called_once_with(bbox=(-300, 20, -200, 90), all_screens=True)
    process.return_value.stdout = "9999,9999,80,80"
    assert assist._overlay((-300, 20, 840, 620), True) is None


def test_moved_window_or_revoked_permission_drops_results(screen):
    ctx = screen.ctx
    ctx.action("configure", {"enabled": True})
    win = screen.window.return_value
    screen.window.side_effect = [win, replace(win, hwnd=99)]
    assert not ctx.action("inspect")["ok"]
    screen.capture.assert_not_called()
    screen.window.side_effect = None

    def revoke(*args, **kwargs):
        ctx.action("configure", {"enabled": False})
        return [line("secret")]

    screen.ocr.side_effect = revoke
    result = ctx.action("inspect")
    assert not result["ok"] and not result["last"] and "secret" not in str(result)


def test_overlay_prefers_uia_then_ocr_without_clicks(screen):
    ctx = screen.ctx
    ctx.action("configure", {"enabled": True})
    screen.elements.return_value = [vision.UiElement("Kaydet", (-300, 20, -210, 70))]
    assert "işaretledim" in ctx.local_reply("Ekranda Kaydet düğmesini işaretle.")
    screen.overlay.assert_called_once_with((-300, 20, 97, 57), False)
    screen.capture.assert_not_called()
    screen.elements.side_effect = RuntimeError
    screen.ocr.return_value = [line("Kaydet")]
    assert ctx.action("highlight", {"target": "Kaydet"})["ok"]
    screen.overlay.assert_called_with((-47, 93, 84, 33), False)
    assert not ctx.action("highlight", {"target": "Kapat"})["ok"]
    assert screen.overlay.call_count == 2


def test_live_scan_debounces_and_respects_shutdown(screen, monkeypatch):
    ctx = screen.ctx
    screen.ocr.return_value = [line("Permission denied secret.txt")]
    clock = SimpleNamespace(monotonic=Mock(return_value=1))
    monkeypatch.setattr(assist, "time", clock)
    ctx.action("configure", {"enabled": True, "live": True})

    def tick(now):
        clock.monotonic.return_value = now
        ctx.check_once()
        assert ctx._scanning.acquire(timeout=2)
        ctx._scanning.release()

    tick(1)
    tick(3)
    tick(7)
    assert screen.capture.call_count == 2 and screen.ocr.call_count == 1
    assert "secret" not in str(screen.notify.call_args)
    screen.capture.side_effect = lambda box: Image.new("RGB", box[2:], "red")
    tick(13)
    assert screen.ocr.call_count == 2 and screen.notify.call_count == 1
    screen.window.return_value = replace(screen.window.return_value, hwnd=43)
    tick(19)
    assert screen.notify.call_count == 2
    ctx.close()
    tick(25)
    assert screen.capture.call_count == 4


def test_app_shortcuts_preserve_policy_and_check_focus_after_approval(screen):
    ctx = screen.ctx
    ctx.action("configure", {"enabled": True})
    press = Mock(return_value="ok")
    screen.registry.add(Tool("press_keys", "", {}, press, uses_input=True, mutating=True))
    command = "Burada projede ara."
    assert "tanımlı değil" in ctx.local_reply("Burada yeni sekme aç")
    screen.registry.policy_check = lambda tool, args: "engellendi" if tool.mutating else None
    assert ctx.local_reply(command) == "engellendi"
    screen.registry.policy_check = None
    screen.registry.on_input = lambda: setattr(screen.window, "return_value", replace(screen.window.return_value, hwnd=98))
    assert "gönderilmedi" in ctx.local_reply(command)
    press.assert_not_called()
    screen.registry.on_input = None
    assert ctx.local_reply(command) == "ok"
    press.assert_called_once_with(keys="ctrl+shift+f")
    assert screen.registry.get("press_keys").func is press


def test_profile_persists_without_permissions(screen, tmp_path):
    ctx = screen.ctx
    ctx.action("configure", {"enabled": True, "live": True, "share": True})
    for invalid in ({"speed": True}, {"volume": 120}, {"pause_ms": 0}, {"style": "other"}, {"echo": 1}):
        assert not ctx.action("profile", invalid)["ok"]
    assert not list(tmp_path.iterdir())
    saved = ctx.action("profile", {"style": "calm", "speed": 110, "volume": 80, "echo": False})
    options = dialogue.profile.piper_options(1.0)
    assert options["length_scale"] == pytest.approx(1.08 / 1.10)
    assert options["volume"] == 0.8
    assert json.loads((tmp_path / "voice-profile.json").read_text()) == saved["profile"]
    ctx.close()
    again = assist.ContextAssist(tmp_path, Mock())
    state = again.action("status")
    assert not state["enabled"] and state["profile"] == saved["profile"]
    again.close()


def test_timing_markers_are_first_only_and_reset(screen, monkeypatch):
    clock = SimpleNamespace(monotonic=Mock(side_effect=[1.1, 1.2, 1.35, 1.6, 1.98, 2.0]))
    monkeypatch.setattr(dialogue, "time", clock)
    dialogue.timings.recognition(1.0)
    ctx = screen.ctx
    ctx.voice_start()
    ctx.voice_token()
    ctx.voice_token()
    ctx.voice_complete()
    dialogue.timings.mark("audio")
    assert ctx.action("status")["timings"] == {"asr": 100, "first": 150, "complete": 400}
    ctx.voice_start()
    assert ctx.action("status")["timings"] == {"asr": 100}


def test_echo_filter_reduces_delayed_playback_preserving_other_speech():
    ref = dialogue.PlaybackReference()
    rng = np.random.default_rng(33)
    pcm = rng.integers(-28000, 28000, size=2000, dtype=np.int16)
    ref.output(pcm, 16000)
    echo = pcm[300:780].astype(np.float32) / 65536
    user = rng.normal(0, 0.04, size=480).astype(np.float32)
    assert np.max(np.abs(ref.reduce(echo))) < 1e-5
    assert np.linalg.norm(ref.reduce(echo + user) - user) < np.linalg.norm(user) * 0.15
    np.testing.assert_array_equal(ref.reduce(user), user)
    ref.clear()
    np.testing.assert_array_equal(ref.reduce(echo), echo)


@pytest.mark.parametrize(("speaking", "frames"), [(False, 19), (True, 12)])
def test_barge_in_shortens_end_silence(speaking, frames):
    segmenter = listener.Segmenter(is_tts_speaking=lambda: speaking)
    for _ in range(10):
        segmenter.feed(np.full(listener.FRAME, .18, np.float32))
    quiet = np.zeros(listener.FRAME, np.float32)
    for _ in range(frames - 1):
        assert segmenter.feed(quiet) is None
    assert segmenter.feed(quiet) is not None


def test_streaming_clauses_and_overlapping_synthesis():
    assert speech.sentences("Prof. A. Kaya geldi. Merhaba.") == ["Prof. A. Kaya geldi.", "Merhaba."]
    buf = speech.SentenceBuffer()
    assert not buf.feed("Merhaba, Dr. ")
    assert buf.feed("Ayşe ile yaptığınız görüşmeden sonra, ") == [
        "Merhaba, Dr. Ayşe ile yaptığınız görüşmeden sonra,"
    ]
    speaker = object.__new__(speech.Speaker)
    speaker._stop = threading.Event()
    next_ready = threading.Event()
    played = []

    def synthesize(text):
        if text == "iki":
            next_ready.set()
        return text, 16000

    def play(sd, audio, rate, level):
        assert next_ready.wait(2)
        played.append(audio)

    speaker.synthesize = synthesize
    speaker._play = play
    speaker._speak(None, ["bir", "iki"], None)
    assert played == ["bir", "iki"]


def test_cancelled_stream_cannot_replay_or_drop_next_turn(monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace())
    speaker = object.__new__(speech.Speaker)
    speaker._lock = threading.Lock()
    speaker._turn = object()
    speaker._stop = threading.Event()
    speaker.speaking = threading.Event()
    speaker.synthesize = Mock(side_effect=lambda text: (text, 16000))
    speaker._play = Mock()
    with speaker._lock:
        old = speaker.open_stream()
        old.push("Eski mesajı söyle. ")
        speaker.stop()
        new = speaker.open_stream()
        new.push("Yeni mesajı söyle. ")
    assert not old.finish()
    assert new.finish()
    speaker.synthesize.assert_called_once_with("Yeni mesajı söyle.")
    speaker._play.assert_called_once()
    waiting = speaker.open_stream()
    assert speaker.speaking.wait(2)
    speaker.stop()
    waiting._thread.join(timeout=2)
    assert not waiting._thread.is_alive() and not speaker.speaking.is_set()
    assert not waiting.finish()


def test_playback_abort_and_first_audio():
    speaker = object.__new__(speech.Speaker)
    speaker._stop = threading.Event()
    sd = MagicMock()
    output = sd.OutputStream.return_value.__enter__.return_value
    output.write.side_effect = lambda samples: speaker._stop.set()
    dialogue.timings.start()
    speaker._play(sd, np.zeros(2400, np.int16), 16000, None)
    assert output.write.call_count == 1 and output.abort.call_count == 1
    assert "audio" in dialogue.timings.snapshot()

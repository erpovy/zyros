import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from zyros.voice import listener, speech
from zyros.voice.wake import is_yes, split_wake


@pytest.mark.parametrize("heard,command", [
    ("Zyros,sesi aç", "sesi aç"),
    ("Hey Zyros:Spotify aç", "Spotify aç"),
    ("Zyros, saat 12:30 için alarm kur", "saat 12:30 için alarm kur"),
    ("Zyros A:B not al", "A:B not al"),
    ("…Zyros!Müzik çal", "Müzik çal"),
])
def test_wake_punctuation(heard, command):
    assert split_wake(heard, ("zyros",)) == (True, command)


def test_longest_wake_phrase():
    assert split_wake("Hey Akıllı Asistan,ışığı aç", ("akıllı", "akıllı asistan")) == (True, "ışığı aç")
    assert split_wake("Akıllı saat", ("akıllı asistan",)) == (False, "")


@pytest.mark.parametrize("phrase", ["evet ama bekle", "tamam vazgeçtim", "onayla demedim",
                                     "evet değil", "kabul etmiyorum", "evet ama emin değilim"])
def test_uncertain_confirmation(phrase):
    assert is_yes(phrase) is not True


@pytest.mark.parametrize("phrase", ["evet lütfen", "devam et", "kabul ediyorum", "onaylıyorum"])
def test_clear_confirmation(phrase):
    assert is_yes(phrase) is True


def test_stereo_and_nonfinite_samples():
    signal = np.sin(np.arange(960) / 12).astype(np.float32)
    stereo = np.column_stack((signal, -signal))
    assert np.allclose(listener._mixdown_mono(stereo), signal)
    signal[:3] = [np.inf, -np.inf, np.nan]
    assert np.isfinite(listener._mixdown_mono(signal)).all()
    prepared = speech.prepare_audio(signal)
    assert prepared.size and np.isfinite(prepared).all()
    assert listener._mixdown_mono(np.empty((0, 2))).size == 0


def make_listener(monkeypatch, texts):
    monkeypatch.setattr(listener, "Recognizer", lambda: SimpleNamespace())
    monkeypatch.setattr(listener, "current_mic_device", lambda: "")
    obj = listener.Listener(texts.append, lambda v: None, lambda: False, smart_vad=False)
    obj._running.set()
    return obj


@pytest.mark.parametrize("change", ["switch", "mute", "stop"])
def test_superseded_transcript_is_not_dispatched(monkeypatch, change):
    texts = []
    obj = make_listener(monkeypatch, texts)
    obj._segments.put(np.ones(480))
    def transcribe(segment):
        if change == "switch":
            obj.set_device("new")
        elif change == "mute":
            obj.is_muted = lambda: True
        else:
            obj.stop()
        return "eski komut"
    obj.recognizer.transcribe = transcribe
    obj.on_event = lambda event: obj.stop()
    obj.on_text = lambda text: (texts.append(text), obj.stop())
    obj._transcribe()
    assert not texts


def test_input_recovers_after_first_frame(monkeypatch):
    obj = make_listener(monkeypatch, [])
    opened = []
    monkeypatch.setattr(listener, "is_mic_privacy_blocked", lambda: False)
    monkeypatch.setattr(listener, "DEAD_STREAM_SECONDS", 0)
    monkeypatch.setattr(listener, "resolve_mic_candidates", lambda name: [(1, 16000, "mic")])
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace())

    def open_stream(sd, device, rate, callback):
        opened.append(device)
        if len(opened) == 1:
            callback(np.ones((480, 1), dtype=np.float32), 480, None, None)
        else:
            obj.stop()
        return MagicMock(), rate

    monkeypatch.setattr(listener, "_open_input_stream", open_stream)
    timer = threading.Timer(3, obj.stop)
    timer.start()
    try:
        obj._capture()
    finally:
        timer.cancel()
    assert opened == [1, 1]


def test_stalled_microphone_only_recovers_after_audio(monkeypatch):
    obj = make_listener(monkeypatch, [])
    events = []
    opened = []
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace())
    monkeypatch.setattr(listener, "is_mic_privacy_blocked", lambda: False)
    monkeypatch.setattr(listener, "DEAD_STREAM_SECONDS", 0)
    monkeypatch.setattr(listener, "resolve_mic_candidates", lambda name: [(1, 16000, "A"), (2, 16000, "B")])

    def open_stream(sd, device, rate, callback):
        opened.append(device)
        if len(opened) == 2:
            callback(np.ones((480, 1), dtype=np.float32), 480, None, None)
        if len(opened) > 2:
            obj.stop()
        return MagicMock(), rate

    def observe(event):
        events.append((event["phase"], obj.active_mic))
        if event["phase"] == "mic_ready" and len(opened) == 2:
            obj.stop()

    obj.on_event = observe
    monkeypatch.setattr(listener, "_open_input_stream", open_stream)
    obj._capture()
    assert opened == [1, 2]
    assert events == [("mic_fallback", ""), ("mic_ready", "B")]


def test_stream_start_failure_counts_all_devices_once(monkeypatch):
    obj = make_listener(monkeypatch, [])
    events = []
    obj.on_event = lambda event: events.append(event["phase"])
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace())
    monkeypatch.setattr(listener, "is_mic_privacy_blocked", lambda: False)
    monkeypatch.setattr(listener, "resolve_mic_candidates", lambda name: [(1, 16000, "A"), (2, 16000, "B")])
    opened = []

    def open_stream(sd, device, rate, callback):
        opened.append(device)
        stream = MagicMock()
        stream.__enter__.side_effect = OSError("device unavailable")
        return stream, rate

    monkeypatch.setattr(listener, "_open_input_stream", open_stream)
    monkeypatch.setattr(listener, "time", SimpleNamespace(sleep=lambda delay: obj.stop() if len(opened) >= 4 else None))
    obj._capture()
    assert opened == [1, 2, 2, 1]
    assert events == ["mic_error"]
    assert obj.mic_error and not obj.active_mic


def test_output_resamples_to_native_rate_once():
    speaker = object.__new__(speech.Speaker)
    speaker._stop = threading.Event()
    stream = MagicMock()
    sd = MagicMock()
    sd.PortAudioError = OSError
    sd.OutputStream.side_effect = [OSError("rate"), stream]
    sd.query_devices.return_value = {"default_samplerate": 48000}
    speaker._play(sd, np.zeros(1600, np.int16), 16000, None)
    assert [call.kwargs["samplerate"] for call in sd.OutputStream.call_args_list] == [16000, 48000]
    writes = stream.__enter__.return_value.write.call_args_list
    assert sum(len(call.args[0]) for call in writes) == 4800


def test_failed_cpu_load_preserves_device(monkeypatch, tmp_path):
    model = object.__new__(speech.Recognizer)
    model._lock = threading.Lock()
    model.model_dir = tmp_path
    model.device = "cuda"
    model.model = MagicMock()
    model.model.transcribe.side_effect = RuntimeError("gpu")
    module = SimpleNamespace(WhisperModel=MagicMock(side_effect=RuntimeError("cpu")))
    monkeypatch.setitem(sys.modules, "faster_whisper", module)
    with pytest.raises(RuntimeError, match="cpu"):
        model.transcribe(np.sin(np.arange(16000)))
    assert model.device == "cuda"


@pytest.mark.parametrize("original,expected", [
    ("29.02.2024 saat 09:30", "29 Şubat 2024 saat 9 30"),
    ("29.02.2025 saat 25:90", "29.02.2025 saat 25:90"),
    ("saat 14:00", "saat 14"),
    ("2,5 kg ve 300 ml", "2,5 kilogram ve 300 mililitre"),
    ("-5°C ve 120 km/h", "-5 derece Celsius ve 120 kilometre bölü saat"),
    ("v3.15.0 ve 192.168.1.1", "v3.15.0 ve 192.168.1.1"),
    ("Saat 12:30:15", "Saat 12:30:15"),
])
def test_turkish_pronunciation(original, expected):
    assert speech.spoken_units(original) == expected


def test_stream_does_not_read_code_across_chunks():
    message = "İlk cümle hazır. £gizli komut. daha fazla£ İşlem bitti."
    message = message.replace("£", chr(96))
    for split in range(len(message)):
        buf = speech.SentenceBuffer()
        heard = buf.feed(message[:split]) + buf.feed(message[split:]) + buf.flush()
        assert " ".join(heard) == "İlk cümle hazır. İşlem bitti."
    assert speech.clean_for_speech("Bitti. <think>gizli") == "Bitti."


@pytest.mark.parametrize("muted,sid,expected", [(False, 1, True), (True, 1, False), (False, 2, False)])
def test_replay_speaks_without_rerunning_or_crossing_chats(muted, sid, expected):
    from zyros.app import Zyros
    speaker = MagicMock()
    app = SimpleNamespace(_task_cancel=threading.Event(), awareness=MagicMock(),
                          speaker=speaker, memory=SimpleNamespace(current_session_id=sid),
                          _last_spoken_reply=(1, "Kaydedildi."), tts_muted=muted,
                          state=MagicMock(), ui=MagicMock(), input_lock=MagicMock())
    state, _ = Zyros._execute_one(app, "Bir daha söyle!")
    assert (state == "done") == expected
    assert speaker.say.call_count == int(expected)
    if expected:
        assert speaker.say.call_args.args == ("Kaydedildi.",)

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

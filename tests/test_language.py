import threading
from types import SimpleNamespace

import numpy as np
import pytest

from zyros import language, prefs, setup_deps
from zyros.__main__ import HudApi
from zyros.brain.prompt import system_prompt
from zyros.studio import split_request
from zyros.voice import speech
from zyros.voice.wake import is_yes, split_wake


def test_startup_language(tmp_path, monkeypatch):
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    monkeypatch.setattr(language, "system_language", lambda: "tr_TR")
    prefs.save(theme="gold")
    api = HudApi()
    assert api.interface_language("en") == "en"
    assert api.interface_language()["choice"] == "en"
    assert api.interface_language("auto") == "tr"
    assert prefs.load()["theme"] == "gold"
    assert language.resolve("auto", "de-DE") == "en"
    assert language.resolve("tr", "en-US") == "tr"
    with pytest.raises(ValueError):
        api.interface_language("invalid")


@pytest.mark.parametrize("code,voice", [("tr", "fahrettin"), ("en", "lessac")])
def test_voice_pipeline(monkeypatch, code, voice):
    monkeypatch.setattr(language, "ACTIVE", code)
    monkeypatch.setattr(language, "ENGLISH", code == "en")
    assert setup_deps.dependency_status()[-1]["id"] == voice
    assert speech.PIPER_VOICE_CATALOG[voice]["filename"].startswith(code + "_")
    assert ("Always answer in English" in system_prompt("")) == (code == "en")
    recorded = {}
    def transcribe(audio, **kw):
        recorded.update(kw)
        return [], None
    rec = speech.Recognizer.__new__(speech.Recognizer)
    rec.device = "cpu"
    rec.model_dir = prefs.PATH.parent / "small"
    rec.model = SimpleNamespace(transcribe=transcribe)
    rec._lock = threading.Lock()
    monkeypatch.setattr(speech, "prepare_audio", lambda audio: audio)
    rec.transcribe(np.ones(16000))
    assert recorded["language"] == code
    assert ("open the workspace" in recorded["initial_prompt"]) == (code == "en")


def test_english_voice_and_plan():
    assert split_wake("Hey Zyros, open tasks", ("zyros",)) == (True, "open tasks")
    assert is_yes("Yes, please.") is True
    assert is_yes("No!") is False
    for ambiguous in ("yes but don't", "no yes", "yes cancel", "yes not now"):
        assert is_yes(ambiguous) is not True
    assert split_request("read the file and then summarize") == ["read the file", "summarize"]
    assert len(split_request("Compare the sheets")) == 4

import pytest

from zyros.builtin_skills.gunluk_not import skill as notes
from zyros.fastpath import match_command
from zyros.skills import BUILTIN_SKILLS_DIR, SkillManager
from zyros.tools.registry import Registry
from zyros.builtin_skills.sistem_saglik import skill as health
from zyros.builtin_skills.youtube_play import skill as youtube
from zyros.builtin_skills.tarayici_asistan import skill as browser
from zyros import web


def test_power_read_only_and_fail_closed(tmp_path):
    registry = Registry()
    SkillManager(tmp_path, registry, lambda q: False, BUILTIN_SKILLS_DIR).load_all()
    tool = registry.get("skill_guc_ve_zamanlayici")
    for action in ("battery", "uptime"):
        assert not registry.risks_for(tool, {"action": action})
    for action in ("shutdown", "lock", "restart", "sleep", "other", None):
        assert "delete" in registry.risks_for(tool, {"action": action})


def test_explicit_math_and_base64():
    for prompt in ("17 çarpı 23 kaç eder? Hesaplama aracını kullan.", "Hesap makinesiyle 17 * 23 hesapla"):
        assert match_command(prompt)[:2] == (
            "skill_hesap_birim_donustur", {"action": "calc", "expression": "17*23"})
    assert match_command("Veri dönüştürücü ile Zyros metnini base64 kodla.")[1] == {
        "action": "encode", "algo": "base64", "text": "Zyros"}
    assert match_command("17 çarpı 23 hesapla ve not al") is None


def test_unexecuted_tool_text_is_not_success():
    from zyros.brain.local import LocalBrain
    from zyros.brain.base import FailedReply
    brain = object.__new__(LocalBrain)
    brain.messages = []
    brain.process = None
    attempts = []
    def fake_call():
        attempts.append(brain.messages[-1]["content"])
        return {"content": "Çevirmen aracını kullanıyorum."}
    brain._call = fake_call
    result = brain.respond("Dil tespit et", lambda *_: None)
    assert isinstance(result, FailedReply)
    assert len(attempts) == 2 and brain.messages[0]["content"] == attempts[0]


def test_turkish_note_dates():
    assert notes._parse_date("20.12.2026") == "2026-12-20"
    assert notes._parse_date("1.2.2026") == "2026-02-01"
    for invalid in ("31.02.2026", "2026-02-31", "../notes"):
        with pytest.raises(ValueError):
            notes._parse_date(invalid)


def test_no_battery(monkeypatch):
    monkeypatch.setattr(health.psutil, "sensors_battery", lambda: None)
    assert "pil bildirmiyor" in health.run(section="battery")


def test_youtube_failure(monkeypatch):
    def offline(*args, **kwargs):
        raise youtube.httpx.ConnectError("offline")
    monkeypatch.setattr(youtube.httpx, "get", offline)
    assert youtube.run("müzik", action="search").startswith("HATA:")


def test_research_reads_requested_url(monkeypatch):
    def collect(urls):
        assert urls == ["https://example.org"]
        return {"sources": [{"title": "Example", "url": urls[0], "text": "Demo", "retrieved": "now"}], "errors": []}
    monkeypatch.setattr(web, "collect", collect)
    assert "Example" in browser.run("research", url="https://example.org", query="başlık")

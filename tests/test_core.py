"""Zyros çekirdek testleri: onay kuralları, uyandırma, araç kaydı, hafıza, yetenek üretme, VAD."""
from __future__ import annotations

import numpy as np
import pytest

from zyros import safety
from zyros.memory import Memory
from zyros.skills import SkillManager, validate_code
from zyros.tools.registry import Registry, Tool, schema
from zyros.voice.listener import FRAME, Segmenter
from zyros.voice.wake import is_yes, split_wake

WAKE = ("zyros", "ziros", "zairos", "sayros")


# --- onay kuralları -----------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Remove-Item C:\\temp\\a.txt", "os.remove(path)", "shutil.rmtree(folder)", "del /q file.txt",
    "rm -rf build", "Path(p).unlink()", "DELETE FROM users", "winget uninstall spotify",
])
def test_delete_detected(text: str) -> None:
    assert "delete" in safety.classify_text(text)


@pytest.mark.parametrize("text", [
    "https://shop.com/checkout", "Satın al düğmesine bas", "ödeme sayfasını aç", "card_number = 1", "siparişi tamamla",
])
def test_payment_detected(text: str) -> None:
    assert "payment" in safety.classify_text(text)


@pytest.mark.parametrize("text", [
    "Get-ChildItem C:\\Users", "print('merhaba')", "Start-Process notepad", "dir C:\\", "model.predict(x)",
    "https://www.youtube.com/results?search_query=lofi",
])
def test_safe_commands_not_flagged(text: str) -> None:
    assert safety.classify_text(text) == set()


def _registry_with(tool: Tool) -> Registry:
    reg = Registry()
    reg.add(tool)
    return reg


def test_risky_tool_blocked_without_approval() -> None:
    calls = []
    reg = _registry_with(Tool("sil", "", schema({"p": {"type": "string"}}), lambda p: calls.append(p) or "ok",
                              risks=frozenset({"delete"})))
    out = reg.execute("sil", {"p": "x"}, confirm=lambda q: False)
    assert "ONAYLAMADI" in out and calls == []


@pytest.mark.parametrize("english,word", [(False, "silme"), (True, "deletion")])
def test_risky_tool_runs_with_approval(monkeypatch, english, word) -> None:
    monkeypatch.setattr("zyros.language.ENGLISH", english)
    questions = []
    reg = _registry_with(Tool("sil", "", schema({"p": {"type": "string"}}), lambda p: "silindi",
                              risks=frozenset({"delete"})))
    out = reg.execute("sil", {"p": "x"}, confirm=lambda q: questions.append(q) or True)
    assert out == "silindi" and word in questions[0] and '"p": "x"' in questions[0]


def test_scanned_args_trigger_confirmation() -> None:
    reg = _registry_with(Tool("ps", "", schema({"command": {"type": "string"}}), lambda command: "ran", scan_args=True))
    assert "ONAYLAMADI" in reg.execute("ps", {"command": "Remove-Item a.txt"}, confirm=safety.deny_all)
    assert reg.execute("ps", {"command": "Get-Date"}, confirm=safety.deny_all) == "ran"


def test_tool_errors_are_returned_not_raised() -> None:
    reg = _registry_with(Tool("boom", "", schema({}), lambda: 1 / 0))
    assert reg.execute("boom", {}, safety.deny_all).startswith("HATA (ZeroDivisionError)")
    assert "eksik argüman" in _registry_with(Tool("t", "", schema({"a": {"type": "string"}}), lambda a: a)).execute("t", {}, safety.deny_all)
    assert "araç yok" in Registry().execute("yok", {}, safety.deny_all)


# --- uyandırma ve evet/hayır -----------------------------------------------------

@pytest.mark.parametrize("text,command", [
    ("Zyros, Chrome'u aç.", "Chrome'u aç"),
    ("Hey Ziros sesi kıs", "sesi kıs"),
    ("Zairos", ""),
    ("Sayros bugün hava nasıl?", "bugün hava nasıl"),
    ("ZYROS hesap makinesini aç", "hesap makinesini aç"),
])
def test_wake_word(text: str, command: str) -> None:
    assert split_wake(text, WAKE) == (True, command)


@pytest.mark.parametrize("text", [
    "Bugün hava çok güzel",
    "Yarın toplantı var",
    "sıradan bir cümle zyros",
    "sırası gelince bakarız",
    "bu gün zyros hakkında konuştuk",
])
def test_no_wake_word(text: str) -> None:
    assert split_wake(text, WAKE)[0] is False


def test_yes_no() -> None:
    assert is_yes("Evet, onaylıyorum.") is True
    assert is_yes("Hayır, iptal et") is False
    assert is_yes("Ne dedin?") is None
    assert is_yes("EVET") is True


# --- hafıza --------------------------------------------------------------------

def test_memory_roundtrip(tmp_path) -> None:
    mem = Memory(tmp_path / "m.db")
    mem.remember("Kullanıcının adı Darko")
    mem.remember("Kullanıcının adı Darko")  # tekrar eklenmez
    assert len(mem.facts()) == 1
    assert "Darko" in mem.prompt_block()
    fact_id = mem.facts()[0][0]
    assert mem.search("darko")
    assert mem.forget(fact_id) == "Unutuldu."
    assert mem.facts() == []


# --- yetenek üretme --------------------------------------------------------------

GOOD = "def run(a, b):\n    return str(int(a) + int(b))\n"


def test_validate_code() -> None:
    assert validate_code(GOOD) is None
    assert "run" in validate_code("x = 1")
    assert "Sözdizimi" in validate_code("def run(:")


def test_create_and_use_skill(tmp_path) -> None:
    reg = Registry()
    mgr = SkillManager(tmp_path, reg, confirm=safety.deny_all)
    out = mgr.create_skill("topla", "İki sayıyı toplar", GOOD,
                           schema({"a": {"type": "integer"}, "b": {"type": "integer"}}), {"a": 2, "b": 3})
    assert "öğrenildi" in out and "5" in out
    assert reg.execute("skill_topla", {"a": 40, "b": 2}, safety.deny_all).startswith("42")
    # Yeniden yükleme: yeni süreçte de aynı yetenek gelir.
    reg2 = Registry()
    assert SkillManager(tmp_path, reg2, safety.deny_all).load_all() == 1
    assert reg2.get("skill_topla") is not None


def test_failing_skill_not_saved(tmp_path) -> None:
    reg = Registry()
    mgr = SkillManager(tmp_path, reg, confirm=safety.deny_all)
    out = mgr.create_skill("bozuk", "hata", "def run():\n    raise ValueError('kırık')\n")
    assert "TEST BAŞARISIZ" in out and "kırık" in out
    assert reg.get("skill_bozuk") is None and mgr.list_skills() == []


def test_skill_update_keeps_backup(tmp_path) -> None:
    mgr = SkillManager(tmp_path, Registry(), confirm=safety.deny_all)
    mgr.create_skill("selam", "selam", "def run():\n    return 'v1'\n")
    out = mgr.create_skill("selam", "selam", "def run():\n    return 'v2'\n")
    assert "sürüm 2" in out
    assert (tmp_path / ".history" / "selam-v1" / "skill.py").exists()


def test_risky_skill_needs_approval(tmp_path) -> None:
    reg = Registry()
    mgr = SkillManager(tmp_path, reg, confirm=safety.deny_all)
    code = "import os\ndef run(path=''):\n    return 'would os.remove(path)'\n"
    assert "onaylamadı" in mgr.create_skill("temizle", "dosya siler", code)
    approve = SkillManager(tmp_path, reg, confirm=lambda q: True)
    assert "öğrenildi" in approve.create_skill("temizle", "dosya siler", code)
    # Kaydedildikten sonra her çalıştırmada onay ister.
    assert "ONAYLAMADI" in reg.execute("skill_temizle", {}, safety.deny_all)


def test_skill_name_validated(tmp_path) -> None:
    mgr = SkillManager(tmp_path, Registry(), confirm=safety.deny_all)
    assert mgr.create_skill("../kaçış", "x", GOOD).startswith("HATA")


# --- ses parçalama (VAD) ------------------------------------------------------------

def test_segmenter_finds_speech_between_silence() -> None:
    seg = Segmenter()
    rng = np.random.default_rng(0)
    silence = lambda n: [rng.normal(0, 0.002, FRAME).astype("float32") for _ in range(n)]
    speech = [(0.2 * np.sin(np.arange(FRAME) / 5)).astype("float32") for _ in range(40)]
    outputs = [seg.feed(f) for f in silence(50) + speech + silence(40)]
    segments = [o for o in outputs if o is not None]
    assert len(segments) == 1
    assert len(segments[0]) >= 40 * FRAME


def test_segmenter_ignores_click() -> None:
    seg = Segmenter()
    frames = [np.zeros(FRAME, "float32")] * 20 + [np.full(FRAME, 0.3, "float32")] * 3 + [np.zeros(FRAME, "float32")] * 50
    assert all(seg.feed(f) is None for f in frames)


# --- inceleme bulguları için regresyon testleri ----------------------------------

@pytest.mark.parametrize("text", [
    'os.system("del a.txt")', 'subprocess.run(["rm","-rf","x"])', '[IO.File]::Delete("a")',
    "import os\nos.remove('a')", "Get-Date\nRemove-Item x",
])
def test_delete_bypasses_closed(text: str) -> None:
    assert "delete" in safety.classify_text(text)


def test_multiline_args_scanned_raw() -> None:
    reg = _registry_with(Tool("py", "", schema({"code": {"type": "string"}}), lambda code: "ran", scan_args=True))
    assert "ONAYLAMADI" in reg.execute("py", {"code": "import os\nos.remove('a')"}, safety.deny_all)


def test_empty_required_list_respected() -> None:
    assert schema({"text": {}}, [])["required"] == []


def test_skill_args_scanned(tmp_path) -> None:
    reg = Registry()
    mgr = SkillManager(tmp_path, reg, confirm=safety.deny_all)
    mgr.create_skill("calistir", "komut", "def run(cmd=''):\n    return cmd\n",
                     schema({"cmd": {"type": "string"}}, []))
    assert "ONAYLAMADI" in reg.execute("skill_calistir", {"cmd": "rd /s /q C:\\x"}, safety.deny_all)
    assert "onaylamadı" in mgr.create_skill("calistir2", "k", "def run(cmd=''):\n    return cmd\n",
                                            test_args={"cmd": "Remove-Item C:\\x"})


def test_overwrite_needs_approval(tmp_path) -> None:
    from zyros.tools import system
    reg = Registry()
    system.register(reg)
    target = tmp_path / "a.txt"
    target.write_text("eski", encoding="utf-8")
    assert "ONAYLAMADI" in reg.execute("write_file", {"path": str(target), "content": "yeni"}, safety.deny_all)
    assert target.read_text(encoding="utf-8") == "eski"
    assert "Yazıldı" in reg.execute("write_file", {"path": str(target), "content": "+", "append": True}, safety.deny_all)
    assert "Yazıldı" in reg.execute("write_file", {"path": str(tmp_path / "b.txt"), "content": "x"}, safety.deny_all)


def test_dynamic_risk_error_fails_safe() -> None:
    def broken(_args):
        raise OSError("ölçülemedi")
    reg = _registry_with(Tool("t", "", schema({}), lambda: "ran", dynamic_risks=broken))
    assert "ONAYLAMADI" in reg.execute("t", {}, safety.deny_all)


# --- Gemini beyni ------------------------------------------------------------

def test_gemini_requires_key(monkeypatch):
    from zyros import vault
    from zyros.brain.gemini import GeminiBrain
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(vault.keyring, "get_password", lambda *a: None)
    with pytest.raises(RuntimeError):
        GeminiBrain(Registry(), lambda: "", safety.deny_all)


def test_gemini_tool_loop_and_rate_limit(monkeypatch):
    import httpx
    from zyros.brain import gemini
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    reg = _registry_with(Tool("saat", "", schema({}), lambda: "12:00"))
    brain = gemini.GeminiBrain(reg, lambda: "", safety.deny_all)
    replies = [
        {"role": "assistant", "content": None,
         "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "saat", "arguments": "{}"}}]},
        {"role": "assistant", "content": "Saat on iki."},
    ]
    seen = []

    def fake_post(url, json, headers, timeout):
        seen.append((url, headers, json))
        req = httpx.Request("POST", url)
        return httpx.Response(200, json={"choices": [{"message": replies[len(seen) - 1]}]}, request=req)

    monkeypatch.setattr(httpx, "post", fake_post)
    assert brain.respond("saat kaç", lambda *_: None) == "Saat on iki."
    assert seen[0][0] == gemini.GEMINI_URL
    assert seen[0][1]["Authorization"] == "Bearer test-key"
    assert seen[1][2]["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "content": "12:00"}

    def limited(url, json, headers, timeout):
        return httpx.Response(429, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", limited)
    assert "sınır" in brain.respond("tekrar", lambda *_: None)


def test_vault_prefers_env_then_keyring(monkeypatch):
    from zyros import vault
    store = {}
    monkeypatch.setattr(vault.keyring, "set_password", lambda svc, k, v: store.__setitem__((svc, k), v))
    monkeypatch.setattr(vault.keyring, "get_password", lambda svc, k: store.get((svc, k)))
    monkeypatch.delenv("X_TEST_KEY", raising=False)
    assert vault.get("X_TEST_KEY") == ""
    vault.put("X_TEST_KEY", "  abc  ")
    assert vault.get("X_TEST_KEY") == "abc"
    monkeypatch.setenv("X_TEST_KEY", "env")
    assert vault.get("X_TEST_KEY") == "env"


def test_brain_preference_roundtrip(tmp_path, monkeypatch):
    from zyros import app, prefs
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    assert app.saved_brain() == app.settings.brain
    app.save_brain("gemini")
    assert app.saved_brain() == "gemini"
    (tmp_path / "prefs.json").write_text('{"brain": "kotu"}', encoding="utf-8")
    assert app.saved_brain() == app.settings.brain


def test_set_brain_switch_and_same_choice(tmp_path, monkeypatch):
    import threading
    from zyros import app, prefs, vault
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    saved = {}
    monkeypatch.setattr(vault, "put", lambda k, v: saved.__setitem__(k, v))

    class FakeBrain:
        def __init__(self, label):
            self.label, self.closed = label, False

        def close(self):
            self.closed = True

    built = []
    monkeypatch.setattr(app, "build_brain", lambda r, m, c, choice: built.append(choice) or FakeBrain(choice))
    z = object.__new__(app.Zyros)
    z.registry = z.memory = z.confirm = None
    z.busy, z.ui = threading.Lock(), lambda *a: None
    old = FakeBrain("local")
    z.brain, z.brain_choice = old, "local"

    assert "gemini" in z.set_brain("gemini", "k1")
    assert old.closed and z.brain_choice == "gemini" and saved["GEMINI_API_KEY"] == "k1"
    assert "Kaydedildi" in z.set_brain("gemini", "k2")  # aynı seçim: yeniden kurulmaz
    assert built == ["gemini"] and saved["GEMINI_API_KEY"] == "k2"
    assert app.saved_brain() == "gemini"
    z.busy.acquire()
    assert "Görev sürerken" in z.set_brain("local")
    assert "Bilinmeyen" in z.set_brain("xyz")


# --- Girdi kilidi ----------------------------------------------------------

def test_esc_counter_needs_three_quick_presses():
    from zyros.inputlock import EscCounter
    esc = EscCounter()
    assert not esc.press(0.0) and not esc.press(0.5)
    assert esc.press(1.0)
    slow = EscCounter()
    assert not slow.press(0.0) and not slow.press(2.0) and not slow.press(4.0)


def test_input_tools_trigger_lock_only_after_confirmation():
    calls = []
    reg = Registry()
    reg.on_input = lambda: calls.append(1)
    reg.add(Tool("tikla", "", schema({}), lambda: "ok", uses_input=True))
    reg.add(Tool("oku", "", schema({}), lambda: "ok"))
    reg.add(Tool("sil_tikla", "", schema({}), lambda: "ok", risks=frozenset({"delete"}), uses_input=True))
    reg.execute("oku", {}, safety.deny_all)
    assert calls == []
    reg.execute("sil_tikla", {}, safety.deny_all)  # onay yok: kilit de yok
    assert calls == []
    reg.execute("tikla", {}, safety.deny_all)
    assert calls == [1]


def test_skill_input_detection():
    from zyros.skills import uses_input_code
    assert uses_input_code("import pyautogui\ndef run(**k): return ''")
    assert not uses_input_code("import json\ndef run(**k): return 'keyboarding'")


def test_overridden_lock_does_not_relock():
    from zyros.inputlock import InputLock
    lock = InputLock()
    lock.overridden = True
    lock.acquire()
    assert not lock.active
    lock.reset()
    assert not lock.overridden


# --- Yerel model seçimi ------------------------------------------------------

def test_find_models_skips_projectors_and_small_files(tmp_path, monkeypatch):
    from zyros.brain import local
    (tmp_path / "sub").mkdir()
    for name, size in [("qwen3-8b.gguf", 200), ("sub/llama.gguf", 150), ("mmproj-x.gguf", 300), ("tiny.gguf", 1)]:
        with open(tmp_path / name, "wb") as f:
            f.truncate(size * 1024 ** 2)
    monkeypatch.setattr(local, "settings", type("S", (), {"model_dirs": (tmp_path, tmp_path / "yok")})())
    assert [m["name"] for m in local.find_models()] == ["llama", "qwen3-8b"]


def test_current_model_falls_back_when_file_missing(tmp_path, monkeypatch):
    from zyros import prefs
    from zyros.brain import local
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    assert local.current_model() == local.settings.llama_model
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    prefs.save(local_model=str(model))
    assert local.current_model() == model
    model.unlink()
    assert local.current_model() == local.settings.llama_model


def test_start_server_refuses_other_running_model(monkeypatch, tmp_path):
    from zyros.brain import local
    monkeypatch.setattr(local, "server_alive", lambda: True)
    monkeypatch.setattr(local, "served_model", lambda: str(tmp_path / "baska.gguf"))
    with pytest.raises(RuntimeError, match="başka bir model"):
        local.start_server(tmp_path / "istenen.gguf")
    monkeypatch.setattr(local, "served_model", lambda: str(tmp_path / "istenen.gguf"))
    assert local.start_server(tmp_path / "istenen.gguf") is None


def test_set_brain_local_model_change_restores_old_on_failure(tmp_path, monkeypatch):
    import threading
    from zyros import app, prefs
    from zyros.brain import local
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    old_m, new_m = tmp_path / "old.gguf", tmp_path / "new.gguf"
    old_m.write_bytes(b"x"); new_m.write_bytes(b"x")
    prefs.save(local_model=str(old_m))

    class FakeBrain:
        label = "x"
        def close(self):
            events.append("close")

    events = []

    def build(r, m, c, choice):
        model = local.current_model()
        events.append(("build", model.name))
        if model == new_m:
            raise RuntimeError("açılamadı")
        return FakeBrain()

    monkeypatch.setattr(app, "build_brain", build)
    z = object.__new__(app.Zyros)
    z.registry = z.memory = z.confirm = None
    z.busy, z.ui = threading.Lock(), lambda *a: None
    z.brain, z.brain_choice = FakeBrain(), "local"
    msg = z.set_brain("local", "", str(new_m))
    assert "açılamadı" in msg
    assert events == ["close", ("build", "new.gguf"), ("build", "old.gguf")]
    assert local.current_model() == old_m
    assert "bulunamadı" in z.set_brain("local", "", str(tmp_path / "yok.gguf"))


# --- Ekranı görme ----------------------------------------------------------

def test_parse_box_center():
    from zyros.vision import parse_box
    assert parse_box('[{"box_2d": [357, 411, 444, 583], "label": "Kaydet"}]') == (497, 400.5)
    assert parse_box('{"box_2d": null}') is None
    assert parse_box('{"box_2d": [500, 600, 400, 700]}') is None  # ters kutu


def test_parse_point_formats():
    from zyros.vision import parse_point
    assert parse_point('{"x": 512, "y": 88}') == (512, 88)
    assert parse_point("Düğme yaklaşık (250, 900) konumunda") == (250, 900)
    assert parse_point('{"x": null}') is None
    assert parse_point('{"x": 1500, "y": 20}') is None


def test_locate_maps_to_screen_pixels(monkeypatch):
    from zyros import vision
    shot = vision.Shot("b64", left=1000, top=200, width=2000, height=1000, title="Not Defteri")
    monkeypatch.setattr(vision, "capture", lambda area: shot)
    monkeypatch.setattr(vision, "locate_by_name", lambda target, area: None)
    out = vision.locate(lambda prompt, image: '```json\n{"box_2d": [200, 400, 300, 600]}\n```', "Kaydet düğmesi")
    assert "x=2000, y=450" in out
    assert "bulunamadı" in vision.locate(lambda p, i: '{"box_2d": null}', "yok")
    assert vision.describe(lambda p, i: "Boş bir belge.", "Ne var?").startswith("[Not Defteri] Boş")


def test_find_mmproj_matches_model_name(tmp_path):
    from zyros.brain.local import find_mmproj
    (tmp_path / "mmproj-gemma-4-E4B-it-Q8_0.gguf").write_bytes(b"x")
    assert find_mmproj(tmp_path / "gemma-4-E4B-it-Q4_K_M.gguf").name.startswith("mmproj-gemma")
    assert find_mmproj(tmp_path / "qwen2.5-7b-instruct.Q4_K_M.gguf") is None


def test_brain_without_vision_explains():
    from zyros.brain.base import Brain
    with pytest.raises(RuntimeError, match="göremiyor"):
        Brain(Registry(), lambda: "", safety.deny_all).see("?", "")


def test_best_match_prefers_exact_then_longest():
    from zyros.vision import best_match
    items = [("Kaydet", (0, 0, 10, 10)), ("Farklı Kaydet", (20, 0, 40, 10)), ("", (0, 0, 5, 5)),
             ("Sil", (50, 50, 50, 60))]  # sıfır genişlik atlanır
    assert best_match(items, "'Kaydet' düğmesi")[0] == "Kaydet"
    assert best_match(items, "farklı kaydet butonu")[0] == "Farklı Kaydet"
    assert best_match(items, "Sil") is None
    assert best_match(items, "düğmesi") is None


def test_locate_uses_ui_automation_first(monkeypatch):
    from zyros import vision
    monkeypatch.setattr(vision, "locate_by_name", lambda target, area: ("Kaydet", (100, 200, 140, 220)))
    out = vision.locate(lambda p, i: pytest.fail("görüntüye gerek yok"), "Kaydet")
    assert "x=120, y=210" in out and "kesin" in out


# --- ikinci denetim regresyon testleri ----------------------------------------

def test_clamp_box_multimonitor_and_offscreen():
    from zyros.vision import clamp_box
    bounds = (-1920, 0, 3840, 1080)  # sol monitör + ana monitör
    assert clamp_box((-1500, 50, 800, 600), bounds) == (-1500, 50, 800, 600)
    assert clamp_box((-2100, -100, 500, 400), bounds) == (-1920, 0, 320, 300)
    assert clamp_box((5000, 5000, 400, 300), bounds) is None


def test_uia_items_per_call_and_uninitializes(monkeypatch):
    import sys
    import types
    from zyros import vision

    events = []

    class FakeRect:
        left, top, right, bottom = 10, 20, 30, 40

    class FakeEl:
        CurrentName = "Kaydet"
        CurrentBoundingRectangle = FakeRect()

    class FakeFound:
        Length = 1
        def GetElement(self, i):
            return FakeEl()

    class FakeRoot:
        def FindAll(self, scope, cond):
            if events.count("init") == 2:
                raise RuntimeError("boom")
            return FakeFound()

    class FakeUia:
        def CreatePropertyCondition(self, prop, val):
            return None
        def ElementFromHandle(self, hwnd):
            return FakeRoot()

    def fake_create():
        events.append("create")
        return FakeUia()

    fake_comtypes = types.SimpleNamespace(
        CoInitialize=lambda: events.append("init"),
        CoUninitialize=lambda: events.append("uninit"),
    )
    monkeypatch.setitem(sys.modules, "comtypes", fake_comtypes)
    monkeypatch.setattr(vision, "_uia_create", fake_create)

    items = vision.uia_items(123)
    assert items == [("Kaydet", (10, 20, 30, 40))]
    with pytest.raises(RuntimeError, match="boom"):
        vision.uia_items(123)
    assert events == ["init", "create", "uninit", "init", "create", "uninit"]


def test_claude_brain_see_sends_image_block(monkeypatch):
    from zyros.brain import claude

    captured = {}

    class FakeMessages:
        def create(self, **kwargs):
            captured.update(kwargs)
            return type("Resp", (), {"content": [type("B", (), {"type": "text", "text": "Not defteri açık."})()]})()

    fake_client = type("Client", (), {"beta": type("Beta", (), {"messages": FakeMessages()})()})()
    monkeypatch.setattr(claude.anthropic, "Anthropic", lambda: fake_client)
    brain = claude.ClaudeBrain(Registry(), lambda: "", safety.deny_all)
    assert brain.see("Ne var?", "QUJD") == "Not defteri açık."
    content = captured["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["data"] == "QUJD"
    assert content[1] == {"type": "text", "text": "Ne var?"}


def test_set_brain_gemini_to_local_failure_restores_old_model(tmp_path, monkeypatch):
    import threading
    from zyros import app, prefs
    from zyros.brain import local

    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    old_m, new_m = tmp_path / "old.gguf", tmp_path / "new.gguf"
    old_m.write_bytes(b"x")
    new_m.write_bytes(b"x")
    prefs.save(brain="gemini", local_model=str(old_m))

    def fail_build(r, m, c, choice):
        raise RuntimeError("açılamadı")

    monkeypatch.setattr(app, "build_brain", fail_build)
    z = object.__new__(app.Zyros)
    z.registry = z.memory = z.confirm = None
    z.busy, z.ui = threading.Lock(), lambda *a: None
    z.brain, z.brain_choice = type("G", (), {"label": "Gemini"})(), "gemini"

    msg = z.set_brain("local", "", str(new_m))
    assert "açılamadı" in msg
    assert local.current_model() == old_m
    assert app.saved_brain() == "gemini"


def test_gemini_vision_and_http_error_messages(monkeypatch):
    import httpx
    from zyros.brain import gemini

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    brain = gemini.GeminiBrain(Registry(), lambda: "", safety.deny_all)

    def fail_status(code):
        def _post(url, json, headers, timeout):
            return httpx.Response(code, request=httpx.Request("POST", url), text="err")
        return _post

    monkeypatch.setattr(httpx, "post", fail_status(429))
    with pytest.raises(RuntimeError, match="sınır"):
        brain.see("?", "QUJD")

    monkeypatch.setattr(httpx, "post", fail_status(400))
    with pytest.raises(RuntimeError) as exc_info:
        brain.see("?", "QUJD")
    assert "gemma-4" not in str(exc_info.value) and "görüntüyü işleyemedi" in str(exc_info.value)


def test_show_skill_rejects_path_traversal_and_list_skips_corrupt(tmp_path):
    mgr = SkillManager(tmp_path, Registry(), confirm=safety.deny_all)
    mgr.create_skill("merhaba", "selam", "def run():\n    return 'ok'\n")
    bad = tmp_path / "bozuk"
    bad.mkdir()
    (bad / "meta.json").write_text("{not-json", encoding="utf-8")

    assert mgr.show_skill("../secret") == "Böyle bir yetenek yok."
    assert mgr.show_skill("skill_../secret") == "Böyle bir yetenek yok."
    skills = mgr.list_skills()
    assert [s["tool"] for s in skills] == ["skill_merhaba"]


def test_app_shutdown_is_idempotent_and_closes_memory(tmp_path, monkeypatch):
    from dataclasses import replace
    import threading
    from zyros import app

    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path))
    z = app.Zyros(lambda *a: None, voice=False)
    z.memory.remember("test bilgisi")
    closed = []
    z.brain = type("B", (), {"close": lambda self: closed.append("brain")})()

    done = threading.Event()
    z._confirm_pending = True
    def waiter():
        z._confirm_event.wait(2)
        done.set()
    t = threading.Thread(target=waiter, daemon=True)
    t.start()

    z.shutdown()
    z.shutdown()  # ikinci çağrı güvenle atlanır
    t.join(timeout=1)
    assert done.is_set()
    assert closed == ["brain"]
    with pytest.raises(Exception):
        z.memory.facts()  # SQLite bağlantısı kapatıldı


def test_web_search_handles_ddgs_exception(monkeypatch):
    import sys
    import types
    from zyros.tools import system

    class FakeDDGSException(Exception):
        pass

    monkeypatch.setattr(system.web, "rss_search", lambda *a: [])

    class FakeDDGS:
        def __init__(self, **kw):
            pass

        def text(self, *args, **kwargs):
            raise FakeDDGSException("No results found.")

    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=FakeDDGS))
    monkeypatch.setitem(sys.modules, "ddgs.exceptions", types.SimpleNamespace(DDGSException=FakeDDGSException))
    monkeypatch.setattr(system, "_wiki_tr_search", lambda *a: [])
    out = system.web_search("olmayan sorgu")
    assert isinstance(out, str) and "bulunamadı" in out


# --- Faz 1: görsel okuma & SoM testleri ------------------------------------

def test_image_media_type_detects_jpeg_and_png(monkeypatch):
    import httpx
    from zyros.brain import claude, local
    from zyros.brain.base import image_media_type

    assert image_media_type("/9j/abc") == "image/jpeg"
    assert image_media_type("iVBORabc") == "image/png"
    assert image_media_type("QUJD") == "image/png"

    posted = {}
    def fake_post(url, json, headers, timeout):
        posted["url"] = json["messages"][0]["content"][1]["image_url"]["url"]
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(local, "start_server", lambda *a, **kw: None)
    lb = local.LocalBrain(Registry(), lambda: "", safety.deny_all)
    assert lb.see("?", "/9j/xyz") == "ok"
    assert posted["url"].startswith("data:image/jpeg;base64,")

    captured = {}
    class FakeMessages:
        def create(self, **kwargs):
            captured["media"] = kwargs["messages"][0]["content"][0]["source"]["media_type"]
            return type("Resp", (), {"content": [type("B", (), {"type": "text", "text": "ok"})()]})()

    fake_client = type("Client", (), {"beta": type("Beta", (), {"messages": FakeMessages()})()})()
    monkeypatch.setattr(claude.anthropic, "Anthropic", lambda: fake_client)
    cb = claude.ClaudeBrain(Registry(), lambda: "", safety.deny_all)
    assert cb.see("?", "/9j/xyz") == "ok"
    assert captured["media"] == "image/jpeg"


def test_best_element_prefers_interactive_over_static_text():
    from zyros.vision import UiElement, best_element

    static_el = UiElement("Kaydet", (10, 10, 80, 30), control_type=50020, interactive=False)
    button_el = UiElement("Kaydet", (100, 100, 180, 130), control_type=50000, interactive=True)
    picked = best_element([static_el, button_el], "Kaydet")
    assert picked == button_el


def test_parse_mark_formats():
    from zyros.vision import parse_mark

    assert parse_mark('{"mark": 7}') == 7
    assert parse_mark("mark: 12") == 12
    assert parse_mark('{"box_2d": null}') is None
    assert parse_mark('{"mark": 0}') is None


def test_annotate_som_and_locate_uses_mark_exact_center(monkeypatch):
    from PIL import Image
    from zyros import vision

    img = Image.new("RGB", (200, 100), color="white")
    b64 = vision._encode_jpeg(img)
    shot = vision.Shot(b64, left=100, top=50, width=400, height=200, title="TestPencere", hwnd=999)
    el1 = vision.UiElement("İptal", (120, 70, 180, 110), control_type=50000, interactive=True)
    el2 = vision.UiElement("", (300, 130, 380, 170), control_type=50000, interactive=True)

    monkeypatch.setattr(vision, "capture", lambda area: shot)
    monkeypatch.setattr(vision, "locate_by_name", lambda target, area: None)
    monkeypatch.setattr(vision, "_som_elements_for_shot", lambda s: [el1, el2])

    seen_b64 = []
    def fake_see(prompt, image_b64):
        seen_b64.append(image_b64)
        assert "[1]..[2]" in prompt
        return '{"mark": 2}'

    out = vision.locate(fake_see, "mavi simge")
    assert seen_b64 and seen_b64[0].startswith("/9j/")
    assert "x=340, y=150" in out and "kesin" in out and "#2" in out


def test_locate_som_falls_back_to_box_2d(monkeypatch):
    from PIL import Image
    from zyros import vision

    img = Image.new("RGB", (200, 100), color="white")
    shot = vision.Shot(vision._encode_jpeg(img), left=1000, top=200, width=2000, height=1000, title="Tuval", hwnd=999)
    el1 = vision.UiElement("Aç", (1020, 220, 1080, 260), control_type=50000, interactive=True)

    monkeypatch.setattr(vision, "capture", lambda area: shot)
    monkeypatch.setattr(vision, "locate_by_name", lambda target, area: None)
    monkeypatch.setattr(vision, "_som_elements_for_shot", lambda s: [el1])

    out = vision.locate(lambda p, i: '[{"box_2d": [200, 400, 300, 600], "label": "çizim"}]', "çizim")
    assert "x=2000, y=450" in out and "yaklaşık" in out


def test_list_elements_formats_and_filters(monkeypatch):
    from zyros import vision

    fake_win = type("Win", (), {"_hWnd": 555, "title": "Not Defteri"})()
    elements = [
        vision.UiElement("Dosya", (10, 10, 50, 30), control_type=50011, interactive=True),
        vision.UiElement("Kaydet", (60, 10, 120, 30), control_type=50000, interactive=True),
        vision.UiElement("Kaydet etiketi", (60, 50, 160, 70), control_type=50020, interactive=False),
    ]
    monkeypatch.setattr(vision, "target_window", lambda: fake_win)
    monkeypatch.setattr(vision, "uia_elements", lambda hwnd, include_unnamed=False: elements)

    out = vision.list_elements("window", "kaydet")
    assert "[Not Defteri] 1 etkileşimli öğe:" in out
    assert '[1] düğme "Kaydet" -> (90, 20)' in out
    assert "Kaydet etiketi" not in out


# --- Faz 2: Windows OCR ve 2 aşamalı Crop & Zoom testleri -------------------

def test_ocr_parse_payload_scales_and_handles_single_dict():
    from zyros.ocr import parse_ocr_payload

    payload = '{"lines": {"t": "Kaydet", "w": {"t": "Kaydet", "x": 10, "y": 20, "w": 50, "h": 20}}}'
    lines = parse_ocr_payload(payload, origin=(100, 200), scale=(2.0, 1.5))
    assert len(lines) == 1
    assert lines[0].text == "Kaydet"
    assert lines[0].rect == (120, 230, 220, 260)
    assert lines[0].center == (170, 245)


def test_ocr_find_text_matches_exact_word_span():
    from zyros.ocr import OcrLine, OcrWord, find_text

    line = OcrLine(
        "Dosya Kaydet Çıkış",
        (10, 10, 200, 30),
        words=(
            OcrWord("Dosya", (10, 10, 60, 30)),
            OcrWord("Kaydet", (70, 10, 130, 30)),
            OcrWord("Çıkış", (140, 10, 200, 30)),
        ),
    )
    hit = find_text([line], "'Kaydet' düğmesi")
    assert hit == ("Kaydet", (70, 10, 130, 30))


def test_ocr_real_image_smoke():
    from PIL import Image, ImageDraw, ImageFont
    from zyros import ocr

    img = Image.new("RGB", (400, 120), color="white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=36)
    draw.text((30, 35), "KAYDET 2026", fill="black", font=font)
    lines = ocr.recognize_image(img, timeout=15)
    assert lines, "Windows OCR boş döndü"
    joined = " ".join(l.text.lower() for l in lines)
    assert "kaydet" in joined or "2026" in joined


def test_locate_uses_ocr_before_vision_model(monkeypatch):
    from zyros import vision

    shot = vision.Shot("b64", left=100, top=50, width=800, height=600, title="Ayarlar", hwnd=0)
    monkeypatch.setattr(vision, "locate_by_name", lambda target, area: None)
    monkeypatch.setattr(vision, "capture", lambda area: shot)
    monkeypatch.setattr(vision, "locate_by_ocr", lambda s, target: ("Uygula", (300, 400, 360, 430)))

    out = vision.locate(lambda p, i: pytest.fail("OCR bulduğunda görüntü modeline gidilmemeli"), "Uygula düğmesi")
    assert "x=330, y=415" in out and "kesin" in out and "OCR" in out


def test_zoom_crop_box_clamps_and_centers():
    from zyros import vision

    shot = vision.Shot("b64", left=100, top=50, width=1000, height=800, title="W")
    cl, ct, cw, ch = vision.zoom_crop_box(shot, 10, 10)  # sol üst köşeye yakın
    assert cl == 100 and ct == 50
    assert cw == 350 and ch == 320
    cl2, ct2, cw2, ch2 = vision.zoom_crop_box(shot, 500, 500, (450, 450, 550, 550))
    assert cl2 + cw2 // 2 in range(595, 606)
    assert ct2 + ch2 // 2 in range(445, 456)


def test_locate_two_stage_crop_zoom_refines_coordinates(monkeypatch):
    from PIL import Image
    from zyros import vision

    raw = Image.new("RGB", (1000, 800), color="white")
    shot = vision.Shot(vision._encode_jpeg(raw), left=100, top=50, width=1000, height=800, title="Harita", hwnd=0, raw_image=raw)
    monkeypatch.setattr(vision, "locate_by_name", lambda target, area: None)
    monkeypatch.setattr(vision, "capture", lambda area: shot)
    monkeypatch.setattr(vision, "locate_by_ocr", lambda s, target: None)

    prompts = []
    def fake_see(prompt, image_b64):
        prompts.append(prompt)
        if len(prompts) == 1:
            return '[{"box_2d": [480, 480, 520, 520], "label": "hedef"}]'  # merkez (500, 500) -> ekran (600, 450)
        assert "Zoomed high-resolution crop" in prompt
        return '[{"box_2d": [0, 0, 200, 200], "label": "hedef"}]'  # crop içinde (100, 100) -> %10 sol üst

    out = vision.locate(fake_see, "hedef")
    assert len(prompts) == 2
    # crop: cl=600-175=425, cw=350 -> 425 + 0.1*350 = 460; ct=450-160=290, ch=320 -> 290 + 0.1*320 = 322
    assert "x=460, y=322" in out and "yakınlaştırılmış" in out


def test_read_text_formats_and_filters(monkeypatch):
    from PIL import Image
    from zyros import ocr, vision

    fake_img = Image.new("RGB", (200, 100), color="white")
    monkeypatch.setattr(vision, "_grab", lambda area="window": (fake_img, 0, 0, 200, 100, "Tarayıcı", 123))
    monkeypatch.setattr(
        ocr, "recognize_image",
        lambda img, origin, screen_size: [
            ocr.OcrLine("Dosya Menüsü", (10, 10, 110, 30)),
            ocr.OcrLine("Giriş Yap", (120, 10, 190, 30)),
        ],
    )
    out = vision.read_text("window", "giriş")
    assert "[Tarayıcı] OCR metni (1 satır):" in out
    assert '- "Giriş Yap" @(155, 20)' in out
    assert "Dosya Menüsü" not in out


def test_time_greeting_and_stamp():
    from zyros.brain.prompt import stamp, time_greeting

    assert time_greeting(6) == "Günaydın"
    assert time_greeting(13) == "Tünaydın"
    assert time_greeting(19) == "İyi akşamlar"
    assert time_greeting(23) == "İyi geceler"
    assert time_greeting(2) == "İyi geceler"

    stamped = stamp("merhaba")
    assert "merhaba" in stamped
    assert any(g in stamped for g in ("Günaydın", "Tünaydın", "İyi akşamlar", "İyi geceler"))

    plain = stamp("Sistem durumunu özetle")
    assert "Sistem durumunu özetle" in plain
    assert not any(g in plain for g in ("Günaydın", "Tünaydın", "İyi akşamlar", "İyi geceler"))


def test_clean_for_speech_strips_emojis_code_and_keeps_turkish():
    from zyros.voice.speech import clean_for_speech

    sample = (
        "<think>gizli akıl yürütme</think>"
        "🚀 **Merhaba** 😊 ⚠️ 1️⃣ 🇹🇷! Sıcaklık 24°C, %85 ve 150₺.\n"
        "Ayrıntı için [Google](https://google.com) ve `list_screen_elements` aracına bak.\n"
        "```python\ndef run():\n    return 42\n```\n"
        "~~~\necho test\n~~~\n"
        '{"tool": "click", "x": 10}\n'
        "def helper(x):\n"
        "<b>Tamamlandı</b> ✅"
    )
    cleaned = clean_for_speech(sample)
    for bad in ("🚀", "😊", "⚠️", "1️⃣", "🇹🇷", "✅", "gizli akıl yürütme", "def run", "list_screen_elements", "echo test", '"tool"', "def helper", "<b>"):
        assert bad not in cleaned
    assert "Merhaba!" in cleaned
    assert "24°C, %85 ve 150₺." in cleaned
    assert "Google" in cleaned
    assert "Tamamlandı" in cleaned

    assert clean_for_speech("🚀 ✅ ```python\nprint(1)\n```") == ""


# --- Uygulama kullanma becerileri testleri ----------------------------------

def test_open_url_supports_app_uri_schemes_and_encodes_spaces(monkeypatch):
    import os
    import webbrowser
    from zyros.tools import system

    started, browsed = [], []
    monkeypatch.setattr(os, "startfile", lambda target: started.append(target), raising=False)
    monkeypatch.setattr(webbrowser, "open", lambda target: browsed.append(target))

    out1 = system.open_url("spotify:search:Linkin Park In the End")
    assert started == ["spotify:search:Linkin%20Park%20In%20the%20End"]
    assert browsed == [] and "Uygulama bağlantısı" in out1

    out2 = system.open_url("example.com")
    assert browsed == ["https://example.com"] and "Tarayıcıda" in out2


def test_open_app_focuses_existing_window_or_waits_for_new(monkeypatch, tmp_path):
    import os
    from zyros.tools import system

    events = []

    class FakeWin:
        def __init__(self, hwnd, title, minimized=False):
            self._hWnd = hwnd
            self.title = title
            self.isMinimized = minimized
            self.visible = True
            self.width, self.height = 800, 600
        def restore(self):
            self.isMinimized = False
            events.append(("restore", self.title))
        def activate(self):
            events.append(("activate", self.title))

    win_existing = FakeWin(11, "Spotify Premium", minimized=True)
    monkeypatch.setattr(system, "_other_windows", lambda: [win_existing])
    monkeypatch.setattr(system.time, "sleep", lambda s: None)
    out = system.open_app("spotify")
    assert "Zaten açıktı" in out and events == [("restore", "Spotify Premium"), ("activate", "Spotify Premium")]

    # Yeni açılan pencereyi bekleme durumu
    events.clear()
    lnk = tmp_path / "Spotify.lnk"
    lnk.write_text("", encoding="utf-8")
    monkeypatch.setattr(system, "_start_menu_shortcuts", lambda: [lnk])
    monkeypatch.setattr(os, "startfile", lambda p: events.append(("startfile", p)), raising=False)

    win_new = FakeWin(22, "Spotify Free")
    polls = {"n": 0}
    def fake_other():
        polls["n"] += 1
        return [] if polls["n"] < 3 else [win_new]

    monkeypatch.setattr(system, "_other_windows", fake_other)
    out2 = system.open_app("spotify")
    assert "Açıldı ve hazır: Spotify Free" == out2
    assert ("activate", "Spotify Free") in events


def test_best_element_prefer_input_finds_edit_box_for_generic_search():
    from zyros.vision import UiElement, best_element

    btn = UiElement("Ara", (10, 10, 80, 35), control_type=50000, interactive=True)
    edit_same = UiElement("Ara", (100, 10, 300, 40), control_type=50004, interactive=True)
    assert best_element([btn, edit_same], "Ara", prefer_input=True) == edit_same

    spotify_search = UiElement("Ne çalmak istiyorsun?", (120, 12, 420, 44), control_type=50004, interactive=True)
    home_btn = UiElement("Ana Sayfa", (20, 12, 90, 44), control_type=50000, interactive=True)
    assert best_element([home_btn, spotify_search], "Arama kutusu", prefer_input=True) == spotify_search


def test_click_element_and_type_into_actions_and_safety(monkeypatch):
    import sys
    import types
    from zyros import app, vision

    actions = []
    monkeypatch.setattr(vision, "_foreground", lambda: 1)
    monkeypatch.setattr(vision, "_window_at", lambda x, y: 1)
    fake_pyautogui = types.SimpleNamespace(
        click=lambda x, y, clicks=1, button="left": actions.append(("click", x, y, clicks, button)),
        hotkey=lambda *keys: actions.append(("hotkey", keys)),
        press=lambda key: actions.append(("press", key)),
    )
    clip = {"val": "eski pano"}
    fake_pyperclip = types.SimpleNamespace(
        paste=lambda: clip["val"],
        copy=lambda v: clip.__setitem__("val", v),
    )
    monkeypatch.setitem(sys.modules, "pyautogui", fake_pyautogui)
    monkeypatch.setitem(sys.modules, "pyperclip", fake_pyperclip)
    monkeypatch.setattr(vision.time, "sleep", lambda s: None)
    monkeypatch.setattr(
        vision, "resolve_target",
        lambda see, target, area="window", prefer_input=False: (250, 350, "kesin; test"),
    )

    out_click = vision.click_element(lambda *a: "", "In the End", clicks=2)
    assert "tıklandı: (250, 350)" in out_click
    assert ("click", 250, 350, 2, "left") in actions

    actions.clear()
    out_type = vision.type_into(lambda *a: "", "Ara", "Linkin Park", submit=True)
    assert "yazıldı" in out_type and "Enter" in out_type
    assert ("click", 250, 350, 1, "left") in actions
    assert ("hotkey", ("ctrl", "a")) in actions
    assert ("hotkey", ("ctrl", "v")) in actions
    assert ("press", "enter") in actions
    assert clip["val"] == "eski pano"

    # Registry üzerinde scan_args + on_input doğrulaması
    z = app.Zyros(lambda *a: None, voice=False)
    try:
        z.brain = type("B", (), {"see": lambda self, p, i: ""})()
        z._register_vision()
        input_calls = []
        z.registry.on_input = lambda: input_calls.append(1)
        blocked = z.registry.execute("type_into", {"target": "Kart", "text": "card_number = 1234"}, safety.deny_all)
        assert "ONAYLAMADI" in blocked and input_calls == []
    finally:
        z.shutdown()


def test_wait_and_scroll_tools(monkeypatch):
    import sys
    import types
    from zyros.tools import system

    scrolled = []
    slept = []
    monkeypatch.setitem(sys.modules, "pyautogui", types.SimpleNamespace(
        scroll=lambda delta, **kw: scrolled.append((delta, kw)),
    ))
    monkeypatch.setattr(system.time, "sleep", lambda s: slept.append(s))

    assert system.wait(25) == "15.0 saniye beklendi."
    assert slept == [15.0]
    assert system.scroll("up", 3, x=50, y=60) == "Yukarı kaydırıldı (3)."
    assert scrolled == [(360, {"x": 50, "y": 60})]


# --- HUD arka uç & DOM bütünlük testleri ------------------------------------

def test_hud_backend_helpers_tts_memory_skills_and_history(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import app
    from zyros.skills import SkillManager

    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    events = []
    z = app.Zyros(lambda ev, data: events.append((ev, data)), voice=False)
    try:
        z.skills = SkillManager(tmp_path / "skills", z.registry, safety.deny_all)
        z.skills.root.mkdir(parents=True, exist_ok=True)
        z.skills.create_skill("selam_test", "test", "def run():\n    return 'ok'\n")

        # TTS sessize alma
        spoke = []
        z.speaker = type("Spk", (), {
            "say": lambda self, t, on_level=None: spoke.append(t),
            "stop": lambda self: spoke.append("STOP"),
            "speaking": type("Ev", (), {"is_set": lambda self: False})(),
        })()
        z.set_tts_muted(True)
        assert ("tts_state", {"muted": True}) in events
        z.say("sessiz yanıt")
        assert spoke == ["STOP"]

        # Hafıza CRUD
        items = z.memory_add("Favori editör VS Code")
        assert len(items) == 1 and "VS Code" in items[0]["text"]
        assert z.memory_delete(items[0]["id"]) == []

        # Yetenek listeleme / kod / silme
        skills = z.skills_list()
        assert [s["tool"] for s in skills] == ["skill_selam_test"]
        assert "def run():" in z.skill_code("skill_selam_test")
        assert z.skill_delete("skill_selam_test") == []

        # Konuşma geçmişi
        hist = z.recent_messages(10)
        assert any(m["text"] == "sessiz yanıt" for m in hist)
    finally:
        z.shutdown()


def test_hud_html_ids_match_js_references():
    import re
    from pathlib import Path

    hud_dir = Path(__file__).resolve().parent.parent / "zyros" / "hud"
    html = (hud_dir / "index.html").read_text(encoding="utf-8")
    js = (hud_dir / "hud.js").read_text(encoding="utf-8")

    html_ids = set(re.findall(r'\bid="([^"]+)"', html))
    js_ids = set(re.findall(r'\$\("([^"]+)"\)', js))
    missing = sorted(js_ids - html_ids)
    assert missing == [], f"index.html içinde eksik ID'ler: {missing}"


def test_local_api_key_persistent_and_unauthorized_server_recovery(tmp_path, monkeypatch):
    from dataclasses import replace
    import httpx
    from zyros.brain import local

    monkeypatch.setattr(local, "settings", replace(local.settings, data_dir=tmp_path))
    k1 = local.local_api_key()
    k2 = local.local_api_key()
    assert k1 and k1 == k2

    # start_server None döndürse bile (mevcut Zyros sunucusuna bağlanınca) token gönderilmeli
    monkeypatch.setattr(local, "start_server", lambda *a, **kw: None)
    brain = local.LocalBrain(Registry(), lambda: "", safety.deny_all)
    assert brain.headers()["Authorization"] == f"Bearer {k1}"

    # 401 durumu için anlaşılır hata mesajı
    err401 = httpx.HTTPStatusError(
        "401",
        request=httpx.Request("POST", "http://127.0.0.1:8090/v1/chat/completions"),
        response=httpx.Response(401),
    )
    assert "401" in brain.error_message(err401)

    # Yetkisiz (401 -> served_model() is None) sunucu temizlenemezse açık hata fırlatmalı
    monkeypatch.undo()
    monkeypatch.setattr(local, "settings", replace(local.settings, data_dir=tmp_path))
    monkeypatch.setattr(local, "server_alive", lambda: True)
    monkeypatch.setattr(local, "served_model", lambda: None)
    monkeypatch.setattr(local, "_stop_zyros_server", lambda port: False)
    with pytest.raises(RuntimeError, match="erişim reddedildi"):
        local.start_server(tmp_path / "istenen.gguf")


def test_execution_mode_roundtrip_and_prompt_prefix(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import app, prefs

    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path))
    events = []
    z = app.Zyros(lambda ev, data: events.append((ev, data)), voice=False)
    try:
        assert z.mode == "approval"
        assert z.set_mode("plan") == "plan"
        assert app.saved_mode() == "plan"
        assert "ÖNCE PLANLA" in z._apply_mode("dosya yaz")

        assert z.set_mode("live") == "live"
        assert "CANLI UYGULA" in z._apply_mode("dosya yaz")

        assert z.set_mode("invalid") == "live"  # geçersiz mod yoksayılır
        assert z.set_mode("approval") == "approval"
        assert z._apply_mode("dosya yaz") == "dosya yaz"
        assert ("mode", {"mode": "plan"}) in events
    finally:
        z.shutdown()


def test_focus_window_ignores_windows_error_code_zero(monkeypatch):
    import sys
    import types
    from zyros.tools import system

    class FakeWin:
        title = "Spotify Free"
        isMinimized = False
        _hWnd = 0

        def activate(self):
            raise RuntimeError("Error code from Windows: 0 - İşlem başarıyla tamamlandı")

    fake_pgw = types.SimpleNamespace(getAllWindows=lambda: [FakeWin()])
    monkeypatch.setitem(sys.modules, "pygetwindow", fake_pgw)
    assert system.focus_window("spotify") == "Öne getirildi: Spotify Free"


def test_local_brain_loop_guard_blocks_and_aborts_repeated_calls(monkeypatch):
    from zyros.brain import local
    from zyros.brain.base import LOOP_ABORT_REPLY

    executions = []
    reg = _registry_with(Tool(
        "echo",
        "tekrar",
        schema({"x": {"type": "integer"}}),
        lambda x: executions.append(x) or "ok",
    ))
    brain = object.__new__(local.LocalBrain)
    brain.registry = reg
    brain.facts = lambda: ""
    brain.confirm = safety.deny_all
    brain.messages = []
    brain.model = "test"
    brain.process = None

    def always_repeat():
        return {
            "content": "",
            "tool_calls": [{"id": "c1", "function": {"name": "echo", "arguments": '{"x": 1}'}}],
        }

    monkeypatch.setattr(brain, "_call", always_repeat)
    reply = brain.respond("dene", lambda e, d: None)
    assert len(executions) == 3
    assert reply == LOOP_ABORT_REPLY
    assert brain.messages[-1] == {"role": "assistant", "content": LOOP_ABORT_REPLY}


def test_local_brain_loop_guard_blocks_repeated_tool_errors(monkeypatch):
    from zyros.brain import local

    attempts = []

    def fail_vision(question: str) -> str:
        attempts.append(question)
        raise RuntimeError("görsel yok")

    reg = _registry_with(Tool(
        "look_at_screen",
        "ekrana bak",
        schema({"question": {"type": "string"}}),
        fail_vision,
    ))
    brain = object.__new__(local.LocalBrain)
    brain.registry = reg
    brain.facts = lambda: ""
    brain.confirm = safety.deny_all
    brain.messages = []
    brain.model = "test"
    brain.process = None

    step = 0

    def varied_vision_calls():
        nonlocal step
        step += 1
        last = brain.messages[-1]
        if last.get("role") == "tool" and "tekrar çağırma" in last.get("content", ""):
            return {"content": "OCR ile kontrol edeyim.", "tool_calls": []}
        return {
            "content": "",
            "tool_calls": [{"id": f"v{step}", "function": {"name": "look_at_screen", "arguments": f'{{"question": "q{step}"}}'}}],
        }

    monkeypatch.setattr(brain, "_call", varied_vision_calls)
    reply = brain.respond("ekranda ne var", lambda e, d: None)
    assert attempts == ["q1", "q2", "q3"]
    assert reply == "OCR ile kontrol edeyim."


def test_choose_kv_and_ctx_adapts_for_tight_vram(monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    from zyros.brain import local

    monkeypatch.setattr(local, "settings", replace(local.settings, llama_kv_type="auto", llama_ctx=16384))
    small = SimpleNamespace(stat=lambda: SimpleNamespace(st_size=int(3.0 * 1024 ** 3)))
    tight = SimpleNamespace(stat=lambda: SimpleNamespace(st_size=int(6.5 * 1024 ** 3)))

    assert local.choose_kv_and_ctx(small, 8.0) == ("q8_0", 16384)
    assert local.choose_kv_and_ctx(tight, 8.0) == ("q4_0", 12288)
    assert local.choose_kv_and_ctx(tight, None) == ("q8_0", 16384)

    monkeypatch.setattr(local, "settings", replace(local.settings, llama_kv_type="f16", llama_ctx=8192))
    assert local.choose_kv_and_ctx(tight, 8.0) == ("f16", 8192)


def test_sentence_buffer_streams_sentences_and_skips_think_and_code():
    from zyros.voice.speech import SentenceBuffer

    sb = SentenceBuffer()
    assert sb.feed("<think>iç düşünce. ") == []
    assert sb.feed("hala düşünüyor.</think>Merhaba ") == []
    assert sb.feed("efendim! Bugün ") == ["Merhaba efendim!"]
    out = sb.feed("hava harika. ```python\nprint('x')\n``` Sonuç ")
    assert out == ["Bugün hava harika."]
    assert sb.feed("tamamlandı.") == []
    assert sb.flush() == ["Sonuç tamamlandı."]


def test_local_brain_stream_call_emits_deltas_and_assembles_tool_calls(monkeypatch):
    import json
    from zyros.brain import local

    class FakeStreamResp:
        def __init__(self, lines):
            self._lines = lines
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def raise_for_status(self):
            return None
        def iter_lines(self):
            return iter(self._lines)

    batches = [
        [
            'data: {"choices":[{"delta":{"content":"Selam "}}]}',
            'data: {"choices":[{"delta":{"content":"efendim."}}]}',
            "data: [DONE]",
        ],
        [
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"t1","type":"function","function":{"name":"hava","arguments":"{\\"city\\": "}}]}}]}',
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"Ankara\\"}"}}]}}]}',
            "data: [DONE]",
        ],
        [
            'data: {"choices":[{"delta":{"reasoning_content":"Planlıyorum. "}}]}',
            'data: {"choices":[{"delta":{"content":"<thi"}}]}',
            'data: {"choices":[{"delta":{"content":"nk>Detay.</think>Hazır."}}]}',
            "data: [DONE]",
        ],
    ]
    call_idx = 0

    def fake_stream(method, url, json, headers, timeout):
        nonlocal call_idx
        assert json["stream"] is True
        resp = FakeStreamResp(batches[call_idx])
        call_idx += 1
        return resp

    monkeypatch.setattr(local.httpx, "stream", fake_stream)
    brain = object.__new__(local.LocalBrain)
    brain.registry = Registry()
    brain.facts = lambda: ""
    brain.confirm = safety.deny_all
    brain.messages = []
    brain.model = "test"
    brain.process = None

    deltas = []
    msg1 = brain._stream_call(lambda c: deltas.append(c))
    assert deltas == ["Selam ", "efendim."]
    assert msg1["content"] == "Selam efendim."

    msg2 = brain._stream_call(lambda c: None)
    assert json.loads(msg2["tool_calls"][0]["function"]["arguments"]) == {"city": "Ankara"}

    vis = []
    thk = []
    msg3 = brain._stream_call(lambda c: vis.append(c), on_thinking=lambda c: thk.append(c))
    assert "".join(thk) == "Planlıyorum. Detay."
    assert "".join(vis) == "Hazır."
    assert msg3["content"] == "Hazır."


def test_find_piper_voices_discovers_onnx_files(tmp_path):
    from zyros.voice import speech

    (tmp_path / "fahrettin").mkdir()
    (tmp_path / "fahrettin" / "tr_TR-fahrettin-medium.onnx").write_bytes(b"x")
    (tmp_path / "tr_TR-dfki-medium.onnx").write_bytes(b"y")
    (tmp_path / "ignore.json").write_text("{}", encoding="utf-8")

    found = speech.find_piper_voices(tmp_path)
    names = [v["name"] for v in found]
    assert names == ["Dfki (medium)", "Fahrettin (medium)"]


def test_speaker_zonos_http_and_fallback_to_piper(tmp_path, monkeypatch):
    from dataclasses import replace
    import io
    import wave
    import httpx
    from zyros.voice import speech

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(22050)
        wav.writeframes((np.array([100, -100, 200], dtype="<i2")).tobytes())
    wav_bytes = buf.getvalue()

    spk = object.__new__(speech.Speaker)
    spk.engine = "zonos3"
    spk._zonos_warned = False
    spk._synthesize_piper = lambda text: (np.array([42], dtype="<i2"), 16000)

    monkeypatch.setattr(
        speech.httpx,
        "post",
        lambda url, json, timeout: httpx.Response(200, request=httpx.Request("POST", url), content=wav_bytes),
    )
    pcm, rate = spk.synthesize("Merhaba")
    assert rate == 22050 and list(pcm) == [100, -100, 200]

    post_calls = 0

    def fail_post(url, json, timeout):
        nonlocal post_calls
        post_calls += 1
        raise httpx.ConnectError("bağlanamadı", request=httpx.Request("POST", url))

    monkeypatch.setattr(speech.httpx, "post", fail_post)
    monkeypatch.setattr(speech, "settings", replace(speech.settings, zonos_cli=tmp_path / "zonos3-cli.exe"))
    pcm_fb, rate_fb = spk.synthesize("Merhaba")
    assert rate_fb == 16000 and list(pcm_fb) == [42] and spk._zonos_warned is True
    pcm_fb2, rate_fb2 = spk.synthesize("Tekrar")
    assert rate_fb2 == 16000 and list(pcm_fb2) == [42] and post_calls == 1


def test_dictation_lifecycle_events(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import app
    from zyros.voice import listener

    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    events = []
    z = app.Zyros(lambda ev, data: events.append((ev, data)), voice=False)
    try:
        # Uyandırma kelimesi yoksa dictation idle olayı yayılır
        z.awake_until = 0.0
        z.on_heard("alakasız arka plan sesi")
        assert ("dictation", {"phase": "idle"}) in events

        # Uyandırma kelimesi varsa heard olayı yayılır
        events.clear()
        submitted = []
        monkeypatch.setattr(z, "submit", lambda cmd: submitted.append(cmd))
        z.on_heard("Zyros saat kaç")
        assert ("heard", {"text": "Zyros saat kaç"}) in events
        assert submitted == ["saat kaç"]

        # Listener on_event geri çağrısı
        listener_events = []
        monkeypatch.setattr(listener, "Recognizer", lambda: object())
        lst = listener.Listener(lambda t: None, lambda v: None, lambda: False, on_event=listener_events.append)
        lst._emit({"phase": "listening"})
        lst._emit({"phase": "transcribing"})
        assert listener_events == [{"phase": "listening"}, {"phase": "transcribing"}]
    finally:
        z.shutdown()


def test_resample_and_prepare_audio():
    from zyros.voice import listener, speech

    raw_48k = np.sin(np.linspace(0, 8 * np.pi, 1440, dtype=np.float32)) * 0.25
    down_48 = listener.resample_to_16k(raw_48k, 48000)
    assert down_48.shape == (listener.FRAME,) and down_48.dtype == np.float32 and np.all(np.isfinite(down_48))

    raw_44k = np.sin(np.linspace(0, 8 * np.pi, 1323, dtype=np.float32)) * 0.25
    down_44 = listener.resample_to_16k(raw_44k, 44100)
    assert down_44.shape == (listener.FRAME,) and down_44.dtype == np.float32 and np.all(np.isfinite(down_44))

    quiet_dc = np.full(1600, 0.2, dtype=np.float32) + np.sin(np.linspace(0, 10 * np.pi, 1600, dtype=np.float32)) * 0.05
    prepared = speech.prepare_audio(quiet_dc)
    assert prepared.shape == (1600 + int(speech.RATE * 0.15),)
    assert float(np.max(np.abs(prepared))) > 0.35
    assert float(np.max(np.abs(prepared[-2400:]))) == 0.0


def test_asr_model_discovery_and_hallucination_filter(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import prefs
    from zyros.voice import speech

    base_asr = tmp_path / "asr"
    turbo_asr = tmp_path / "asr-profiles" / "large-v3-turbo" / "asr"
    base_asr.mkdir(parents=True)
    turbo_asr.mkdir(parents=True)
    (base_asr / "model.bin").write_bytes(b"small")
    (turbo_asr / "model.bin").write_bytes(b"turbo")

    monkeypatch.setattr(speech, "settings", replace(speech.settings, asr_dir=base_asr))
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")

    models = speech.find_asr_models()
    assert len(models) == 2
    assert models[0]["name"] == "Whisper large-v3-turbo"
    assert speech.current_asr_model() == turbo_asr

    seg_ok = type("Seg", (), {"no_speech_prob": 0.1, "avg_logprob": -0.3, "compression_ratio": 1.2})()
    seg_ghost = type("Seg", (), {"no_speech_prob": 0.85, "avg_logprob": -0.5, "compression_ratio": 1.1})()
    assert speech._is_hallucination(seg_ok, "Spotify'da müzik aç") is False
    assert speech._is_hallucination(seg_ok, "Altyazı M.K.") is True
    assert speech._is_hallucination(seg_ghost, "Evet") is True


def test_command_queue_preserves_messages_while_thinking_and_supports_cancel(tmp_path, monkeypatch):
    import threading
    import time
    from dataclasses import replace
    from zyros import app

    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    events = []
    z = app.Zyros(lambda ev, data: events.append((ev, data)), voice=False)
    try:
        first_started = threading.Event()
        release_first = threading.Event()
        seen_commands = []

        class GateBrain:
            label = "GateBrain"

            def respond(self, text, on_event=None):
                seen_commands.append(text)
                if len(seen_commands) == 1:
                    first_started.set()
                    release_first.wait(timeout=3.0)
                return f"Yanıt: {text}"

            def reset(self):
                pass

            def close(self):
                pass

        z.brain = GateBrain()
        z.submit("ilk soru")
        assert first_started.wait(timeout=2.0)

        # İlk görev "thinking" aşamasındayken yazılı ve uyandırma kelimesiz sesli komut gönder
        for _ in range(50):
            if z._state == "thinking":
                break
            time.sleep(0.01)
        assert z._state == "thinking"

        z.submit("ikinci soru")
        z.on_heard("arka plan sohbeti")
        assert ("dictation", {"phase": "idle"}) in events
        z.on_heard("Zyros üçüncü soru")
        z.submit("iptal edilecek")
        remaining = z.cancel_queued(2)
        assert remaining == ["ikinci soru", "üçüncü soru"]

        release_first.set()
        deadline = time.monotonic() + 3.0
        while z.busy.locked() and time.monotonic() < deadline:
            time.sleep(0.02)

        assert not z.busy.locked()
        assert seen_commands == ["ilk soru", "ikinci soru", "üçüncü soru"]
        assert ("queue", {"items": ["ikinci soru", "üçüncü soru"]}) in events
        assert ("queue", {"items": []}) in events
        assert z.awake_until <= time.monotonic()
        assert z._state == "idle"
    finally:
        z.shutdown()


def test_voice_diagnostics_without_device_names_or_errors(monkeypatch):
    from types import SimpleNamespace
    from zyros.app import StartupTimings, Zyros

    z = Zyros.__new__(Zyros)
    z.startup = StartupTimings()
    z.voice_enabled = False
    z.speaker = z.listener = None
    assert z.voice_diagnostics() == {"microphone": "disabled", "speech": "disabled"}
    z.voice_enabled = True
    assert z.voice_diagnostics()["microphone"] == "pending"
    z.startup.finish()
    assert z.voice_diagnostics()["speech"] == "unavailable"
    z.listener = SimpleNamespace(mic_error="private device details")
    z.speaker = SimpleNamespace(label="private voice")
    z.tts_muted = z.mic_paused = True
    assert z.voice_diagnostics() == {"microphone": "error", "speech": "muted"}
    z.listener.mic_error = None
    assert z.voice_diagnostics()["microphone"] == "paused"
    z.tts_muted = z.mic_paused = False
    monkeypatch.setattr(z, "_is_listener_muted", lambda: True)
    assert z.voice_diagnostics()["microphone"] == "waiting"
    monkeypatch.setattr(z, "_is_listener_muted", lambda: False)
    assert z.voice_diagnostics() == {"microphone": "loaded", "speech": "loaded"}


def test_startup_timings_freeze_on_failure(monkeypatch):
    from zyros import app
    from types import SimpleNamespace

    clock = iter([0, 0.125, 1, 2])
    monkeypatch.setattr(app, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    timing = app.StartupTimings()
    timing.mark("model")
    current = timing.snapshot()
    assert current["status"] == "running"
    assert current["stages"][-1]["ms"] == 875
    timing.finish(failed=True)
    timing.mark("interface")
    timing.finish()
    assert timing.snapshot() == {
        "status": "failed", "total_ms": 2000,
        "stages": [{"stage": "initialization", "ms": 125}, {"stage": "model", "ms": 1875}],
    }


def test_boot_emits_progressive_flux_milestones(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import app

    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    events = []
    fake_brain = type("FakeBrain", (), {
        "label": "FakeBrain",
        "respond": lambda self, t, cb=None: "ok",
        "reset": lambda self: None,
        "close": lambda self: None,
    })()
    monkeypatch.setattr(app, "saved_brain", lambda: "local")
    monkeypatch.setattr(app, "build_brain", lambda r, m, c, choice: fake_brain)

    z = app.Zyros(lambda ev, data: events.append((ev, data)), voice=False)
    try:
        z.boot()
        steps = [data for ev, data in events if ev == "boot_progress"]
        values = [s["value"] for s in steps]
        assert values and values[0] < 20 and values[-1] == 100
        assert values == sorted(values)
        assert steps[-1]["label"] == "zyros hazır"
        model_step = next(s for s in steps if s["value"] == 35)
        assert model_step["detail"] == "Yazılı mod"
        report = z.startup.snapshot()
        assert report["status"] == "ready"
        assert [s["stage"] for s in report["stages"]] == ["initialization", "tools", "model", "interface"]
        assert "FakeBrain" not in str(report)
        assert all(s["label"] != "mikrofon hazırlanıyor" for s in steps)
    finally:
        z.shutdown()


def test_active_task_cancellation_in_brain_and_app(tmp_path, monkeypatch):
    import threading
    import time
    from dataclasses import replace
    from zyros import app
    from zyros.brain import local
    from zyros.brain.base import TASK_CANCELLED_REPLY

    # LocalBrain akış iptali: yarım kalan tur geri alınmalı
    closed_streams = []

    class CancellableStreamResp:
        def __init__(self, brain_obj):
            self._brain = brain_obj

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            return None

        def close(self):
            closed_streams.append(True)

        def iter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"Parça "}}]}'
            self._brain.cancel()
            yield 'data: {"choices":[{"delta":{"content":"devamı"}}]}'

    brain = object.__new__(local.LocalBrain)
    brain.registry = Registry()
    brain.facts = lambda: ""
    brain.confirm = safety.deny_all
    brain.messages = [{"role": "user", "content": "eski"}, {"role": "assistant", "content": "yanıt"}]
    brain.model = "test"
    brain.process = None
    monkeypatch.setattr(local.httpx, "stream", lambda *a, **kw: CancellableStreamResp(brain))

    deltas = []
    out = brain.respond("iptal edilecek soru", lambda ev, d: deltas.append((ev, d)))
    assert out == TASK_CANCELLED_REPLY
    assert closed_streams == [True]
    assert len(brain.messages) == 2

    # Zyros.cancel_task ve STOP_WORDS aktif görevi iptal etmeli
    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    events = []
    z = app.Zyros(lambda ev, d: events.append((ev, d)), voice=False)
    try:
        started = threading.Event()
        released = threading.Event()

        class SlowBrain:
            label = "SlowBrain"

            def __init__(self):
                self._cancelled = False

            def cancel(self):
                self._cancelled = True
                released.set()

            def respond(self, text, emit):
                started.set()
                released.wait(timeout=3.0)
                return TASK_CANCELLED_REPLY if self._cancelled else "bitti"

            def reset(self):
                pass

            def close(self):
                pass

        z.brain = SlowBrain()
        z.submit("uzun görev")
        assert started.wait(timeout=2.0)
        z.submit("dur")
        deadline = time.monotonic() + 3.0
        while z.busy.locked() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not z.busy.locked()
        assert ("reply", {"text": TASK_CANCELLED_REPLY}) in events
        assert ("log", {"text": "Aktif görev iptal edildi."}) in events
    finally:
        z.shutdown()


def test_plan_mode_enforces_mutating_tools_and_unlocks_on_approval(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import app, prefs

    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    z = app.Zyros(lambda *a: None, voice=False)
    try:
        ran = []
        z.registry.add(Tool("read_only_tool", "okuma", schema({}), lambda: "okuma tamam"))
        z.registry.add(Tool("mutating_tool", "yazma", schema({}), lambda: ran.append(1) or "yazıldı", mutating=True))
        z.registry.add(Tool("clipboard", "pano", schema({"text": {"type": "string"}}, []), lambda text="": "pano", mutating=False))

        z.set_mode("plan")
        assert z.registry.execute("read_only_tool", {}, safety.deny_all) == "okuma tamam"
        assert z.registry.execute("clipboard", {}, safety.deny_all) == "pano"
        blocked = z.registry.execute("mutating_tool", {}, safety.deny_all)
        assert "PLAN_MODU_ENGELI" in blocked and ran == []
        blocked_clip = z.registry.execute("clipboard", {"text": "yaz"}, safety.deny_all)
        assert "PLAN_MODU_ENGELI" in blocked_clip

        class PlanBrain:
            label = "PlanBrain"

            def respond(self, text, emit):
                if "PLAN ONAYLANDI" in text:
                    return z.registry.execute("mutating_tool", {}, safety.deny_all)
                res = z.registry.execute("mutating_tool", {}, safety.deny_all)
                return f"Plan: 1) Yaz. (engel: {res.startswith('PLAN_MODU_ENGELI')})"

            def reset(self):
                pass

            def close(self):
                pass

        z.brain = PlanBrain()
        z.busy.acquire()
        z._run("dosya yaz")
        assert ran == []
        assert z._plan_pending is True

        z.busy.acquire()
        z._run("evet uygula")
        assert ran == [1]
        assert z._plan_approved is False
    finally:
        z.shutdown()


def test_claude_brain_streaming_thinking_and_cancel():
    from types import SimpleNamespace
    from zyros.brain.base import TASK_CANCELLED_REPLY
    from zyros.brain.claude import ClaudeBrain

    stream_events = [
        SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="thinking_delta", thinking="Adım 1. ")),
        SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="text_delta", text="Hazır ")),
        SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="text_delta", text="efendim.")),
    ]
    final_msg = SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text="Hazır efendim.")],
    )

    class FakeStream:
        def __init__(self, events, final):
            self._events = events
            self._final = final

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def __iter__(self):
            return iter(self._events)

        def get_final_message(self):
            return self._final

        def close(self):
            pass

    brain = object.__new__(ClaudeBrain)
    brain.registry = Registry()
    brain.facts = lambda: ""
    brain.confirm = safety.deny_all
    brain.messages = []
    brain.client = SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: FakeStream(stream_events, final_msg)))
    )

    emitted = []
    reply = brain.respond("selam", lambda ev, d: emitted.append((ev, d)))
    assert reply == "Hazır efendim."
    assert ("thinking_delta", {"text": "Adım 1. "}) in emitted
    assert ("reply_delta", {"text": "Hazır "}) in emitted
    assert ("reply_delta", {"text": "efendim."}) in emitted

    # İptal durumu
    def cancel_stream(**kw):
        brain.cancel()
        return FakeStream(stream_events, final_msg)

    brain.client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=cancel_stream)))
    assert brain.respond("iptal et", lambda ev, d: None) == TASK_CANCELLED_REPLY


def test_compact_messages_and_seed_history():
    from zyros.brain.base import build_seed_messages, compact_messages

    msgs = []
    for i in range(10):
        msgs.append({"role": "user", "content": f"Soru {i}"})
        msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}"}]})
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": f"çıktı {i}"})
        msgs.append({"role": "assistant", "content": f"Cevap {i}"})

    compacted = compact_messages(msgs, max_messages=12, keep_recent=8)
    assert len(compacted) < len(msgs)
    assert compacted[0]["role"] == "user" and "[Önceki konuşma özeti]" in compacted[0]["content"]
    assert compacted[1]["role"] == "assistant"
    assert compacted[2]["role"] == "user" and isinstance(compacted[2]["content"], str)

    rows = [
        ("zyros", "Zyros görev başında. Merhaba efendim.", "2026-12-13 10:00:00"),
        ("zyros", "Önceki baştaki asistan mesajı", "2026-12-13 10:00:01"),
        ("user", "Saat kaç?", "2026-12-13 10:01:00"),
        ("zyros", "10:01.", "2026-12-13 10:01:05"),
        ("user", "Yarım kalmış soru", "2026-12-13 10:02:00"),
    ]
    seeded = build_seed_messages(rows)
    assert seeded == [
        {"role": "user", "content": "Saat kaç?"},
        {"role": "assistant", "content": "10:01."},
    ]


def test_zonos_server_auto_start_and_mmproj_vram_diagnostics(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros.brain import local
    from zyros.voice import speech

    # ZONOS3 sunucu başlatma ve kapatma
    srv_exe = tmp_path / "zonos3-server.exe"
    mdl_file = tmp_path / "backbone-ptq.gguf"
    srv_exe.write_bytes(b"exe")
    mdl_file.write_bytes(b"gguf")

    class FakeProc:
        def __init__(self):
            self.terminated = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

    fake_proc = FakeProc()
    alive_checks = {"n": 0}

    def fake_alive():
        alive_checks["n"] += 1
        return alive_checks["n"] >= 2

    monkeypatch.setattr(speech, "settings", replace(
        speech.settings, data_dir=tmp_path, zonos_server=srv_exe, zonos_model=mdl_file, zonos_url="http://127.0.0.1:1919"
    ))
    monkeypatch.setattr(speech, "zonos_server_alive", fake_alive)
    monkeypatch.setattr(speech.subprocess, "Popen", lambda *a, **kw: fake_proc)
    proc = speech.start_zonos_server(timeout=2.0)
    assert proc is fake_proc
    spk = object.__new__(speech.Speaker)
    spk._stop = type("Ev", (), {"set": lambda self: None})()
    spk._zonos_proc = proc
    spk.close()
    assert fake_proc.terminated is True

    # find_mmproj ve find_models vision/vram_warning bayrakları
    model_dir = tmp_path / "models"
    sub_dir = model_dir / "gemma-4-12b"
    sub_dir.mkdir(parents=True)
    big_model = sub_dir / "gemma-4-12B-it-Q4_0.gguf"
    big_model.write_bytes(b"x")
    mmproj = model_dir / "mmproj-gemma-4-12B-F16.gguf"
    mmproj.write_bytes(b"m")

    monkeypatch.setattr(local, "settings", replace(local.settings, model_dirs=(model_dir,)))
    monkeypatch.setattr(local, "MIN_MODEL_BYTES", 1)
    monkeypatch.setattr(local, "_gpu_vram_gb", lambda: 0.0000000005)
    assert local.find_mmproj(big_model) == mmproj
    found = local.find_models()
    assert len(found) == 1
    assert found[0]["vision"] is True and found[0]["vram_warning"] is True


def test_tray_autostart_and_system_prefs_roundtrip(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import app, prefs, tray

    fake_store: dict[str, str] = {}

    class FakeKey:
        def __init__(self, writable=False):
            self.writable = writable

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_open_key(root, subkey, reserved=0, access=0):
        return FakeKey()

    def fake_create_key(root, subkey):
        return FakeKey(writable=True)

    def fake_query(key, name):
        if name not in fake_store:
            raise FileNotFoundError(name)
        return fake_store[name], 1

    def fake_set(key, name, reserved, typ, val):
        fake_store[name] = val

    def fake_delete(key, name):
        if name not in fake_store:
            raise FileNotFoundError(name)
        del fake_store[name]

    monkeypatch.setattr(tray.winreg, "OpenKey", fake_open_key)
    monkeypatch.setattr(tray.winreg, "CreateKey", fake_create_key)
    monkeypatch.setattr(tray.winreg, "QueryValueEx", fake_query)
    monkeypatch.setattr(tray.winreg, "SetValueEx", fake_set)
    monkeypatch.setattr(tray.winreg, "DeleteValue", fake_delete)
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))

    assert tray.is_autostart_enabled() is False
    z = app.Zyros(lambda *a: None, voice=False)
    try:
        res = z.set_system_prefs(True, True)
        assert "Açık" in res
        assert app.saved_minimize_to_tray() is True
        assert tray.is_autostart_enabled() is True
        assert z.system_prefs() == {"minimize_to_tray": True, "autostart": True}

        z.set_system_prefs(False, False)
        assert app.saved_minimize_to_tray() is False
        assert tray.is_autostart_enabled() is False
    finally:
        z.shutdown()


def test_app_reminder_daemon_checks_due_reminders_and_speaks(tmp_path, monkeypatch):
    import json
    import time
    from dataclasses import replace
    from zyros import app

    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    now = time.time()
    (tmp_path / "reminders.json").write_text(json.dumps([
        {"id": 1, "message": "Su iç", "due_ts": now - 5},
        {"id": 2, "message": "Gelecek", "due_ts": now + 300},
    ]), encoding="utf-8")

    events = []
    spoke = []
    z = app.Zyros(lambda ev, d: events.append((ev, d)), voice=False)
    try:
        z.speaker = type("Spk", (), {
            "say": lambda self, text, on_level=None: spoke.append(text),
            "stop": lambda self: None,
            "speaking": type("Ev", (), {"is_set": lambda self: False})(),
        })()
        due = z._check_due_reminders(now=now, notify_toast=False)
        assert len(due) == 1 and due[0]["message"] == "Su iç"
        assert spoke == ["Hatırlatma: Su iç"]
        assert ("log", {"text": "⏰ Hatırlatıcı: Su iç"}) in events
        remaining = json.loads((tmp_path / "reminders.json").read_text(encoding="utf-8"))
        assert [r["id"] for r in remaining] == [2]
        hist = json.loads((tmp_path / "reminders_history.json").read_text(encoding="utf-8"))
        assert hist and hist[-1]["message"] == "Su iç"

        # Tekrarlayan hatırlatıcı tetiklenince otomatik yeniden planlanmalı
        (tmp_path / "reminders.json").write_text(
            json.dumps([{"id": 3, "message": "İlaç", "due_ts": now - 5, "repeat": "every:15m"}], ensure_ascii=False),
            encoding="utf-8",
        )
        due2 = z._check_due_reminders(now=now, notify_toast=False)
        assert len(due2) == 1
        rem2 = json.loads((tmp_path / "reminders.json").read_text(encoding="utf-8"))
        assert len(rem2) == 1 and rem2[0]["due_ts"] > now
    finally:
        z.shutdown()


def test_boot_degrades_gracefully_without_local_model_or_voice(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import app, prefs, vault
    from zyros.brain.base import UnconfiguredBrain
    from zyros.voice import listener, speech

    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    monkeypatch.setattr(vault, "put", lambda k, v: None)
    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    monkeypatch.setattr(app, "saved_brain", lambda: "local")

    fake_brain = type("ReadyBrain", (), {
        "label": "ReadyBrain",
        "respond": lambda self, t, cb=None: "hazır",
        "reset": lambda self: None,
        "close": lambda self: None,
    })()

    def fake_build(reg, mem, confirm, choice):
        if choice == "local":
            raise RuntimeError("Yerel model bulunamadı")
        return fake_brain

    monkeypatch.setattr(app, "build_brain", fake_build)
    monkeypatch.setattr(speech, "Speaker", lambda: (_ for _ in ()).throw(FileNotFoundError("piper yok")))
    monkeypatch.setattr(listener, "Listener", lambda *a, **kw: (_ for _ in ()).throw(FileNotFoundError("asr yok")))

    events = []
    z = app.Zyros(lambda ev, d: events.append((ev, d)), voice=True)
    monkeypatch.setattr(z, "_bind_hotkey", lambda: None)
    try:
        z.boot()
        assert isinstance(z.brain, UnconfiguredBrain)
        assert z.speaker is None and z.listener is None
        assert ("boot_progress", {"value": 100, "label": "zyros hazır", "detail": "Ayarlar gerekli"}) in events
        stages = [d for ev, d in events if ev == "boot_progress"]
        assert any(d["value"] == 84 and d["label"] == "mikrofon hazırlanıyor" for d in stages)
        assert stages[-1]["value"] == 100
        assert [s["stage"] for s in z.startup.snapshot()["stages"]][-3:] == ["speech", "microphone", "interface"]
        ready = events.index(("boot_progress", stages[-1]))
        assert any(ev == "state" and d["state"] == "idle" for ev, d in events[ready + 1:])
        assert "Ayarlar" in z.brain.respond("selam", lambda *a: None)

        res = z.set_brain("gemini", api_key="test-key")
        assert "ReadyBrain" in res
        assert z.brain is fake_brain
    finally:
        z.shutdown()


def test_portable_bootstrap_files_exist(tmp_path):
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    raw = (root / "baslat.bat").read_bytes()
    assert b"\r\n" in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")
    assert b"chcp 65001" not in raw

    bat = raw.decode("ascii")
    reqs = (root / "requirements.txt").read_text(encoding="utf-8")

    assert ".venv\\Scripts\\python.exe" in bat
    assert "requirements.txt" in bat
    for pkg in ("pywebview", "httpx", "faster-whisper", "piper-tts"):
        assert pkg in reqs

    # Gerçek cmd.exe altında ayrıştırma ve mevcut .venv hızlı yolu testi
    probe_bat = tmp_path / "baslat_probe.bat"
    probe_txt = (
        bat.replace('cd /d "%~dp0"', f'cd /d "{root}"')
           .replace('start "" ".venv\\Scripts\\pythonw.exe" -X utf8 -m zyros %*', "echo LAUNCH_OK")
           .replace('start "" ".venv\\Scripts\\python.exe" -X utf8 -m zyros %*', "echo LAUNCH_OK")
    )
    probe_bat.write_bytes(probe_txt.encode("ascii"))
    proc = subprocess.run(["cmd.exe", "/c", str(probe_bat)], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0
    assert "LAUNCH_OK" in proc.stdout
    assert "is not recognized" not in (proc.stdout + proc.stderr)


def test_hud_open_external_allows_only_https_and_links_valid(monkeypatch):
    from pathlib import Path
    from zyros import __main__ as zyros_main

    opened = []
    monkeypatch.setattr(zyros_main.webbrowser, "open", lambda u: opened.append(u) or True)
    api = zyros_main.HudApi()

    assert api.open_external("https://huggingface.co/ggml-org/gemma-4-E4B-it-GGUF") is True
    assert opened == ["https://huggingface.co/ggml-org/gemma-4-E4B-it-GGUF"]
    assert api.open_external("file:///C:/Windows/win.ini") is False
    assert api.open_external("javascript:alert(1)") is False
    assert api.open_external("http://example.com") is False
    assert len(opened) == 1

    html = (Path(__file__).resolve().parent.parent / "zyros" / "hud" / "index.html").read_text(encoding="utf-8")
    for expected in (
        "https://huggingface.co/ggml-org/gemma-4-E4B-it-GGUF",
        "https://github.com/ggml-org/llama.cpp/releases",
        "https://aistudio.google.com/apikey",
        "https://huggingface.co/rhasspy/piper-voices/tree/main/tr/tr_TR",
        "https://huggingface.co/Systran/faster-whisper-small",
    ):
        assert f'data-url="{expected}"' in html


def test_logo_assets_present_and_referenced():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    hud = root / "zyros" / "hud"
    assert (hud / "zyros-logo.svg").is_file()
    assert (hud / "zyros-icon.svg").is_file()
    assert (hud / "zyros.ico").is_file() and (hud / "zyros.ico").stat().st_size > 100

    html = (hud / "index.html").read_text(encoding="utf-8")
    assert "zyros-logo.svg" in html and "zyros-icon.svg" in html and "zyros.ico" in html
    assert "brand-icon" in html and "create-shortcut" in html
    main_py = (root / "zyros" / "__main__.py").read_text(encoding="utf-8")
    assert "zyros.ico" in main_py and "SetCurrentProcessExplicitAppUserModelID" in main_py
    assert "zyros.ico" in (root / "zyros" / "tray.py").read_text(encoding="utf-8")
    assert "zyros.ico" in (root / "zyros" / "app.py").read_text(encoding="utf-8")
    assert "zyros.ico" in (root / "zyros" / "builtin_skills" / "hatirlatici_kur" / "skill.py").read_text(encoding="utf-8")
    assert "zyros-icon.svg" in (hud / "hud.js").read_text(encoding="utf-8")
    assert "zyros-logo.svg" in (root / "README.md").read_text(encoding="utf-8")


def test_speaking_orb_shapes_and_tool_mapping():
    from pathlib import Path

    hud_dir = Path(__file__).resolve().parent.parent / "zyros" / "hud"
    orb_js = (hud_dir / "speaking-orb.js").read_text(encoding="utf-8")
    hud_js = (hud_dir / "hud.js").read_text(encoding="utf-8")

    for shape in ("listening", "thinking", "searching", "speaking", "done", "coding", "vision", "music", "files", "memory", "timer", "shield"):
        assert f'"{shape}"' in orb_js
    for show in ("z_logo", "wink", "saturn", "star", "infinity", "galaxy"):
        assert f'"{show}"' in orb_js
    assert "setIdle(" in orb_js and "triggerFunShow(" in orb_js
    assert "function orbStateForTool(" in hud_js
    for target in ('"vision"', '"music"', '"shield"', '"timer"', '"memory"', '"files"', '"coding"', '"searching"'):
        assert target in hud_js


def test_zonos_probe_without_optional_proxy_support(monkeypatch):
    from zyros.voice import speech

    def missing_proxy(*args, **kwargs):
        raise ImportError("socksio")

    monkeypatch.setattr(speech.httpx, "get", missing_proxy)
    assert speech.zonos_server_alive() is False


def test_piper_voice_download_and_portable_discovery(tmp_path, monkeypatch):
    from dataclasses import replace
    from pathlib import Path
    from zyros import __main__ as zyros_main
    from zyros import app, prefs
    from zyros.voice import speech

    # Var olmayan sürücüde varsayılan klasör taşınabilir data/models/tts yoluna düşer
    missing_tts = Path("Z:/NoSuchDrive/tts")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    monkeypatch.setattr(speech, "settings", replace(
        speech.settings,
        tts_dir=missing_tts,
        tts_voice=missing_tts / "fahrettin" / "tr_TR-fahrettin-medium.onnx",
        data_dir=data_dir,
    ))
    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=data_dir, skills_dir=tmp_path / "skills"))

    install_dir = speech.default_tts_install_dir()
    assert install_dir == data_dir / "models" / "tts"

    # Sahte httpx.Client ile .onnx + .onnx.json indirme doğrulaması
    class FakeResp:
        def __init__(self, payload: bytes):
            self._payload = payload
            self.headers = {"content-length": str(len(payload))}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            return None

        def iter_bytes(self, chunk_size=65536):
            for i in range(0, len(self._payload), chunk_size):
                yield self._payload[i:i + chunk_size]

    fake_json = b'{"audio": {"sample_rate": 22050}}'
    fake_onnx = b"ONNX" + b"\x01" * 1024

    class FakeClient:
        def __init__(self, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url):
            if url.endswith(".json"):
                return FakeResp(fake_json)
            return FakeResp(fake_onnx)

    monkeypatch.setattr(speech.httpx, "Client", FakeClient)

    progress: list[tuple[int, str]] = []
    out_path = speech.download_piper_voice("fettah", on_progress=lambda p, d: progress.append((p, d)))
    assert out_path == install_dir / "fettah" / "tr_TR-fettah-medium.onnx"
    assert out_path.is_file() and out_path.read_bytes() == fake_onnx
    json_path = Path(str(out_path) + ".json")
    assert json_path.is_file() and json_path.read_bytes() == fake_json
    assert list(out_path.parent.glob("*.part")) == []
    assert progress and progress[-1][0] == 100

    # Keşif ve otomatik ses seçimi
    found = speech.find_piper_voices()
    assert len(found) == 1 and "Fettah" in found[0]["name"]
    assert speech.current_piper_voice() == out_path

    # HTML hata sayfası gelirse .part temizlenip hata fırlatılır
    class BadClient(FakeClient):
        def stream(self, method, url):
            if url.endswith(".json"):
                return FakeResp(fake_json)
            return FakeResp(b"<html>404 Not Found</html>")

    monkeypatch.setattr(speech.httpx, "Client", BadClient)
    with pytest.raises(ValueError, match="HTML"):
        speech.download_piper_voice("dfki")
    assert not (install_dir / "dfki" / "tr_TR-dfki-medium.onnx.part").exists()
    assert not (install_dir / "dfki" / "tr_TR-dfki-medium.onnx").exists()

    # Zyros.download_piper_voice speaker yokken bile Speaker kurup etkinleştirir
    monkeypatch.setattr(speech.httpx, "Client", FakeClient)

    class FakeSpeaker:
        def __init__(self):
            self.voice_path = speech.current_piper_voice()
            self.label = f"Piper · {speech._voice_display_name(self.voice_path)}"
            self.speaking = type("Ev", (), {"is_set": lambda self: False})()

        def reload(self, engine=None, voice_path=None):
            if voice_path:
                self.voice_path = voice_path
                self.label = f"Piper · {speech._voice_display_name(voice_path)}"
            return self.label

        def stop(self):
            pass

    monkeypatch.setattr(speech, "Speaker", FakeSpeaker)
    events: list[tuple[str, dict]] = []
    z = app.Zyros(lambda ev, d: events.append((ev, d)), voice=True)
    try:
        assert z.speaker is None
        res = z.download_piper_voice("dfki")
        assert res["ok"] is True and "dfki" in res["message"].lower()
        assert isinstance(z.speaker, FakeSpeaker)
        assert ("tts_download", {"state": "done", "voice_id": "dfki", "percent": 100, "text": "Ses: Piper · Dfki (medium) · Kurulum tamamlandı."}) in events
        assert any(ev == "tts_label" and "Dfki" in d["label"] for ev, d in events)

        api = zyros_main.HudApi()
        api._zyros = z
        api_res = api.download_piper_voice("fettah")
        assert api_res["ok"] is True and "Fettah" in api_res["message"]
    finally:
        z.shutdown()

    hud_dir = Path(__file__).resolve().parent.parent / "zyros" / "hud"
    html = (hud_dir / "index.html").read_text(encoding="utf-8")
    hud_js = (hud_dir / "hud.js").read_text(encoding="utf-8")
    assert 'data-voice="fettah"' in html and 'data-voice="dfki"' in html and 'id="tts-dl-wrap"' in html
    assert "tts_download:" in hud_js and 'download_piper_voice' in hud_js


def test_wake_word_handles_turkish_inflections_splits_and_variants(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import app
    from zyros.config import settings
    from zyros.voice.wake import split_wake

    wakes = settings.wake_words
    for phrase, expected in (
        ("Zyros'tan hava durumu", "hava durumu"),
        ("Zayros'u aç", "aç"),
        ("Zay ros saat kaç?", "saat kaç"),
        ("Hey Zay ros müzik aç", "müzik aç"),
        ("Zayrus saat kaç", "saat kaç"),
        ("Siroz saat kaç", "saat kaç"),
        ("Cyrus merhaba", "merhaba"),
    ):
        ok, cmd = split_wake(phrase, wakes)
        assert ok is True and cmd == expected, f"{phrase!r} -> {(ok, cmd)!r}"

    for non_wake in (
        "sıradan bir cümle zyros",
        "sırası gelince bakarız",
        "bu gün zyros hakkında konuştuk",
        "Bugün hava çok güzel",
        "Yarın toplantı var",
    ):
        assert split_wake(non_wake, wakes)[0] is False

    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    events: list[tuple[str, dict]] = []
    z = app.Zyros(lambda ev, data: events.append((ev, data)), voice=False)
    try:
        z.awake_until = 0.0
        z.on_heard("sıradan bir cümle")
        assert ("dictation", {"phase": "idle"}) in events
        assert ("heard_ignored", {"text": "sıradan bir cümle"}) in events
    finally:
        z.shutdown()


def test_listener_prefers_directsound_and_falls_back_on_dead_mic(monkeypatch):
    import sys
    import types
    import numpy as np
    from zyros.voice import listener

    assert listener._HOST_PRIORITY.index("windows directsound") < listener._HOST_PRIORITY.index("windows wasapi")

    fake_apis = [
        {"name": "MME"},
        {"name": "Windows DirectSound"},
        {"name": "Windows WASAPI"},
    ]
    fake_devices = [
        {"name": "Kulaklık (4- HD 4.40BT)", "hostapi": 0, "max_input_channels": 2, "default_samplerate": 44100.0},
        {"name": "Kulaklık (4- HD 4.40BT)", "hostapi": 2, "max_input_channels": 1, "default_samplerate": 16000.0},
        {"name": "Mikrofon (NVIDIA Broadcast)", "hostapi": 1, "max_input_channels": 2, "default_samplerate": 44100.0},
        {"name": "Mikrofon (NVIDIA Broadcast)", "hostapi": 2, "max_input_channels": 2, "default_samplerate": 48000.0},
    ]

    opened: list[int | None] = []
    created_lst: list[listener.Listener] = []

    class FakeInputStream:
        def __init__(self, device=None, samplerate=16000, channels=1, dtype="float32", blocksize=480, callback=None):
            self.device = device
            self.callback = callback
            opened.append(device)

        def __enter__(self):
            # Aday cihaz 2 (DirectSound) sadece 0.0 sessizlik üretiyor -> yedek cihaza düşmeli;
            # sonraki canlı cihazda canlı örnek gönderip testi bitir.
            if self.device in (0, 2) and self.callback:
                for _ in range(10):
                    self.callback(np.zeros((480, 1), dtype=np.float32), 480, None, None)
            elif self.callback:
                self.callback(np.full((480, 1), 0.02, dtype=np.float32), 480, None, None)
                if created_lst:
                    created_lst[0].stop()
            return self

        def __exit__(self, *args):
            return False

    fake_sd = types.SimpleNamespace(
        query_devices=lambda *a, **kw: fake_devices[2] if kw.get("kind") == "input" else fake_devices,
        query_hostapis=lambda: fake_apis,
        InputStream=FakeInputStream,
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)

    cands = listener.resolve_mic_candidates("Mikrofon (NVIDIA Broadcast)")
    assert [c[0] for c in cands][:2] == [2, 3]  # önce DirectSound (2), sonra WASAPI (3)

    monkeypatch.setattr(listener, "Recognizer", lambda: object())
    monkeypatch.setattr(listener, "ZERO_FRAME_LIMIT", 5)
    monkeypatch.setattr(listener, "DEAD_STREAM_SECONDS", 0.05)

    evts: list[dict] = []
    lst = listener.Listener(lambda t: None, lambda v: None, lambda: False, on_event=evts.append)
    created_lst.append(lst)
    lst._device_name = "Mikrofon (NVIDIA Broadcast)"
    lst._running.set()
    lst._capture()

    assert len(opened) >= 2 and opened[0] == 2
    assert any(e.get("phase") == "mic_fallback" for e in evts)


def test_local_brain_compact_tools_thinking_flag_and_hallucinations(monkeypatch):
    import json
    from dataclasses import replace
    from zyros.brain import gemini, local
    from zyros.config import settings
    from zyros.skills import BUILTIN_SKILLS_DIR, SkillManager
    from zyros.tools import system
    from zyros.tools.registry import Registry
    from zyros.voice import speech

    reg = Registry()
    system.register(reg)
    sm = SkillManager(settings.skills_dir, reg, safety.deny_all, builtin_root=BUILTIN_SKILLS_DIR)
    sm.register_tools()
    sm.load_all()

    lb = object.__new__(local.LocalBrain)
    lb.registry = reg
    lb.facts = lambda: ""
    lb.confirm = safety.deny_all
    lb.messages = []
    lb.model = "test"
    lb.process = None

    tools = lb._tools()
    serialized = json.dumps(tools, ensure_ascii=False)
    assert len(tools) == len(reg.all())
    assert len(serialized) < 24000
    assert (len(serialized) / len(tools)) < 390

    # Parametre tipleri, enum ve required alanları korunmuş olmalı
    hatir = next(t["function"] for t in tools if t["function"]["name"] == "skill_hatirlatici_kur")
    assert "action" in hatir["parameters"]["properties"]
    assert hatir["parameters"]["properties"]["action"]["enum"]

    # Yerel düşünme varsayılan olarak kapalı gönderilir; Gemini ise extra_body göndermez
    monkeypatch.setattr(local, "settings", replace(local.settings, llama_thinking=False))
    assert lb._extra_body() == {"chat_template_kwargs": {"enable_thinking": False}}
    monkeypatch.setattr(local, "settings", replace(local.settings, llama_thinking=True))
    assert lb._extra_body() == {}

    gb = object.__new__(gemini.GeminiBrain)
    assert gb._extra_body() == {}

    # Sessizlik halüsinasyonları filtrelenir, gerçek komutlar korunur
    seg_low = type("Seg", (), {"no_speech_prob": 0.45, "avg_logprob": -0.3, "compression_ratio": 1.1})()
    seg_ok = type("Seg", (), {"no_speech_prob": 0.05, "avg_logprob": -0.2, "compression_ratio": 1.1})()
    assert speech._is_hallucination(seg_ok, "İzlediğiniz için teşekkür ederim.") is True
    assert speech._is_hallucination(seg_low, "Teşekkürler.") is True
    assert speech._is_hallucination(seg_ok, "Zyros saat kaç?") is False


def test_one_click_llama_model_and_asr_downloads(tmp_path, monkeypatch):
    import io
    import json
    import threading
    import zipfile
    from dataclasses import replace
    from pathlib import Path
    from zyros import __main__ as zyros_main
    from zyros import app, downloads, prefs, vault
    from zyros.brain import local
    from zyros.voice import speech

    missing = Path("Z:/NoSuchDrive")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    monkeypatch.setattr(vault, "get", lambda k: "")

    dflt = downloads.settings
    new_settings = replace(
        dflt,
        data_dir=data_dir,
        skills_dir=tmp_path / "skills",
        llama_server=missing / "bin" / "llama-server.exe",
        llama_model=missing / "models" / "gemma.gguf",
        model_dirs=(missing / "models",),
        asr_dir=missing / "asr",
    )
    monkeypatch.setattr(downloads, "settings", new_settings)
    monkeypatch.setattr(local, "settings", new_settings)
    monkeypatch.setattr(local, "MIN_MODEL_BYTES", 1)
    monkeypatch.setattr(speech, "settings", new_settings)
    monkeypatch.setattr(app, "settings", new_settings)

    assert downloads.default_llama_server_dir() == data_dir / "bin" / "llama.cpp"
    assert downloads.default_model_install_dir() == data_dir / "models" / "llm"
    assert downloads.default_asr_install_dir() == data_dir / "models" / "asr"

    # select_llama_assets NVIDIA CUDA + cudart vs Vulkan seçimi
    fake_assets = [
        {"name": "llama-b9999-bin-win-cpu-x64.zip", "browser_download_url": "https://ex/cpu.zip"},
        {"name": "llama-b9999-bin-win-vulkan-x64.zip", "browser_download_url": "https://ex/vulkan.zip"},
        {"name": "llama-b9999-bin-win-cuda-12.4-x64.zip", "browser_download_url": "https://ex/cuda.zip"},
        {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip", "browser_download_url": "https://ex/cudart.zip"},
    ]
    assert [a["name"] for a in downloads.select_llama_assets(fake_assets, has_nvidia=True)] == [
        "llama-b9999-bin-win-cuda-12.4-x64.zip",
        "cudart-llama-bin-win-cuda-12.4-x64.zip",
    ]
    assert [a["name"] for a in downloads.select_llama_assets(fake_assets, has_nvidia=False)] == [
        "llama-b9999-bin-win-vulkan-x64.zip",
    ]

    # Zip-slip reddi
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../escape.txt", "x")
    with pytest.raises(ValueError, match="Güvensiz"):
        downloads._safe_extract_zip(bad_zip, tmp_path / "out")

    # Sahte ZIP + GGUF + Whisper ağ akışı
    def make_zip(entries: dict[str, bytes]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for k, v in entries.items():
                zf.writestr(k, v)
        return buf.getvalue()

    llama_zip = make_zip({"build/bin/llama-server.exe": b"MZexe"})
    cudart_zip = make_zip({"cudart64_12.dll": b"MZdll"})

    class FakeResp:
        def __init__(self, payload: bytes = b"", json_data=None, status_code: int = 200):
            self._payload = payload
            self._json = json_data
            self.status_code = status_code
            self.headers = {"content-length": str(len(payload))}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            if self.status_code >= 400:
                raise downloads.httpx.HTTPStatusError("err", request=downloads.httpx.Request("GET", "https://ex"), response=self)

        def json(self):
            return self._json

        def iter_bytes(self, chunk_size=65536):
            for i in range(0, len(self._payload), chunk_size):
                yield self._payload[i:i + chunk_size]

    class FakeClient:
        def __init__(self, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url):
            # İlk sürüm CI ortasında henüz Windows paketi içermeyebilir -> ikincisini seçmeli
            return FakeResp(json_data=[{"assets": []}, {"assets": fake_assets}])

        def stream(self, method, url, headers=None):
            if url.endswith("cuda.zip"):
                return FakeResp(llama_zip)
            if url.endswith("cudart.zip"):
                return FakeResp(cudart_zip)
            if url.endswith(".gguf"):
                return FakeResp(b"GGUF" + b"\x02" * 64)
            if url.endswith("model.bin"):
                return FakeResp(b"CT2BIN" + b"\x03" * 32)
            if url.endswith(".json"):
                return FakeResp(json.dumps({"model": "whisper"}).encode("utf-8"))
            return FakeResp(status_code=404)

    monkeypatch.setattr(downloads.httpx, "Client", FakeClient)
    monkeypatch.setattr(local, "_gpu_vram_gb", lambda: 8.0)

    exe = downloads.download_llama_server()
    assert exe.is_file() and exe.name == "llama-server.exe"
    assert local.current_llama_server() == exe

    gguf = downloads.download_local_model("gemma4_e4b")
    assert gguf.is_file() and gguf.name == "gemma-4-E4B-it-Q4_K_M.gguf"
    mmproj = gguf.parent / "mmproj-gemma-4-E4B-it-Q8_0.gguf"
    assert mmproj.is_file()
    assert any(m["name"] == "gemma-4-E4B-it-Q4_K_M" and m["vision"] for m in local.find_models())

    cancel_ev = threading.Event()
    cancel_ev.set()
    with pytest.raises(downloads.DownloadCancelled):
        downloads.download_local_model("gemma4_12b", cancel_event=cancel_ev)

    asr_dir = downloads.download_asr_model("whisper_small")
    assert (asr_dir / "model.bin").is_file()
    assert any("small" in m["name"].lower() for m in speech.find_asr_models())

    # Zyros + HudApi üzerinden uçtan uca çağrılar
    events: list[tuple[str, dict]] = []
    z = app.Zyros(lambda ev, d: events.append((ev, d)), voice=False)
    try:
        api = zyros_main.HudApi()
        api._zyros = z
        info = api.brain_info()
        assert info["llama_server_ready"] is True

        res_asr = api.download_asr_model("whisper_small")
        assert res_asr["ok"] is True
        assert any(ev == "asset_download" and d["scope"] == "asr" and d["state"] == "done" for ev, d in events)
        assert api.cancel_asset_download() is True
    finally:
        z.shutdown()

    hud_dir = Path(__file__).resolve().parent.parent / "zyros" / "hud"
    html = (hud_dir / "index.html").read_text(encoding="utf-8")
    hud_js = (hud_dir / "hud.js").read_text(encoding="utf-8")
    for eid in ("dl-llama-btn", "local-dl-wrap", "local-dl-cancel", "asr-dl-wrap", "asr-dl-cancel"):
        assert f'id="{eid}"' in html
    assert 'data-voice="fahrettin"' in html
    assert "asset_download:" in hud_js
    assert "download_llama_server" in hud_js and "download_local_model" in hud_js and "download_asr_model" in hud_js


def test_whisper_vad_split_hallucinations_wake_nfc_and_silence_gate(monkeypatch):
    from pathlib import Path
    from zyros.voice import speech, wake

    assert wake.normalize("I\u0307STANBUL") == "istanbul"
    woke, rest = wake.split_wake("Zyrosu Linkin Park şarkısı aç", ("zyros",))
    assert woke is True and rest == "Linkin Park şarkısı aç"

    assert speech.prepare_audio(np.full(1600, 0.002, dtype=np.float32)).size == 0

    calls = []

    class FakeModel:
        def transcribe(self, audio, **kw):
            calls.append(kw)
            segs = [
                type("Seg", (), {"text": "İzlediğiniz için", "no_speech_prob": 0.05, "avg_logprob": -0.2, "compression_ratio": 1.1})(),
                type("Seg", (), {"text": "teşekkür ederim.", "no_speech_prob": 0.05, "avg_logprob": -0.2, "compression_ratio": 1.1})(),
            ]
            return segs, None

    rec = object.__new__(speech.Recognizer)
    rec._lock = __import__("threading").Lock()
    rec.model_dir = Path("large-v3-turbo")
    rec.device = "cpu"
    rec.model = FakeModel()

    valid_audio = np.sin(np.linspace(0, 12 * np.pi, 3200, dtype=np.float32)) * 0.2
    assert rec.transcribe(valid_audio) == ""
    assert calls and calls[0]["vad_filter"] is True and calls[0]["beam_size"] == 1


def test_listener_evicts_oldest_segment_when_queue_full(monkeypatch):
    import sys
    import types
    from zyros.voice import listener

    monkeypatch.setattr(listener, "Recognizer", lambda: object())
    lst = listener.Listener(lambda t: None, lambda v: None, lambda: False)
    assert lst._segments.maxsize == 4

    for i in range(4):
        lst._segments.put_nowait(np.full(480, float(i + 1), dtype=np.float32))

    class FakeSeg:
        active = False
        calls = 0

        def feed(self, frame):
            self.calls += 1
            if self.calls == 1:
                return np.full(480, 99.0, dtype=np.float32)
            lst.stop()
            return None

        def reset(self):
            pass

    monkeypatch.setattr(listener, "Segmenter", FakeSeg)

    class FakeStream:
        def __init__(self, **kw):
            self.cb = kw["callback"]

        def __enter__(self):
            self.cb(np.full((480, 1), 0.1, dtype=np.float32), 480, None, None)
            self.cb(np.full((480, 1), 0.2, dtype=np.float32), 480, None, None)
            return self

        def __exit__(self, *a):
            return False

    fake_sd = types.SimpleNamespace(
        query_devices=lambda *a, **kw: {"name": "Mic", "default_samplerate": 16000} if kw.get("kind") == "input" else [{"name": "Mic", "hostapi": 0, "max_input_channels": 1, "default_samplerate": 16000}],
        query_hostapis=lambda: [{"name": "Windows DirectSound"}],
        InputStream=FakeStream,
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)

    lst._running.set()
    lst._capture()

    queued = []
    while not lst._segments.empty():
        queued.append(float(lst._segments.get_nowait()[0]))
    assert queued == [2.0, 3.0, 4.0, 99.0]


def test_download_local_and_asr_trigger_reload_instead_of_skipping(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import app, downloads, prefs, vault
    from zyros.brain import local

    monkeypatch.setattr(vault, "get", lambda k: "")

    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills", llama_server=tmp_path / "llama-server.exe"))
    monkeypatch.setattr(local, "settings", replace(local.settings, data_dir=tmp_path, llama_server=tmp_path / "llama-server.exe"))
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")

    srv = tmp_path / "llama-server.exe"
    srv.write_bytes(b"MZ")
    old_gguf = tmp_path / "old.gguf"
    old_gguf.write_bytes(b"GGUF")
    new_gguf = tmp_path / "gemma-4-E4B-it-Q4_K_M.gguf"
    new_gguf.write_bytes(b"GGUF")
    prefs.save(local_model=str(old_gguf))

    monkeypatch.setattr(downloads, "download_local_model", lambda model_id, on_progress=None, cancel_event=None: new_gguf)

    z = app.Zyros(lambda ev, d: None, voice=False)
    try:
        swapped = []
        monkeypatch.setattr(z, "_swap_brain", lambda choice, old_model, restore_model=False: swapped.append((choice, old_model, restore_model)) or "Beyin: Yeni")
        res = z.download_local_model("gemma4_e4b")
        assert res["ok"] is True and swapped == [("local", old_gguf, True)]

        old_asr = tmp_path / "asr-small"
        new_asr = tmp_path / "asr-turbo"
        old_asr.mkdir()
        new_asr.mkdir()
        (old_asr / "model.bin").write_bytes(b"1")
        (new_asr / "model.bin").write_bytes(b"2")
        prefs.save(asr_model=str(old_asr))

        reloaded = []
        fake_rec = type("Rec", (), {"model_dir": old_asr, "label": "Whisper small", "device": "cpu"})()
        z.listener = type("Lst", (), {
            "recognizer": fake_rec,
            "reload_model": lambda self, p: reloaded.append(p) or "Whisper large-v3-turbo",
            "set_device": lambda self, d: None,
            "stop": lambda self: None,
        })()
        monkeypatch.setattr(downloads, "download_asr_model", lambda model_id, on_progress=None, cancel_event=None: new_asr)
        res_asr = z.download_asr_model("whisper_turbo")
        assert res_asr["ok"] is True and reloaded == [new_asr]
    finally:
        z.shutdown()


def test_zonos_status_and_uninstalled_cooldown(tmp_path, monkeypatch):
    from dataclasses import replace
    import httpx
    import time
    from zyros.voice import speech

    monkeypatch.setattr(
        speech,
        "settings",
        replace(
            speech.settings,
            zonos_server=tmp_path / "missing-srv.exe",
            zonos_cli=tmp_path / "missing-cli.exe",
            zonos_model=tmp_path / "missing.gguf",
        ),
    )
    monkeypatch.setattr(speech, "zonos_server_alive", lambda: False)
    st = speech.zonos_status()
    assert st["ready"] is False and "setup_zonos3.ps1" in st["detail"]

    spk = object.__new__(speech.Speaker)
    spk.engine = "zonos3"
    spk._zonos_warned = False
    spk._zonos_retry_after = 0.0
    spk._synthesize_piper = lambda text: (np.array([1], dtype="<i2"), 16000)

    monkeypatch.setattr(speech.httpx, "post", lambda url, json, timeout: (_ for _ in ()).throw(httpx.ConnectError("down", request=httpx.Request("POST", url))))
    before = time.monotonic()
    spk.synthesize("test")
    assert spk._zonos_retry_after - before >= speech.ZONOS_UNINSTALLED_COOLDOWN - 5.0


def test_audio_ducker_ducks_other_sessions_and_restores_safely(monkeypatch):
    import os
    import sys
    import types
    from zyros.voice import ducking

    class FakeVol:
        def __init__(self, level: float, muted: bool = False):
            self.level = level
            self.muted = muted
            self.history: list[float] = []

        def GetMute(self):
            return self.muted

        def GetMasterVolume(self):
            return self.level

        def SetMasterVolume(self, val, _ctx):
            self.level = float(val)
            self.history.append(self.level)

    own_vol = FakeVol(0.90)
    spotify_vol = FakeVol(0.80)
    muted_vol = FakeVol(0.60, muted=True)

    sessions = [
        types.SimpleNamespace(ProcessId=os.getpid(), SimpleAudioVolume=own_vol),
        types.SimpleNamespace(ProcessId=4242, SimpleAudioVolume=spotify_vol),
        types.SimpleNamespace(ProcessId=5151, SimpleAudioVolume=muted_vol),
    ]
    fake_comtypes = types.SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None)
    fake_pycaw_mod = types.SimpleNamespace(AudioUtilities=types.SimpleNamespace(GetAllSessions=lambda: sessions))
    monkeypatch.setitem(sys.modules, "comtypes", fake_comtypes)
    monkeypatch.setitem(sys.modules, "pycaw", types.SimpleNamespace(pycaw=fake_pycaw_mod))
    monkeypatch.setitem(sys.modules, "pycaw.pycaw", fake_pycaw_mod)

    ducker = ducking.AudioDucker(factor=0.25, min_volume=0.05)
    assert ducker.duck() == 1
    assert own_vol.level == 0.90 and muted_vol.level == 0.60
    assert abs(spotify_vol.level - 0.20) < 1e-6

    # İç içe ikinci duck() çağrısında tekrar kısmaz; ilk restore() geri açmaz
    assert ducker.duck() == 0
    assert ducker.restore() == 0
    assert abs(spotify_vol.level - 0.20) < 1e-6

    # Eşleşen ikinci restore() eski sesi geri yükler
    assert ducker.restore() == 1
    assert abs(spotify_vol.level - 0.80) < 1e-6

    # COM hatasında istisna fırlatmadan güvenli 0 döner
    fake_pycaw_mod.AudioUtilities.GetAllSessions = lambda: (_ for _ in ()).throw(OSError("COM hata"))
    assert ducker.duck() == 0
    assert ducker.restore(force=True) == 0


def test_wake_chime_waveform_and_safe_playback(monkeypatch):
    import sys
    import types
    from zyros.voice import speech

    for kind in ("wake", "done"):
        arr = speech.build_chime(kind)
        assert arr.dtype == np.float32 and arr.size > 100
        assert np.all(np.isfinite(arr))
        assert float(np.max(np.abs(arr))) <= 1.0

    played = []
    fake_sd = types.SimpleNamespace(play=lambda arr, samplerate=24000, blocking=False: played.append((len(arr), samplerate, blocking)))
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
    assert speech.play_chime("wake") is True
    assert played and played[0][1] == 24000 and played[0][2] is False

    fake_sd.play = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("ses cihazı yok"))
    assert speech.play_chime("wake") is False


def test_fastpath_router_matches_clear_commands_and_skips_ambiguous(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import app, fastpath
    from zyros.tools.registry import Registry, Tool, schema

    assert fastpath.match_command("Saat kaç?")[0] == "get_datetime"
    assert fastpath.match_command("Sesi yüzde 35 yap")[1] == {"percent": 35}
    assert fastpath.match_command("Sonraki şarkı")[1] == {"action": "sonraki"}
    assert fastpath.match_command("Ekranı kilitle")[0] == "lock_screen"
    assert fastpath.match_command("Spotify'da Linkin Park Numb aç")[1] == {"query": "Linkin Park Numb"}
    assert fastpath.match_command("Linkin Park'tan Numb şarkısını aç")[1] == {"query": "Linkin Park Numb"}
    assert fastpath.match_command("5 dakika sonra çay demle hatırlat")[1] == {
        "action": "set",
        "message": "çay demle",
        "minutes": 5,
        "seconds": 0,
    }
    assert fastpath.match_command("Saat kaç ve hava nasıl?") is None
    assert fastpath.match_command("Elmalı tart tarifi ver") is None

    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    events = []
    z = app.Zyros(lambda ev, d: events.append((ev, d)), voice=False)
    try:
        z.registry = Registry()
        z.registry.add(Tool("get_datetime", "tarih", schema({}), lambda: "14.12.2026 11:30, Pazartesi"))
        brain_calls = []

        class SpyBrain:
            label = "Spy"

            def respond(self, text, emit):
                brain_calls.append(text)
                return "LLM yanıtı"

            def reset(self):
                pass

        z.brain = SpyBrain()
        z.busy.acquire()
        z._run("Saat kaç?")
        assert brain_calls == []
        assert any(ev == "reply" and "14.12.2026 11:30, Pazartesi" in d["text"] for ev, d in events)

        z.busy.acquire()
        z._run("Elmalı tart tarifi ver")
        assert len(brain_calls) == 1
    finally:
        z.shutdown()


def test_web_search_multi_fallback_and_wikipedia(monkeypatch):
    import sys
    import types
    import httpx
    from zyros.tools import system

    calls = []

    monkeypatch.setattr(system.web, "rss_search", lambda *a: [])

    class FakeDDGS:
        def __init__(self, **kw):
            pass

        def text(self, query, **kw):
            calls.append(kw)
            if kw.get("region") == "tr-tr":
                raise RuntimeError("tr-tr geçici hata")
            if kw.get("region") == "wt-wt" and kw.get("backend") == "brave":
                return [{"title": "Elmalı Tart", "href": "https://ornek.com/tart", "body": "Tarif"}]
            return []

    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=FakeDDGS))
    res = system.web_search("elmalı tart tarifi")
    assert len(calls) == 2 and res == [{"title": "Elmalı Tart", "url": "https://ornek.com/tart", "snippet": "Tarif"}]

    class EmptyDDGS(FakeDDGS):
        def text(self, query, **kw):
            return []

    monkeypatch.setitem(sys.modules, "ddgs", types.SimpleNamespace(DDGS=EmptyDDGS))
    monkeypatch.setattr(
        system.httpx,
        "get",
        lambda url, params, timeout, headers, **kw: httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"query": {"search": [{"title": "Elmalı turta", "snippet": "<span>Elma</span> ve hamur tatlısı"}]}},
        ),
    )
    wiki_res = system.web_search("elmalı tart tarifi")
    assert wiki_res == [{
        "title": "Elmalı turta",
        "url": "https://tr.wikipedia.org/wiki/Elmal%C4%B1_turta",
        "snippet": "Elma ve hamur tatlısı",
    }]


def test_updater_semver_asset_selection_sha256_and_download(tmp_path, monkeypatch):
    import hashlib
    from dataclasses import replace
    from pathlib import Path
    from zyros import downloads, updater

    assert updater.parse_version("v1.2.3") == (1, 2, 3)
    assert updater.is_newer("v1.1.0", "1.0.0") is True
    assert updater.is_newer("v1.0.0", "1.0.0") is False
    assert updater.is_newer("v0.9.9", "1.0.0") is False

    assets = [
        {"name": "Zyros-1.1.0-win-x64.zip", "browser_download_url": "https://ex/Zyros.zip", "size": 100},
        {"name": "ZyrosSetup-1.1.0.exe", "browser_download_url": "https://ex/ZyrosSetup.exe", "size": 200},
        {"name": "SHA256SUMS.txt", "browser_download_url": "https://ex/SHA256SUMS.txt", "size": 10},
    ]
    assert updater.select_release_asset(assets, prefer_installer=True)["name"] == "ZyrosSetup-1.1.0.exe"
    assert updater.select_release_asset(assets, prefer_installer=False)["name"] == "Zyros-1.1.0-win-x64.zip"
    assert updater.find_sha256_asset(assets)["name"] == "SHA256SUMS.txt"

    payload = b"MZ" + b"\x90" * 64
    good_hex = hashlib.sha256(payload).hexdigest()

    class FakeResp:
        def __init__(self, content=b"", text="", status_code=200):
            self.status_code = status_code
            self._content = content
            self.text = text
            self.headers = {"content-length": str(len(content))}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError("http error")

        def iter_bytes(self, chunk_size=65536):
            yield self._content

    class FakeClient:
        def __init__(self, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            return FakeResp(text=f"{good_hex} *ZyrosSetup-1.1.0.exe\n")

        def stream(self, method, url, headers=None):
            return FakeResp(content=payload)

    monkeypatch.setattr(updater.httpx, "get", lambda *a, **kw: type("R", (), {
        "status_code": 200,
        "raise_for_status": lambda self: None,
        "json": lambda self: {"tag_name": "v1.1.0", "body": "Yeni özellikler", "html_url": "https://ex/rel", "assets": assets},
    })())
    info = updater.check_for_update("1.0.0")
    assert info["available"] is True and info["latest"] == "1.1.0" and info["asset_name"] == "ZyrosSetup-1.1.0.exe"

    monkeypatch.setattr(updater, "settings", replace(updater.settings, data_dir=tmp_path))
    monkeypatch.setattr(updater.httpx, "Client", FakeClient)
    pkg = updater.download_update(info)
    assert pkg.is_file() and pkg.read_bytes() == payload

    # Yanlış SHA-256 reddedilmeli
    FakeClient.get = lambda self, url: FakeResp(text=("0" * 64) + " *ZyrosSetup-1.1.0.exe\n")
    pkg.unlink()
    with pytest.raises(ValueError):
        updater.download_update(info)


def test_setup_deps_status_and_needs_setup(tmp_path, monkeypatch):
    from dataclasses import replace
    from zyros import __main__ as zyros_main
    from zyros import app, prefs, setup_deps, vault
    from zyros.brain import local
    from zyros.voice import speech

    missing = tmp_path / "missing"
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    monkeypatch.setattr(vault, "get", lambda k: "")
    monkeypatch.setattr(setup_deps, "is_webview2_installed", lambda: True)
    monkeypatch.setattr(setup_deps, "is_vcredist_installed", lambda: True)
    monkeypatch.setattr(local, "settings", replace(local.settings, data_dir=tmp_path, llama_server=missing / "llama-server.exe", llama_model=missing / "m.gguf", model_dirs=()))
    monkeypatch.setattr(speech, "settings", replace(speech.settings, data_dir=tmp_path, asr_dir=missing / "asr", tts_dir=missing / "tts", tts_voice=missing / "v.onnx"))

    deps = setup_deps.dependency_status()
    ids = [d["id"] for d in deps]
    from zyros import language
    voice = "lessac" if language.ENGLISH else "fahrettin"
    assert ids == ["webview2", "vcredist", "llama_server", "gemma4_e4b", "whisper_small", voice]
    assert setup_deps.needs_setup(deps) is True

    prefs.save(setup_completed=True)
    assert setup_deps.needs_setup(deps) is False

    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    z = app.Zyros(lambda ev, d: None, voice=False)
    try:
        api = zyros_main.HudApi()
        api._zyros = z
        assert len(api.dependency_status()) == 6
        assert api.complete_setup()["ok"] is True
        monkeypatch.setattr("zyros.updater.check_for_update", lambda: {"available": False, "current": "1.0.0", "latest": "1.0.0"})
        assert api.check_updates()["available"] is False
    finally:
        z.shutdown()


def test_frozen_mode_paths_and_skill_runner_dispatch(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    from zyros import skills, tray

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Zyros.exe"))
    assert tray.autostart_command() == f'"{tmp_path / "Zyros.exe"}"'

    seen_cmds = []

    def fake_run(cmd, **kw):
        seen_cmds.append(cmd)
        return type("P", (), {"stdout": f"\n{skills.MARKER}" + '{"ok": true, "result": "tamam"}\n', "stderr": ""})()

    monkeypatch.setattr(skills.subprocess, "run", fake_run)
    ok, out = skills.run_skill_file(tmp_path / "skill.py", {"a": 1})
    assert ok is True and out == "tamam"
    assert seen_cmds[0][:3] == [str(tmp_path / "Zyros.exe"), "--run-skill", str(tmp_path / "skill.py")]


def test_set_brain_clears_unconfigured_state_handles_live_diff_and_safe_rollback(tmp_path, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    from zyros import app, prefs, vault
    from zyros.brain import local
    from zyros.brain.base import UnconfiguredBrain

    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    monkeypatch.setattr(vault, "get", lambda k: "")
    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    monkeypatch.setattr(local, "settings", replace(local.settings, data_dir=tmp_path, llama_kv_type="auto", llama_ctx=16384))

    m1 = tmp_path / "m1.gguf"
    m2 = tmp_path / "m2.gguf"
    mm = tmp_path / "mmproj-m1.gguf"
    m1.write_bytes(b"GGUF")
    m2.write_bytes(b"GGUF")
    mm.write_bytes(b"MM")
    prefs.save(local_model=str(m2), brain="local")

    # mmproj boyutu VRAM sınır hesabına eklenmeli
    small_model = SimpleNamespace(stat=lambda: SimpleNamespace(st_size=int(4.5 * 1024 ** 3)))
    small_mmproj = SimpleNamespace(stat=lambda: SimpleNamespace(st_size=int(0.6 * 1024 ** 3)))
    assert local.choose_kv_and_ctx(small_model, 8.0) == ("q8_0", 16384)
    assert local.choose_kv_and_ctx(small_model, 8.0, mmproj=small_mmproj) == ("q4_0", 12288)

    events = []
    z = app.Zyros(lambda ev, d: events.append((ev, d)), voice=False)
    try:
        z.brain = UnconfiguredBrain(z.registry, z.memory.prompt_block, z.confirm, "başlatılamadı")
        z.brain_choice = "local"

        # 1) UnconfiguredBrain -> başarısız yerel kurulumda ikinci geri dönüş çökmesi olmamalı
        build_calls = []

        def fail_build(r, m, c, choice):
            build_calls.append(choice)
            raise RuntimeError("sunucu hatası")

        monkeypatch.setattr(app, "build_brain", fail_build)
        err = z.set_brain("local", local_model=str(m1))
        assert "sunucu hatası" in err and build_calls == ["local"]

        # 2) UnconfiguredBrain -> başarılı geçiş state('idle', 'Hazır...') ve configured=True yaymalı
        class LiveLocal:
            def __init__(self, path):
                self.model_path = path
                self.label = f"Yerel ({path.stem})"

            def close(self):
                pass

        monkeypatch.setattr(app, "build_brain", lambda r, m, c, ch: LiveLocal(local.current_model()))
        monkeypatch.setattr(local, "server_alive", lambda: True)
        events.clear()
        ok_msg = z.set_brain("local", local_model=str(m2))
        assert "Yerel (m2)" in ok_msg
        assert ("brain", {"label": "Yerel (m2)", "kind": "local", "configured": True}) in events
        assert ("state", {"state": "idle", "text": "Hazır. Yerel (m2)"}) in events

        # 3) prefs.json zaten m1 gösterse bile canlı model m2 ise veya sunucu kapalıysa _swap_brain tetiklenmeli
        prefs.save(local_model=str(m1))
        ok_msg2 = z.set_brain("local", local_model=str(m1))
        assert "Yerel (m1)" in ok_msg2 and z.brain.model_path == m1
    finally:
        z.shutdown()


def test_other_media_peak_and_media_monitor(monkeypatch):
    import os
    import sys
    import types
    from zyros.voice import ducking

    class FakeVol:
        def __init__(self, level: float, muted: bool = False):
            self._level = level
            self._muted = muted

        def GetMute(self):
            return self._muted

        def GetMasterVolume(self):
            return self._level

    class FakeMeter:
        def __init__(self, peak: float):
            self._peak = peak

        def GetPeakValue(self):
            return self._peak

    class FakeCtl:
        def __init__(self, peak: float):
            self._peak = peak

        def QueryInterface(self, _iface):
            return FakeMeter(self._peak)

    meter_iface = object()
    sessions = [
        # Kendi PID'miz atlanmalı
        types.SimpleNamespace(ProcessId=os.getpid(), State=1, SimpleAudioVolume=FakeVol(1.0), _ctl=FakeCtl(0.9)),
        # Pasif oturum (State=0) atlanmalı
        types.SimpleNamespace(ProcessId=2001, State=0, SimpleAudioVolume=FakeVol(1.0), _ctl=FakeCtl(0.8)),
        # Sessize alınmış oturum atlanmalı
        types.SimpleNamespace(ProcessId=2002, State=1, SimpleAudioVolume=FakeVol(1.0, muted=True), _ctl=FakeCtl(0.7)),
        # Sıfıra yakın ses düzeyi atlanmalı
        types.SimpleNamespace(ProcessId=2003, State=1, SimpleAudioVolume=FakeVol(0.005), _ctl=FakeCtl(0.6)),
        # Etkin Spotify oturumu dikkate alınmalı
        types.SimpleNamespace(ProcessId=2004, State=1, SimpleAudioVolume=FakeVol(0.75), _ctl=FakeCtl(0.32)),
    ]
    fake_comtypes = types.SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None)
    fake_pycaw_mod = types.SimpleNamespace(
        AudioUtilities=types.SimpleNamespace(GetAllSessions=lambda: sessions),
        IAudioMeterInformation=meter_iface,
    )
    monkeypatch.setitem(sys.modules, "comtypes", fake_comtypes)
    monkeypatch.setitem(sys.modules, "pycaw", types.SimpleNamespace(pycaw=fake_pycaw_mod))
    monkeypatch.setitem(sys.modules, "pycaw.pycaw", fake_pycaw_mod)

    assert abs(ducking.other_media_peak() - 0.32) < 1e-6

    # COM hatasında güvenli 0.0 döndürmeli
    fake_pycaw_mod.AudioUtilities.GetAllSessions = lambda: (_ for _ in ()).throw(OSError("COM hata"))
    assert ducking.other_media_peak() == 0.0

    # Histerezis testi: tepe düşünce hold_seconds dolana kadar True kalmalı, yalnızca geçişte on_change tetiklenmeli
    peaks = iter([0.0, 0.25, 0.0, 0.0, 0.0])
    changes = []
    mon = ducking.MediaMonitor(
        peak_threshold=0.02,
        hold_seconds=1.5,
        on_change=changes.append,
        probe=lambda: next(peaks),
    )
    assert mon.poll_once(now=10.0) is False
    assert mon.poll_once(now=11.0) is True
    assert mon.poll_once(now=11.8) is True   # tutma süresi (0.8s < 1.5s) içinde
    assert mon.poll_once(now=12.4) is True   # 1.4s < 1.5s içinde
    assert mon.poll_once(now=12.6) is False  # 1.6s >= 1.5s -> kapandı
    assert changes == [True, False]


def test_silero_stream_vad_and_segmenter_music_rejection():
    from zyros.voice.listener import END_SILENCE_FRAMES, FRAME, Segmenter, SileroStreamVAD

    vad = SileroStreamVAD.try_load()
    assert vad is not None

    seg = Segmenter(vad=vad)
    rng = np.random.default_rng(7)
    t = np.arange(FRAME, dtype=np.float32) / 16000.0
    chord = (
        0.15 * np.sin(2 * np.pi * 261.6 * t)
        + 0.15 * np.sin(2 * np.pi * 329.6 * t)
        + 0.15 * np.sin(2 * np.pi * 392.0 * t)
        + 0.10 * np.sin(2 * np.pi * 65.4 * t)
    ).astype(np.float32)
    initial_noise = seg.noise

    for frame in [np.zeros(FRAME, np.float32)] * 10 + [chord] * 50 + [rng.normal(0, 0.04, FRAME).astype(np.float32)] * 30:
        assert seg.feed(frame) is None
    assert seg.noise > initial_noise * 2

    # Konuşma olasılığı veren sahte VAD ile parça üretimi, is_awake ve reset doğrulaması
    class StubVAD:
        def __init__(self):
            self.prob = 0.0
            self.resets = 0

        def __call__(self, _frame):
            return self.prob

        def reset(self):
            self.resets += 1

    stub = StubVAD()
    awake_flag = False
    seg2 = Segmenter(vad=stub, vad_threshold=0.55, is_awake=lambda: awake_flag)
    speech_frame = np.full(FRAME, 0.20, dtype=np.float32)
    silence_frame = np.zeros(FRAME, dtype=np.float32)

    # Uyanık değilken 0.48 olasılık başlamamalı; uyanıkken (threshold - 0.10 = 0.45) başlamalı
    stub.prob = 0.48
    for _ in range(8):
        assert seg2.feed(speech_frame) is None
    assert not seg2.active

    awake_flag = True
    for _ in range(8):
        assert seg2.feed(speech_frame) is None
    assert seg2.active

    stub.prob = 0.05
    emitted = []
    for _ in range(END_SILENCE_FRAMES + 2):
        out = seg2.feed(silence_frame)
        if out is not None:
            emitted.append(out)
    assert len(emitted) == 1

    seg2.reset()
    assert stub.resets == 1


def test_zyros_media_auto_pause_wake_override_and_quiet_standby(tmp_path, monkeypatch):
    import time
    from dataclasses import replace
    from zyros import app, prefs

    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))

    events = []
    z = app.Zyros(lambda ev, d: events.append((ev, d)), voice=False)
    try:
        class FakeMon:
            def __init__(self, playing: bool):
                self._playing = playing

            def is_playing(self):
                return self._playing

            def stop(self):
                pass

        z.media_monitor = FakeMon(True)
        z.pause_on_media = True

        # Boştayken medya çalıyorsa mikrofon susturulmalı; uyanınca (Ctrl+Alt+Z / wake) açılmalı
        assert z._is_listener_muted() is True
        z.awake_until = time.monotonic() + 10.0
        assert z._is_listener_muted() is False
        z.awake_until = 0.0
        z._confirm_pending = True
        assert z._is_listener_muted() is False
        z._confirm_pending = False

        # Bekleme (idle) modunda listening/transcribing dikte dalgaları HUD'a gönderilmemeli
        events.clear()
        z._on_listener_event({"phase": "listening"})
        z._on_listener_event({"phase": "transcribing"})
        assert events == []

        z.awake_until = time.monotonic() + 10.0
        z._on_listener_event({"phase": "listening"})
        z._on_listener_event({"phase": "transcribing"})
        assert events == [("dictation", {"phase": "listening"}), ("dictation", {"phase": "transcribing"})]

        # set_asr yeni tercihleri kalıcı olarak kaydetmeli ve Listener'a aktarmalı
        vad_calls = []

        class FakeLst:
            vad_active = True
            recognizer = type("R", (), {"label": "Whisper small", "device": "cpu", "model_dir": tmp_path})()

            def set_smart_vad(self, enabled):
                vad_calls.append(enabled)

            def stop(self):
                pass

        z.listener = FakeLst()
        events.clear()
        msg = z.set_asr(pause_on_media=False, smart_vad=False)
        assert "Medya duraklatma: Kapalı" in msg and "Silero VAD: Kapalı" in msg
        assert prefs.load()["pause_on_media"] is False
        assert prefs.load()["smart_vad"] is False
        assert vad_calls == [False]
        assert z._is_listener_muted() is False
        assert any(ev == "mic_state" and d["media_paused"] is False for ev, d in events)
    finally:
        z.shutdown()


def test_cross_machine_mic_stereo_fallback_low_gain_and_cuda_recovery(tmp_path, monkeypatch):
    import sys
    import types
    from dataclasses import replace
    from zyros import app, prefs
    from zyros.voice import listener, speech

    # 1. Stereo (channels=2) & blocksize=0 fallback + aktif kanal mono birleştirme + 48kHz -> 16kHz FIFO
    opened_cfgs = []

    class StereoOnlyStream:
        def __init__(self, device=None, samplerate=48000, channels=1, dtype="float32", blocksize=0, callback=None):
            opened_cfgs.append((device, samplerate, channels, blocksize))
            if channels == 1 or blocksize != 0:
                raise OSError("Invalid number of channels / blocksize")
            self.callback = callback

        def __enter__(self):
            # Sağ kanal sessiz, sol kanal 48kHz @ 1440 örnek (= 30ms @ 16kHz) -> 480 örnek üretmeli
            stereo = np.zeros((1440, 2), dtype=np.float32)
            stereo[:, 0] = 0.04
            self.callback(stereo, 1440, None, None)
            return self

        def __exit__(self, *args):
            return False

    fake_apis = [
        {"name": "Windows DirectSound"},
        {"name": "Windows WASAPI"},
    ]
    fake_devices = [
        {"name": "Stereo Mix (Realtek)", "hostapi": 0, "max_input_channels": 2, "default_samplerate": 48000.0},
        {"name": "Mikrofon Dizisi (Intel SST)", "hostapi": 0, "max_input_channels": 2, "default_samplerate": 48000.0},
        {"name": "Mikrofon Dizisi (Intel SST)", "hostapi": 1, "max_input_channels": 2, "default_samplerate": 48000.0},
    ]

    def fake_qdev(*a, **kw):
        if kw.get("kind") == "input":
            return fake_devices[1]
        if a and isinstance(a[0], int):
            return fake_devices[a[0]]
        return fake_devices

    fake_sd = types.SimpleNamespace(
        query_devices=fake_qdev,
        query_hostapis=lambda: fake_apis,
        InputStream=StereoOnlyStream,
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)

    # Varsayılan mikrofonun DirectSound ve WASAPI sürücüleri Stereo Mix'ten önce gelmeli
    cands = listener.resolve_mic_candidates("")
    assert cands[0][0] is None
    assert [c[0] for c in cands[1:3]] == [1, 2]
    assert cands[-1][0] == 0  # Stereo Mix en sonda

    got_frames = []
    stream, act_sr = listener._open_input_stream(fake_sd, 2, 48000, lambda ind, *_: got_frames.append(listener._mixdown_mono(ind)))
    with stream:
        pass
    assert act_sr == 48000
    assert (2, 48000, 2, 0) in opened_cfgs
    res = listener.resample_chunk_to_16k(got_frames[0], act_sr)
    assert res.shape == (listener.FRAME,) and float(np.mean(res)) > 0.03

    # 2. Düşük kazançlı laptop mikrofonu (peak ~0.012, rms ~0.0085) Segmenter + prepare_audio kapısından geçmeli
    seg = listener.Segmenter(vad=None)
    low_voice = (np.sin(np.linspace(0, 8 * np.pi, listener.FRAME, dtype=np.float32)) * 0.012).astype(np.float32)
    silence = np.zeros(listener.FRAME, dtype=np.float32)
    emitted = [seg.feed(f) for f in [silence] * 10 + [low_voice] * 25 + [silence] * 35]
    segs = [s for s in emitted if s is not None]
    assert len(segs) == 1
    assert speech.prepare_audio(segs[0]).size > 0

    # 3. Recognizer.transcribe CUDA çalışma zamanı hatasında otomatik CPU'ya düşüp devam etmeli
    class BrokenCudaModel:
        def transcribe(self, *a, **kw):
            raise RuntimeError("Library cublas64_12.dll is not found")

    class GoodCpuModel:
        def transcribe(self, *a, **kw):
            return [type("Seg", (), {"text": "Zyros merhaba", "no_speech_prob": 0.05, "avg_logprob": -0.2, "compression_ratio": 1.1})()], None

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=lambda *a, **kw: GoodCpuModel()))
    rec = object.__new__(speech.Recognizer)
    rec._lock = __import__("threading").Lock()
    rec.model_dir = tmp_path
    rec.device = "cuda"
    rec.model = BrokenCudaModel()
    assert rec.transcribe(np.sin(np.linspace(0, 12 * np.pi, 3200, dtype=np.float32)) * 0.1) == "Zyros merhaba"
    assert rec.device == "cpu"

    # 4. set_asr listener yokken yeni Listener + MediaMonitor başlatmalı ve mic_error HUD'a loglanmalı
    monkeypatch.setattr(prefs, "PATH", tmp_path / "prefs.json")
    monkeypatch.setattr(app, "settings", replace(app.settings, data_dir=tmp_path, skills_dir=tmp_path / "skills"))
    asr_dir = tmp_path / "asr"
    asr_dir.mkdir()
    (asr_dir / "model.bin").write_bytes(b"ok")
    events = []
    z = app.Zyros(lambda ev, d: events.append((ev, d)), voice=False)
    try:
        z.voice_enabled = True
        started = []
        monkeypatch.setattr(listener, "Listener", lambda *a, **kw: types.SimpleNamespace(
            recognizer=types.SimpleNamespace(label="Whisper small", device="cpu", model_dir=asr_dir),
            start=lambda: started.append(1),
            stop=lambda: None,
            reload_model=lambda p: "Whisper small",
            set_device=lambda d: None,
            set_smart_vad=lambda v: None,
            active_mic="Mikrofon",
            mic_error="",
            vad_active=True,
        ))
        monkeypatch.setattr(app, "MediaMonitor", lambda on_change=None: types.SimpleNamespace(
            start=lambda: started.append(2), stop=lambda: None, is_playing=lambda: False
        ))
        out = z.set_asr(model_dir=str(asr_dir))
        assert "Whisper small" in out and started == [1, 2]
        assert z.asr_info()["active_mic"] == "Mikrofon"
        z._on_listener_event({"phase": "mic_error", "message": "Mikrofon izni kapalı"})
        assert ("log", {"text": "Mikrofon izni kapalı"}) in events
    finally:
        z.shutdown()

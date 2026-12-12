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


def test_risky_tool_runs_with_approval() -> None:
    questions = []
    reg = _registry_with(Tool("sil", "", schema({"p": {"type": "string"}}), lambda p: "silindi",
                              risks=frozenset({"delete"})))
    out = reg.execute("sil", {"p": "x"}, confirm=lambda q: questions.append(q) or True)
    assert out == "silindi" and "silme" in questions[0]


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


@pytest.mark.parametrize("text", ["Bugün hava çok güzel", "Yarın toplantı var", "sıradan bir cümle zyros"])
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
    import ddgs
    from ddgs.exceptions import DDGSException
    from zyros.tools import system

    class FakeDDGS:
        def text(self, *args, **kwargs):
            raise DDGSException("No results found.")

    monkeypatch.setattr(ddgs, "DDGS", FakeDDGS)
    out = system.web_search("olmayan sorgu")
    assert isinstance(out, str) and "bulunamadı" in out

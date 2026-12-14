"""Tüm 10 yeni gelişmiş özellik için kapsamlı çevrimdışı testler."""
from __future__ import annotations

import base64
import io
import json
import sys
import threading
import time
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image

from zyros import safety
from zyros.attachments import brain_supports_vision, prepare_attachments
from zyros.brain.claude import ClaudeBrain
from zyros.brain.gemini import GeminiBrain
from zyros.brain.local import LocalBrain
from zyros.config import ROOT
from zyros.mcp_client import McpManager
from zyros.memory import Memory, extract_auto_facts
from zyros.tools.registry import Registry
from zyros.voice import listener
from zyros.watchers import WatcherManager


class _IdCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for k, v in attrs:
            if k == "id" and v:
                self.ids.append(v)


def test_hud_index_has_no_duplicate_ids():
    html = (ROOT / "zyros" / "hud" / "index.html").read_text(encoding="utf-8")
    parser = _IdCollector()
    parser.feed(html)
    seen: set[str] = set()
    dups: list[str] = []
    for item in parser.ids:
        if item in seen:
            dups.append(item)
        seen.add(item)
    assert not dups, f"Yinelenen HTML ID'leri bulundu: {dups}"
    assert html.count('id="update-banner"') == 1


def test_smart_memory_2_categories_upsert_fts_and_sessions(tmp_path: Path):
    mem = Memory(tmp_path / "zyros.db")
    try:
        # Otomatik bilgi çıkarımı soru cümlelerini yok saymalı
        assert extract_auto_facts("Benim adım ne?") == []
        extracted = extract_auto_facts("Benim adım Ahmet ve İzmir'de yaşıyorum.")
        assert len(extracted) == 2

        # Slot tekilleştirme: aynı slot güncellendiğinde eski kayıt yerine geçer
        mem.remember("Kullanıcı Ankara şehrinde yaşıyor.", category="konum", key="sehir")
        mem.remember("Kullanıcı İstanbul şehrinde yaşıyor.", category="konum", key="sehir")
        detailed = mem.facts_detailed(category="konum")
        assert len(detailed) == 1
        assert "İstanbul" in detailed[0]["text"]

        # FTS5 / LIKE arama
        mem.remember("Python ve Rust projelerini severim.", category="tercih")
        hits = mem.search("Python")
        assert any("Python" in t for _, t in hits)

        # Çoklu oturum izolasyonu
        mem.log("user", "İlk oturum mesajı")
        s2 = mem.create_session("Kod İnceleme")
        assert mem.current_session_id == s2["id"]
        assert mem.recent_log() == []
        mem.log("user", "İkinci oturumda hata ayıkla")
        assert len(mem.recent_log()) == 1

        # Geçmişte arama ve oturum değiştirme
        msg_hits = mem.search_messages("hata ayıkla")
        assert len(msg_hits) == 1 and msg_hits[0]["session_id"] == s2["id"]

        switched = mem.switch_session(1)
        assert switched["id"] == 1
        assert any("İlk oturum" in m["text"] for m in switched["messages"])

        assert mem.rename_session(s2["id"], "Yeni Başlık") is True
        res = mem.delete_session(s2["id"])
        assert all(s["id"] != s2["id"] for s in res["sessions"])
    finally:
        mem.close()


def test_attachments_images_vision_ocr_and_documents(tmp_path: Path, monkeypatch):
    # Görsel oluştur
    img = Image.new("RGB", (64, 64), color=(240, 200, 90))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    img_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    # Vision destekli beyin -> images_b64 dolar
    prep_vis = prepare_attachments([{"name": "ekran.png", "data_b64": f"data:image/png;base64,{img_b64}", "mime": "image/png"}], supports_vision=True)
    assert len(prep_vis.images_b64) == 1
    assert prep_vis.text_block == ""

    # Vision desteksiz beyin -> OCR yedeği
    from zyros import ocr
    monkeypatch.setattr(ocr, "recognize_image", lambda *_a, **_kw: [SimpleNamespace(text="Örnek Fatura 125 TL")])
    prep_novis = prepare_attachments([{"name": "ekran.png", "data_b64": img_b64, "mime": "image/png"}], supports_vision=False)
    assert prep_novis.images_b64 == []
    assert "Örnek Fatura 125 TL" in prep_novis.text_block

    # DOCX + TXT dosya okuma
    docx_path = tmp_path / "not.docx"
    with zipfile.ZipFile(docx_path, "w") as zf:
        zf.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Merhaba DOCX</w:t></w:r></w:p></w:body></w:document>')
    txt_path = tmp_path / "kod.py"
    txt_path.write_text("print('merhaba zyros')\n", encoding="utf-8")
    xlsx_path = tmp_path / "tablo.xlsx"
    with zipfile.ZipFile(xlsx_path, "w") as zf:
        zf.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row><c t="inlineStr"><is><t>Fatura</t></is></c><c><v>125</v></c></row></sheetData></worksheet>')

    prep_docs = prepare_attachments([
        {"name": "not.docx", "path": str(docx_path)},
        {"name": "kod.py", "path": str(txt_path)},
        {"name": "tablo.xlsx", "path": str(xlsx_path)},
    ], supports_vision=False)
    assert "Merhaba DOCX" in prep_docs.text_block
    assert "print('merhaba zyros')" in prep_docs.text_block
    assert "Fatura | 125" in prep_docs.text_block

    # Beyin vision desteği kontrolü & multimodal payload
    lb_no_mm = object.__new__(LocalBrain)
    lb_no_mm.mmproj = None
    assert brain_supports_vision(lb_no_mm) is False
    lb_mm = object.__new__(LocalBrain)
    lb_mm.mmproj = Path("mmproj.gguf")
    assert brain_supports_vision(lb_mm) is True
    gb = object.__new__(GeminiBrain)
    assert brain_supports_vision(gb) is True
    cb = object.__new__(ClaudeBrain)
    assert brain_supports_vision(cb) is True

    # LocalBrain.respond(..., images=[...]) kullanıcı mesajını image_url listesi yapmalı
    lb_mm.registry = Registry()
    lb_mm.facts = lambda: ""
    lb_mm.confirm = safety.deny_all
    lb_mm.messages = []
    lb_mm.model = "test"
    lb_mm._call = lambda: {"content": "Görseli inceledim."}
    out = lb_mm.respond("Bunu yorumla", lambda _e, _d: None, images=[img_b64])
    assert out == "Görseli inceledim."
    assert isinstance(lb_mm.messages[0]["content"], list)
    assert lb_mm.messages[0]["content"][1]["type"] == "image_url"


def test_mic_diagnostic_and_barge_in(monkeypatch):
    # sahte sounddevice ile 16 kHz sinüs dalgası simüle et
    class _FakeStream:
        def __init__(self, cb, sr):
            self.cb = cb
            self.sr = sr

        def __enter__(self):
            t = np.linspace(0, 0.1, 1600, dtype=np.float32)
            self.cb((0.25 * np.sin(2 * np.pi * 440 * t)).reshape(-1, 1), 1600, None, None)
            return self

        def __exit__(self, *args):
            return False

    fake_sd = SimpleNamespace(
        query_devices=lambda *a, **kw: [{"name": "Test Mic", "max_input_channels": 1, "hostapi": 0, "default_samplerate": 16000}] if not kw else {"name": "Test Mic", "default_samplerate": 16000},
        query_hostapis=lambda: [{"name": "Windows DirectSound"}],
        InputStream=lambda **kw: _FakeStream(kw["callback"], kw["samplerate"]),
        play=lambda *a, **kw: None,
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
    monkeypatch.setattr(listener, "is_mic_privacy_blocked", lambda: False)
    monkeypatch.setattr(listener.SileroStreamVAD, "try_load", classmethod(lambda cls: None))

    fake_rec = SimpleNamespace(transcribe=lambda _samples: "deneme bir iki")
    diag = listener.run_mic_diagnostic(device_name="Test Mic", duration=0.2, recognizer=fake_rec, playback=True)
    assert diag["ok"] is True
    assert diag["status"] == "ok"
    assert diag["transcript"] == "deneme bir iki"
    assert diag["peak"] > 0.1

    # Barge-in testi: speaker konuşurken dur veya uyandırma kelimesiyle kesme
    from zyros.app import Zyros
    events: list[tuple[str, dict]] = []
    z = Zyros(lambda e, d: events.append((e, d)), voice=False)
    try:
        z.barge_in = True
        stopped_flag = {"stopped": False}
        z.speaker = SimpleNamespace(
            speaking=threading.Event(),
            stop=lambda: (stopped_flag.__setitem__("stopped", True), z.speaker.speaking.clear()),
        )
        z.speaker.speaking.set()
        assert z._is_listener_muted() is False
        z.on_heard("dur")
        assert stopped_flag["stopped"] is True
        z.speaker.speaking.set()
        z.on_heard("Zyros")
        assert z.awake_until > time.monotonic()
    finally:
        z.shutdown()


def test_session_changes_wait_for_active_turn(tmp_path: Path):
    from zyros.app import Zyros

    app = object.__new__(Zyros)
    app.memory = Memory(tmp_path / "zyros.db")
    app.busy = threading.Lock()
    app._queue_lock = threading.Lock()
    app.brain = None
    events = []
    app.ui = lambda name, data: events.append((name, data))
    try:
        app.memory.log("user", "İlk oturum")
        with app.busy:
            assert "error" in app.session_new()
            assert "error" in app.session_switch(1)
            assert "error" in app.session_delete(1)
        assert events == []
        assert app.memory.current_session_id == 1
        assert app.memory.recent_log(1)[0][1] == "İlk oturum"

        created = app.session_new()
        assert created["id"] != 1
        assert ("history", {"messages": [], "replace": True}) in events
        app.session_switch(1)
        assert app.memory.recent_log(1)[0][1] == "İlk oturum"
    finally:
        app.memory.close()


def test_selection_capture_restores_clipboard(monkeypatch):
    from zyros import selection
    clip_state = {"val": "Eski Pano İçeriği"}

    monkeypatch.setattr(selection, "_paste_clipboard", lambda: clip_state["val"])
    monkeypatch.setattr(selection, "_copy_clipboard", lambda txt: clip_state.__setitem__("val", txt))
    monkeypatch.setattr(selection, "_send_hotkey", lambda combo: clip_state.__setitem__("val", "Seçilmiş Metin") if combo == "ctrl+c" else None)

    res = selection.capture_selection()
    assert res["ok"] is True
    assert res["text"] == "Seçilmiş Metin"
    assert clip_state["val"] == "Eski Pano İçeriği"


def test_watchers_folder_system_price_and_briefing(tmp_path: Path):
    triggered: list[tuple[str, str]] = []
    watch_dir = tmp_path / "downloads"
    watch_dir.mkdir()
    (watch_dir / "eski.txt").write_text("old", encoding="utf-8")

    wm = WatcherManager(
        tmp_path,
        on_trigger=lambda t, m: triggered.append((t, m)),
        price_fetcher=lambda sym: 42.5 if sym == "USD" else None,
        metrics_provider=lambda: {"cpu": 95.0, "ram": 40.0, "battery_low": 15.0, "disk_high": 50.0, "gpu_temp": 60.0},
    )
    wm.add_rule("folder_watch", folder=str(watch_dir), ext=".pdf", auto_sort=True)
    wm.add_rule("system_threshold", metric="cpu", threshold=90, cooldown_min=15)
    wm.add_rule("price_alert", symbol="USD", direction="above", target=40.0, cooldown_min=60)
    wm.add_rule("morning_briefing")

    # İlk tarama: folder baz alır, diğer 3'ü tetikler
    t0 = 1_700_000_000.0
    hits1 = wm.check_once(now=t0)
    kinds1 = {h["kind"] for h in hits1}
    assert {"system_threshold", "price_alert", "morning_briefing"} <= kinds1

    # Yeni PDF dosyası gelince folder_watch tetiklenir ve Belgeler altına taşır
    (watch_dir / "rapor.pdf").write_bytes(b"%PDF-1.4")
    hits2 = wm.check_once(now=t0 + 10)
    assert any(h["kind"] == "folder_watch" for h in hits2)
    assert (watch_dir / "Belgeler" / "rapor.pdf").is_file()
    # Cooldown nedeniyle system_threshold ve morning_briefing tekrar tetiklenmemeli
    assert not any(h["kind"] in ("system_threshold", "morning_briefing") for h in hits2)


def test_mcp_stdio_and_http_clients(tmp_path: Path, monkeypatch):
    # Gerçek yerel Python stdio MCP test sunucusu scripti
    srv_script = tmp_path / "mock_mcp.py"
    srv_script.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line: continue\n"
        "    msg = json.loads(line)\n"
        "    mid = msg.get('id')\n"
        "    m = msg.get('method')\n"
        "    if m == 'initialize':\n"
        "        res = {'protocolVersion': '2024-11-05', 'serverInfo': {'name': 'mock'}}\n"
        "    elif m == 'tools/list':\n"
        "        res = {'tools': [{'name': 'topla', 'description': 'İki sayıyı toplar', 'inputSchema': {'type': 'object', 'properties': {'a': {'type': 'integer'}, 'b': {'type': 'integer'}}, 'required': ['a', 'b']}}]}\n"
        "    elif m == 'tools/call':\n"
        "        args = msg['params']['arguments']\n"
        "        res = {'content': [{'type': 'text', 'text': str(int(args['a']) + int(args['b']))}]}\n"
        "    else:\n"
        "        continue\n"
        "    if mid is not None:\n"
        "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')\n"
        "        sys.stdout.flush()\n",
        encoding="utf-8",
    )

    reg = Registry()
    mgr = McpManager(tmp_path, reg)
    try:
        st = mgr.add_server("hesap", transport="stdio", command=sys.executable, args=[str(srv_script)])
        assert st["connected"] is True
        assert st["tools"] == 1
        out = reg.execute("mcp_hesap_topla", {"a": 17, "b": 25}, lambda _q: True)
        assert out == "42"

        # HTTP + SSE MCP istemcisi testi
        import httpx

        class _FakeResp:
            def __init__(self, body: str, ctype: str = "text/event-stream"):
                self.text = body
                self.headers = {"content-type": ctype, "Mcp-Session-Id": "sess-1"}

            def raise_for_status(self):
                return None

            def json(self):
                return json.loads(self.text)

        def _fake_post(url, json=None, headers=None, timeout=20):
            method = json.get("method")
            rid = json.get("id")
            if method == "initialize":
                return _FakeResp('data: {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05"}}\n')
            if method == "notifications/initialized":
                return _FakeResp("", "application/json")
            if method == "tools/list":
                return _FakeResp('{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"ping","description":"Ping","inputSchema":{"type":"object","properties":{},"required":[]}}]}}', "application/json")
            return _FakeResp(f'{{"jsonrpc":"2.0","id":{rid},"result":{{"content":[{{"type":"text","text":"pong"}}]}}}}', "application/json")

        monkeypatch.setattr(httpx, "post", _fake_post)
        st_http = mgr.add_server("web", transport="http", url="http://127.0.0.1:9999/mcp")
        assert st_http["connected"] is True
        assert reg.execute("mcp_web_ping", {}, lambda _q: True) == "pong"

        assert mgr.remove_server("hesap") is True
        assert reg.get("mcp_hesap_topla") is None
    finally:
        mgr.close_all()


def test_compact_mode_toggle_resizes_and_restores():
    from zyros.__main__ import HudApi
    resized: list[tuple[int, int]] = []
    ui_events: list[tuple[str, dict]] = []

    fake_win = SimpleNamespace(
        width=1320,
        height=820,
        on_top=False,
        resize=lambda w, h: resized.append((w, h)),
    )
    api = HudApi()
    api._window = fake_win
    api._ui_cb = lambda e, d: ui_events.append((e, d))

    assert api.set_compact_mode(True) is True
    assert fake_win.on_top is True
    assert resized[-1] == (350, 235)
    assert ui_events[-1] == ("compact_mode", {"compact": True})

    assert api.set_compact_mode(False) is False
    assert fake_win.on_top is False
    assert resized[-1] == (1320, 820)
    assert ui_events[-1] == ("compact_mode", {"compact": False})


def test_full_tool_schema_compactness_with_new_tools(tmp_path: Path):
    from zyros.skills import BUILTIN_SKILLS_DIR, SkillManager
    from zyros.tools import system

    reg = Registry()
    system.register(reg)
    Memory(tmp_path / "m.db").register(reg)
    WatcherManager(tmp_path).register(reg)
    McpManager(tmp_path, reg).register(reg)
    sm = SkillManager(tmp_path / "skills", reg, safety.deny_all, builtin_root=BUILTIN_SKILLS_DIR)
    sm.register_tools()
    sm.load_all()

    lb = object.__new__(LocalBrain)
    lb.registry = reg
    tools = lb._tools()
    serialized = json.dumps(tools, ensure_ascii=False)
    assert (len(serialized) / len(tools)) < 390

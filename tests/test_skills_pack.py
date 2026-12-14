"""Yerleşik 14 yetenek paketi ve SkillManager builtin_root testleri."""
from __future__ import annotations

import importlib.util
import json
import zipfile
from pathlib import Path

import httpx
import pytest

from zyros import safety
from zyros.skills import BUILTIN_SKILLS_DIR, SkillManager, run_skill_file, validate_code
from zyros.tools.registry import Registry

EXPECTED_SKILLS = {
    "spotify_play",
    "youtube_play",
    "hatirlatici_kur",
    "ekran_parlaklik",
    "bluetooth_wifi",
    "indirilenler_duzenle",
    "pdf_oku_ozetle",
    "hizli_dosya_bul",
    "hava_durumu",
    "doviz_altin",
    "gunluk_not",
    "sistem_saglik",
    "pencere_duzeni",
    "git_ozet",
    "guc_ve_zamanlayici",
    "uygulama_yonet",
    "pomodoro_odak",
    "arsiv_islem",
    "ag_hiz_testi",
    "pano_gecmisi",
}


def _load_module(name: str):
    path = BUILTIN_SKILLS_DIR / name / "skill.py"
    spec = importlib.util.spec_from_file_location(f"builtin_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_all_14_builtin_skills_load_and_validate(tmp_path):
    assert BUILTIN_SKILLS_DIR.is_dir()
    found_dirs = {p.name for p in BUILTIN_SKILLS_DIR.iterdir() if p.is_dir()}
    assert found_dirs == EXPECTED_SKILLS

    for name in EXPECTED_SKILLS:
        skill_py = BUILTIN_SKILLS_DIR / name / "skill.py"
        meta_json = BUILTIN_SKILLS_DIR / name / "meta.json"
        assert skill_py.is_file()
        assert meta_json.is_file()
        assert validate_code(skill_py.read_text(encoding="utf-8")) is None
        meta = json.loads(meta_json.read_text(encoding="utf-8"))
        assert meta["description"]
        assert meta["parameters"]["type"] == "object"

    reg = Registry()
    mgr = SkillManager(tmp_path, reg, safety.deny_all, builtin_root=BUILTIN_SKILLS_DIR)
    assert mgr.load_all() == 20
    listed = {item["tool"]: item for item in mgr.list_skills()}
    assert set(listed) == {f"skill_{n}" for n in EXPECTED_SKILLS}
    assert all(item["builtin"] is True for item in listed.values())


def test_builtin_disable_show_and_user_override(tmp_path):
    reg = Registry()
    mgr = SkillManager(tmp_path, reg, safety.deny_all, builtin_root=BUILTIN_SKILLS_DIR)
    assert mgr.load_all() == 20

    assert "def run(" in mgr.show_skill("skill_hava_durumu")
    assert "devre dışı" in mgr.delete_skill("skill_hava_durumu")
    assert reg.get("skill_hava_durumu") is None
    assert mgr.show_skill("skill_hava_durumu") == "Böyle bir yetenek yok."

    # Yeniden yüklenince devre dışı kalmaya devam etmeli
    reg2 = Registry()
    mgr2 = SkillManager(tmp_path, reg2, safety.deny_all, builtin_root=BUILTIN_SKILLS_DIR)
    assert mgr2.load_all() == 19
    assert reg2.get("skill_hava_durumu") is None
    assert [d["tool"] for d in mgr2.disabled_builtins()] == ["skill_hava_durumu"]

    # Geri açma (enable_skill) devre dışı yerleşiği tekrar kaydetmeli
    assert "yeniden etkinleştirildi" in mgr2.enable_skill("skill_hava_durumu")
    assert reg2.get("skill_hava_durumu") is not None
    assert mgr2.disabled_builtins() == []

    # Yeniden devre dışı bırakıp kullanıcı override testi
    mgr2.delete_skill("skill_hava_durumu")
    assert reg2.get("skill_hava_durumu") is None

    # Kullanıcı aynı adla yeni yetenek oluşturunca tekrar etkinleşip override etmeli
    out = mgr2.create_skill("hava_durumu", "özel", "def run(city='Ankara'):\n    return city\n")
    assert "öğrenildi" in out
    assert reg2.get("skill_hava_durumu") is not None


def test_indirilenler_duzenle_dry_run_and_move(tmp_path):
    (tmp_path / "fatura.pdf").write_bytes(b"pdf")
    (tmp_path / "ekran.png").write_bytes(b"png")
    (tmp_path / "paket.zip").write_bytes(b"zip")
    (tmp_path / "indiriliyor.crdownload").write_bytes(b"part")
    (tmp_path / "PDF").mkdir()
    (tmp_path / "PDF" / "fatura.pdf").write_bytes(b"old")

    skill_py = BUILTIN_SKILLS_DIR / "indirilenler_duzenle" / "skill.py"
    ok, dry = run_skill_file(skill_py, {"folder": str(tmp_path), "dry_run": True})
    assert ok and "[Önizleme]" in dry and "toplam 3 dosya" in dry
    assert (tmp_path / "fatura.pdf").is_file()

    ok, real = run_skill_file(skill_py, {"folder": str(tmp_path), "dry_run": False})
    assert ok and "Düzenlendi" in real and "1 yarım indirme atlandı" in real
    assert (tmp_path / "PDF" / "fatura_1.pdf").is_file()
    assert (tmp_path / "Gorseller" / "ekran.png").is_file()
    assert (tmp_path / "Arsivler" / "paket.zip").is_file()
    assert (tmp_path / "indiriliyor.crdownload").is_file()


def test_pdf_oku_ozetle_txt_docx_and_pdf(tmp_path):
    skill_py = BUILTIN_SKILLS_DIR / "pdf_oku_ozetle" / "skill.py"

    txt = tmp_path / "not.txt"
    txt.write_text("Merhaba Zyros metin dosyası", encoding="utf-8")
    ok, out = run_skill_file(skill_py, {"path": str(txt)})
    assert ok and "Merhaba Zyros metin dosyası" in out

    docx = tmp_path / "belge.docx"
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Birinci paragraf.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>İkinci satır.</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(docx, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
    ok, out = run_skill_file(skill_py, {"path": str(docx)})
    assert ok and "Birinci paragraf." in out and "İkinci satır." in out

    pdf = tmp_path / "ornek.pdf"
    pdf.write_bytes(
        b"%PDF-1.4\n1 0 obj << /Length 44 >> stream\nBT /F1 12 Tf 72 712 Td (Merhaba PDF Dunyasi) Tj ET\nendstream endobj\n%%EOF"
    )
    ok, out = run_skill_file(skill_py, {"path": str(pdf)})
    assert ok and "Merhaba PDF Dunyasi" in out


def test_hizli_dosya_bul_filters(tmp_path):
    sub = tmp_path / "projeler"
    sub.mkdir()
    (sub / "rapor_q4.md").write_text("Zyros yıllık özet içeriği", encoding="utf-8")
    (sub / "rapor_q4.png").write_bytes(b"img")
    (sub / "notlar.md").write_text("başka metin", encoding="utf-8")

    skill_py = BUILTIN_SKILLS_DIR / "hizli_dosya_bul" / "skill.py"
    ok, out = run_skill_file(
        skill_py,
        {"query": "rapor", "folder": str(tmp_path), "extension": "md", "content": "yıllık özet"},
    )
    assert ok and "rapor_q4.md" in out
    assert "rapor_q4.png" not in out and "notlar.md" not in out


def test_gunluk_not_crud_and_hatirlatici_validation(tmp_path, monkeypatch):
    monkeypatch.setenv("ZYROS_DATA_DIR", str(tmp_path))

    note_py = BUILTIN_SKILLS_DIR / "gunluk_not" / "skill.py"
    ok, out = run_skill_file(note_py, {"action": "add", "text": "Fatura gönderilecek", "date": "2026-12-12"})
    assert ok and "2026-12-12 notlarına eklendi" in out

    ok, _ = run_skill_file(note_py, {"action": "todo", "text": "Sunum hazırla", "date": "2026-12-12"})
    assert ok
    ok, out = run_skill_file(note_py, {"action": "done", "text": "Sunum", "date": "2026-12-12"})
    assert ok and "tamamlandı" in out
    ok, out = run_skill_file(note_py, {"action": "read", "date": "2026-12-12"})
    assert ok and "Fatura gönderilecek" in out and "- [x] Sunum hazırla" in out
    ok, out = run_skill_file(note_py, {"action": "list_days"})
    assert ok and "2026-12-12" in out

    rem_py = BUILTIN_SKILLS_DIR / "hatirlatici_kur" / "skill.py"
    ok, out = run_skill_file(rem_py, {"action": "list"})
    assert ok and out == "Aktif hatırlatıcı yok."
    ok, out = run_skill_file(rem_py, {"action": "set", "message": "Test", "seconds": 0})
    assert ok and out.startswith("HATA:")

    monkeypatch.setenv("ZYROS_REMINDER_DAEMON", "1")
    ok, out1 = run_skill_file(rem_py, {"action": "set", "message": "Kahve al", "minutes": 5})
    assert ok and "#1" in out1
    ok, out2 = run_skill_file(rem_py, {"action": "set", "message": "Toplantı", "minutes": 10})
    assert ok and "#2" in out2
    ok, lst = run_skill_file(rem_py, {"action": "list"})
    assert ok and "#1" in lst and "#2" in lst
    ok, can = run_skill_file(rem_py, {"action": "cancel", "id": 1})
    assert ok and "iptal edildi" in can and "#1" in can
    ok, lst2 = run_skill_file(rem_py, {"action": "list"})
    assert ok and "#1" not in lst2 and "#2" in lst2
    ok, clr = run_skill_file(rem_py, {"action": "clear"})
    assert ok and "temizlendi" in clr
    ok, lst3 = run_skill_file(rem_py, {"action": "list"})
    assert ok and lst3 == "Aktif hatırlatıcı yok."


def test_sistem_saglik_and_git_ozet():
    ok, health = run_skill_file(BUILTIN_SKILLS_DIR / "sistem_saglik" / "skill.py", {"top_n": 3})
    assert ok and "CPU:" in health and "RAM:" in health

    repo_root = Path(__file__).resolve().parent.parent
    ok, git_out = run_skill_file(BUILTIN_SKILLS_DIR / "git_ozet" / "skill.py", {"path": str(repo_root)})
    assert ok and "Dal:" in git_out and "Son commit'ler:" in git_out


def test_hava_doviz_and_youtube_parsing_offline(monkeypatch):
    hava = _load_module("hava_durumu")

    def fake_weather_get(url, params=None, timeout=10):
        req = httpx.Request("GET", url)
        if "geocoding" in url:
            return httpx.Response(200, request=req, json={"results": [{"name": "İstanbul", "country": "Türkiye", "latitude": 41.0, "longitude": 29.0}]})
        return httpx.Response(200, request=req, json={
            "current": {"temperature_2m": 16.5, "apparent_temperature": 15.0, "relative_humidity_2m": 65, "wind_speed_10m": 12.0, "weather_code": 2},
            "daily": {"time": ["2026-12-12"], "temperature_2m_max": [18.0], "temperature_2m_min": [10.0], "weather_code": [1], "precipitation_probability_max": [10]},
        })

    monkeypatch.setattr(hava.httpx, "get", fake_weather_get)
    hava_meta = json.loads((BUILTIN_SKILLS_DIR / "hava_durumu" / "meta.json").read_text(encoding="utf-8"))
    assert "city" in hava_meta["parameters"]["required"]
    assert hava.run("").startswith("HATA:")
    w_out = hava.run("Istanbul")
    assert "İstanbul (Türkiye): Parçalı bulutlu, 16.5°C" in w_out and "2026-12-12" in w_out

    doviz = _load_module("doviz_altin")
    tcmb_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Tarih_Date Tarih="12.12.2026">'
        '<Currency CurrencyCode="USD"><ForexBuying>35.10</ForexBuying><ForexSelling>35.20</ForexSelling></Currency>'
        '<Currency CurrencyCode="EUR"><ForexBuying>37.00</ForexBuying><ForexSelling>37.15</ForexSelling></Currency>'
        "</Tarih_Date>"
    )

    def fake_doviz_get(url, timeout=10, headers=None):
        req = httpx.Request("GET", url)
        if "tcmb.gov.tr" in url:
            return httpx.Response(200, request=req, text=tcmb_xml)
        if "truncgil.com" in url:
            return httpx.Response(200, request=req, json={"gram-altin": {"Alış": "3100", "Satış": "3125"}})
        raise httpx.ConnectError("skip", request=req)

    monkeypatch.setattr(doviz.httpx, "get", fake_doviz_get)
    d_out = doviz.run("USD,EUR")
    assert "USD/TRY: Alış 35.10 / Satış 35.20" in d_out and "Gram Altın: Alış 3100 TL / Satış 3125 TL" in d_out

    # Döviz çevirici (yt.httpx.get üzerine yazılmadan önce)
    conv = doviz.run(amount=100, from_currency="USD", to_currency="TRY")
    assert "100 USD = 3,520.00 TRY" in conv

    yt = _load_module("youtube_play")
    opened = []
    monkeypatch.setattr(yt.httpx, "get", lambda *a, **kw: httpx.Response(200, request=httpx.Request("GET", a[0]), text='{"videoId":"dQw4w9WgXcQ"}'))
    monkeypatch.setattr(yt.webbrowser, "open", lambda u: opened.append(u) or True)
    y_out = yt.run("test")
    assert opened == ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"] and "dQw4w9WgXcQ" in y_out

    # YouTube list_only & index
    opened.clear()
    yt_html = '{"videoId":"aaaaaaaaaaa","title":{"runs":[{"text":"Birinci"}]}} {"videoId":"bbbbbbbbbbb","title":{"runs":[{"text":"İkinci"}]}}'
    monkeypatch.setattr(yt.httpx, "get", lambda *a, **kw: httpx.Response(200, request=httpx.Request("GET", a[0]), text=yt_html))
    listed = yt.run("deneme", list_only=True)
    assert "1. Birinci" in listed and "2. İkinci" in listed and opened == []
    picked = yt.run("deneme", index=2)
    assert opened == ["https://www.youtube.com/watch?v=bbbbbbbbbbb"] and "2." in picked


def test_upgraded_pdf_xlsx_pptx_notes_and_sort_undo(tmp_path, monkeypatch):
    monkeypatch.setenv("ZYROS_DATA_DIR", str(tmp_path))

    # XLSX ve PPTX okuma
    pdf_py = BUILTIN_SKILLS_DIR / "pdf_oku_ozetle" / "skill.py"
    xlsx = tmp_path / "tablo.xlsx"
    with zipfile.ZipFile(xlsx, "w") as zf:
        zf.writestr(
            "xl/sharedStrings.xml",
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>Ürün</t></si><si><t>Fiyat</t></si></sst>',
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row><c t="s"><v>0</v></c><c t="s"><v>1</v></c></row>'
            '<row><c t="inlineStr"><is><t>Klavye</t></is></c><c><v>1250</v></c></row>'
            "</sheetData></worksheet>",
        )
    ok, x_out = run_skill_file(pdf_py, {"path": str(xlsx)})
    assert ok and "Ürün | Fiyat" in x_out and "Klavye | 1250" in x_out

    pptx = tmp_path / "sunum.pptx"
    with zipfile.ZipFile(pptx, "w") as zf:
        zf.writestr(
            "ppt/slides/slide1.xml",
            '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:t>Zyros Sunum Başlığı</a:t></p:sld>',
        )
    ok, p_out = run_skill_file(pdf_py, {"path": str(pptx)})
    assert ok and "[Slayt 1]" in p_out and "Zyros Sunum Başlığı" in p_out

    # gunluk_not pending / search / delete
    note_py = BUILTIN_SKILLS_DIR / "gunluk_not" / "skill.py"
    run_skill_file(note_py, {"action": "todo", "text": "Rapor yaz", "date": "2026-12-13"})
    run_skill_file(note_py, {"action": "add", "text": "Toplantı notu", "date": "2026-12-13"})
    ok, pend = run_skill_file(note_py, {"action": "pending"})
    assert ok and "Rapor yaz" in pend
    ok, srch = run_skill_file(note_py, {"action": "search", "text": "Toplantı"})
    assert ok and "Toplantı notu" in srch
    ok, dlt = run_skill_file(note_py, {"action": "delete", "text": "Toplantı", "date": "2026-12-13"})
    assert ok and "silindi" in dlt

    # indirilenler_duzenle Kod kategorisi ve undo
    sort_dir = tmp_path / "sort"
    sort_dir.mkdir()
    (sort_dir / "app.py").write_text("print(1)", encoding="utf-8")
    sort_py = BUILTIN_SKILLS_DIR / "indirilenler_duzenle" / "skill.py"
    ok, res = run_skill_file(sort_py, {"folder": str(sort_dir)})
    assert ok and "Kod: 1" in res and (sort_dir / "Kod" / "app.py").is_file()
    ok, u_res = run_skill_file(sort_py, {"folder": str(sort_dir), "undo": True})
    assert ok and "Geri alındı" in u_res and (sort_dir / "app.py").is_file()
    assert not (sort_dir / "Kod").exists()


def test_new_6_builtin_skills_offline(tmp_path, monkeypatch):
    import os
    import sys
    import types

    monkeypatch.setenv("ZYROS_DATA_DIR", str(tmp_path))

    # 1. arsiv_islem (zip, list, unzip + Zip-Slip koruması)
    arsiv_py = BUILTIN_SKILLS_DIR / "arsiv_islem" / "skill.py"
    src_dir = tmp_path / "proje"
    src_dir.mkdir()
    (src_dir / "merhaba.txt").write_text("zyros zip test", encoding="utf-8")
    zip_file = tmp_path / "arsiv.zip"
    ok, z_out = run_skill_file(arsiv_py, {"action": "zip", "source": str(src_dir), "destination": str(zip_file)})
    assert ok and zip_file.is_file() and "ZIP oluşturuldu" in z_out
    ok, l_out = run_skill_file(arsiv_py, {"action": "list", "source": str(zip_file)})
    assert ok and "merhaba.txt" in l_out
    unzip_dir = tmp_path / "cikti"
    ok, u_out = run_skill_file(arsiv_py, {"action": "unzip", "source": str(zip_file), "destination": str(unzip_dir)})
    assert ok and (unzip_dir / "proje" / "merhaba.txt").read_text(encoding="utf-8") == "zyros zip test"

    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../kotu.txt", "boom")
    ok, e_out = run_skill_file(arsiv_py, {"action": "unzip", "source": str(evil_zip), "destination": str(unzip_dir)})
    assert ok and "Zip-Slip" in e_out

    # 2. pomodoro_odak (start, status, stop, stats + reminders.json senkronu)
    pomo_py = BUILTIN_SKILLS_DIR / "pomodoro_odak" / "skill.py"
    ok, st_out = run_skill_file(pomo_py, {"action": "start", "minutes": 25, "task": "Kodlama"})
    assert ok and "başlatıldı" in st_out
    rems = json.loads((tmp_path / "reminders.json").read_text(encoding="utf-8"))
    assert len(rems) == 1 and "Kodlama" in rems[0]["message"]
    ok, s_out = run_skill_file(pomo_py, {"action": "status"})
    assert ok and "Kodlama" in s_out
    ok, sp_out = run_skill_file(pomo_py, {"action": "stop"})
    assert ok and "durduruldu" in sp_out
    ok, stat_out = run_skill_file(pomo_py, {"action": "stats"})
    assert ok and "Bugün tamamlanan Pomodoro" in stat_out

    # 3. pano_gecmisi (save, list, search, restore, clear)
    clip = {"val": "gizli metin"}
    monkeypatch.setitem(sys.modules, "pyperclip", types.SimpleNamespace(paste=lambda: clip["val"], copy=lambda v: clip.__setitem__("val", v)))
    pano = _load_module("pano_gecmisi")
    assert "kaydedildi" in pano.run("save")
    assert "gizli metin" in pano.run("list")
    assert "gizli metin" in pano.run("search", query="gizli")
    clip["val"] = "baska"
    assert "geri yüklendi" in pano.run("restore", index=1) and clip["val"] == "gizli metin"
    assert "temizlendi" in pano.run("clear")

    # 4. uygulama_yonet (list, find, self-PID koruması)
    proc_mod = _load_module("uygulama_yonet")
    assert "En çok bellek kullanan uygulamalar" in proc_mod.run("list", top_n=3)
    assert "HATA: Kritik veya etkin süreç kapatılamaz" in proc_mod.run("close", pid=os.getpid())

    # 5. guc_ve_zamanlayici (mocked shutdown)
    pwr = _load_module("guc_ve_zamanlayici")
    cmds = []
    monkeypatch.setattr(pwr, "_run_shutdown", lambda args: cmds.append(args) or (0, "ok"))
    assert "600 saniye" in pwr.run("shutdown", minutes=10)
    assert cmds[-1] == ["shutdown", "/s", "/t", "600"]
    assert "iptal edildi" in pwr.run("cancel")

    # 6. ag_hiz_testi (host doğrulama ve mocked summary/port)
    net = _load_module("ag_hiz_testi")
    assert net.run("ping", host="1.1.1.1 & calc").startswith("HATA:")
    monkeypatch.setattr(net, "_tcp_ping", lambda h, p, timeout=2.0: 12.4)
    monkeypatch.setattr(net.httpx, "get", lambda *a, **kw: httpx.Response(200, request=httpx.Request("GET", a[0]), text="198.51.100.2"))
    assert "198.51.100.2" in net.run("summary") and "12 ms" in net.run("summary")
    assert "açık" in net.run("port", host="1.1.1.1", port=443)


def test_spotify_play_matches_process_name_when_song_playing(monkeypatch):
    import types
    spot = _load_module("spotify_play")

    fake_win = types.SimpleNamespace(
        title="Linkin Park - Numb",
        width=1200,
        height=800,
        left=100,
        top=100,
        _hWnd=4242,
        isMinimized=False,
        activate=lambda: None,
    )
    tiny_win = types.SimpleNamespace(title="Spotify", width=40, height=40, left=0, top=0, _hWnd=111)
    monkeypatch.setattr(spot.pygetwindow, "getAllWindows", lambda: [tiny_win, fake_win])
    monkeypatch.setattr(spot, "_pid_of", lambda hwnd: 9001 if hwnd == 4242 else 0)
    monkeypatch.setattr(spot.psutil, "Process", lambda pid: types.SimpleNamespace(name=lambda: "Spotify.exe"))
    assert spot._find_spotify() is fake_win

    started = []
    clicked = []
    monkeypatch.setattr(spot.os, "startfile", lambda uri: started.append(uri))
    monkeypatch.setattr(spot.time, "sleep", lambda _s: None)
    monkeypatch.setattr(spot, "_find_play_button_uia", lambda hwnd, rect, query="": (650, 350))
    monkeypatch.setattr(spot.pyautogui, "click", lambda x, y: clicked.append((x, y)))

    out = spot.run("Linkin Park Numb")
    assert "oynatma başlatıldı" in out
    assert started == ["spotify:search:Linkin%20Park%20Numb"]
    assert clicked == [(650, 350)]

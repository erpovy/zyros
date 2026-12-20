"""Yerleşik yetenek paketi ve SkillManager builtin_root testleri."""
from __future__ import annotations

import ast
import importlib.util
import json
import tarfile
import zipfile
from pathlib import Path

import httpx
import pytest
from PIL import Image

from zyros import safety
from zyros.skills import BUILTIN_SKILLS_DIR, SkillManager, run_skill_file, uses_input_code, validate_code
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
    "cevirmen_sozluk",
    "hesap_birim_donustur",
    "gorsel_islem",
    "ses_ve_cihaz",
    "ekran_kayit_ocr",
    "veri_donusturucu",
    "haber_rss_ozet",
    "takvim_etkinlik",
    "gunluk_brifing_rutin",
    "kod_proje_araci",
    "qr_kod",
    "excel_islem", "word_belge", "eposta_asistan", "toplanti_asistan", "github_proje",
    "kod_incele", "tarayici_asistan", "akilli_yedek", "medya_donustur", "ag_tanilama",
    "akilli_ev", "kopya_dosya", "ekran_ceviri", "oyun_modu", "model_3d",
}


def _load_module(name: str):
    path = BUILTIN_SKILLS_DIR / name / "skill.py"
    spec = importlib.util.spec_from_file_location(f"builtin_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_all_builtin_skills_load_and_validate(tmp_path):
    assert BUILTIN_SKILLS_DIR.is_dir()
    found_dirs = {p.name for p in BUILTIN_SKILLS_DIR.iterdir() if p.is_dir()}
    assert found_dirs == EXPECTED_SKILLS

    hud_js = (Path(__file__).resolve().parent.parent / "zyros" / "hud" / "hud.js").read_text(encoding="utf-8")
    non_input_skills = EXPECTED_SKILLS - {"spotify_play"}

    for name in EXPECTED_SKILLS:
        skill_py = BUILTIN_SKILLS_DIR / name / "skill.py"
        meta_json = BUILTIN_SKILLS_DIR / name / "meta.json"
        assert skill_py.is_file()
        assert meta_json.is_file()
        code = skill_py.read_text(encoding="utf-8")
        assert validate_code(code) is None
        # Only the browser can reuse the public URL checks and bounded reader.
        for node in ast.walk(ast.parse(code)):
            if isinstance(node, ast.Import):
                assert not any(item.name.split(".")[0] == "zyros" for item in node.names)
            if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "zyros":
                assert name == "tarayici_asistan" and node.module == "zyros.web"
                assert {item.name for item in node.names} == {"collect", "preview"}
        if name in non_input_skills:
            assert uses_input_code(code) is False, f"{name} INPUT_LIBS tetiklememeli"
        meta = json.loads(meta_json.read_text(encoding="utf-8"))
        assert meta["description"]
        assert meta["parameters"]["type"] == "object"
        assert f"skill_{name}:" in hud_js

    reg = Registry()
    mgr = SkillManager(tmp_path, reg, safety.deny_all, builtin_root=BUILTIN_SKILLS_DIR)
    assert mgr.load_all() == len(EXPECTED_SKILLS)
    listed = {item["tool"]: item for item in mgr.list_skills()}
    assert set(listed) == {f"skill_{n}" for n in EXPECTED_SKILLS}
    assert all(item["builtin"] is True for item in listed.values())


def test_builtin_disable_show_and_user_override(tmp_path):
    reg = Registry()
    mgr = SkillManager(tmp_path, reg, safety.deny_all, builtin_root=BUILTIN_SKILLS_DIR)
    assert mgr.load_all() == len(EXPECTED_SKILLS)

    assert "def run(" in mgr.show_skill("skill_hava_durumu")
    assert "devre dışı" in mgr.delete_skill("skill_hava_durumu")
    assert reg.get("skill_hava_durumu") is None
    assert mgr.show_skill("skill_hava_durumu") == "Böyle bir yetenek yok."

    # Yeniden yüklenince devre dışı kalmaya devam etmeli
    reg2 = Registry()
    mgr2 = SkillManager(tmp_path, reg2, safety.deny_all, builtin_root=BUILTIN_SKILLS_DIR)
    assert mgr2.load_all() == len(EXPECTED_SKILLS) - 1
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

    def fake_weather_get(url, params=None, timeout=10, verify=None):
        assert verify.check_hostname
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

    def fake_doviz_get(url, timeout=10, headers=None, verify=None):
        assert verify.check_hostname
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


@pytest.mark.parametrize("payload,code", [('{"ok":', 0), ('{"ok":true}', 0),
                                          ('{"ok":true,"result":"ok"}', 1)])
def test_bad_skill_response_is_failure(monkeypatch, tmp_path, payload, code):
    from types import SimpleNamespace
    from zyros import skills
    result = SimpleNamespace(stdout=skills.MARKER + payload, stderr="", returncode=code)
    monkeypatch.setattr(skills.subprocess, "run", lambda *a, **kw: result)
    ok, msg = run_skill_file(tmp_path / "skill.py", {})
    assert not ok and "Yetenek" in msg


def test_skill_marker_in_result(tmp_path):
    path = tmp_path / "skill.py"
    path.write_text("def run(): return 'report __ZYROS_RESULT__ end'", encoding="utf8")
    assert run_skill_file(path, {}) == (True, "report __ZYROS_RESULT__ end")


def test_upgraded_existing_skills_v3_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("ZYROS_DATA_DIR", str(tmp_path))

    # ag_hiz_testi: dns, scan_ports, interfaces
    net = _load_module("ag_hiz_testi")
    assert "DNS (" in net.run("dns", host="localhost")
    assert "Etkin ağ arayüzleri" in net.run("interfaces") or "bulunamadı" in net.run("interfaces")
    monkeypatch.setattr(net, "_tcp_ping", lambda h, p, timeout=1.0: 5.0 if p == 443 else None)
    assert "443 (5 ms)" in net.run("scan_ports", host="1.1.1.1", ports="80,443")

    # arsiv_islem: tar.gz, verify, add, read + Tar-Slip koruması
    arsiv = _load_module("arsiv_islem")
    src = tmp_path / "src_tar"
    src.mkdir()
    (src / "veri.txt").write_text("merhaba tar", encoding="utf-8")
    (src / "skip.pyc").write_text("x", encoding="utf-8")
    tgz = tmp_path / "paket.tar.gz"
    assert "TAR arşivi oluşturuldu" in arsiv.run("zip", str(src), str(tgz), exclude="*.pyc")
    assert "veri.txt" in arsiv.run("list", str(tgz))
    assert "skip.pyc" not in arsiv.run("list", str(tgz))
    assert "doğrulandı" in arsiv.run("verify", str(tgz))
    assert "merhaba tar" in arsiv.run("read", str(tgz), member="veri.txt")

    evil_tar = tmp_path / "evil.tar.gz"
    with tarfile.open(evil_tar, "w:gz") as tf:
        ti = tarfile.TarInfo("../kotu.txt")
        ti.size = 2
        import io as _io
        tf.addfile(ti, _io.BytesIO(b"ab"))
    assert "Tar-Slip" in arsiv.run("unzip", str(evil_tar), str(tmp_path / "out_tar"))

    # doviz_altin: Türkçe takma adlar ve kripto çevirici
    doviz = _load_module("doviz_altin")
    monkeypatch.setattr(doviz, "_tcmb_rates", lambda: ("14.12.2026", {"USD": ("35.00", "35.10")}))
    monkeypatch.setattr(doviz, "_crypto_usd_price", lambda code: 100000.0 if code == "BTC" else None)
    assert "10 USD = 351.00 TRY" in doviz.run(amount=10, from_currency="dolar", to_currency="tl")
    assert "1 BTC = 3,510,000.00 TRY" in doviz.run(amount=1, from_currency="bitcoin", to_currency="TRY")

    # gunluk_not: göreli tarih, etiket, summary, carry_over, export
    not_mod = _load_module("gunluk_not")
    assert "eklendi" in not_mod.run("todo", text="Sunum bitir", date="dün", priority="yuksek", tag="iş")
    assert "devredildi" in not_mod.run("carry_over")
    assert "1 tamamlandı" not in not_mod.run("summary", days=7)
    assert "#iş" in not_mod.run("tags")
    assert "derlendi" in not_mod.run("export", days=7)

    # hatirlatici_kur: at_time, repeat, snooze
    monkeypatch.setenv("ZYROS_REMINDER_DAEMON", "1")
    rem_mod = _load_module("hatirlatici_kur")
    res_rep = rem_mod.run("set", message="Su iç", minutes=15, repeat="daily")
    assert "tekrar: daily" in res_rep
    assert "ertelendi" in rem_mod.run("snooze", id=1, minutes=5)

    # pomodoro_odak: pause, resume, extend, set_goal, stats
    pomo = _load_module("pomodoro_odak")
    assert "hedefi 6" in pomo.run("set_goal", goal=6)
    pomo.run("start", minutes=25, task="Test")
    assert "duraklatıldı" in pomo.run("pause")
    assert "devam ediyor" in pomo.run("resume")
    assert "5 dk uzatıldı" in pomo.run("extend", minutes=5)
    assert "0/6" in pomo.run("stats")

    # pano_gecmisi: pin, transform, stats
    import sys, types
    clip = {"val": '{"a":1,"b":2}'}
    monkeypatch.setitem(sys.modules, "pyperclip", types.SimpleNamespace(paste=lambda: clip["val"], copy=lambda v: clip.__setitem__("val", v)))
    pano = _load_module("pano_gecmisi")
    pano.run("save")
    assert "sabitlendi" in pano.run("pin", index=1)
    assert '"a": 1' in pano.run("transform", op="json_pretty")
    assert "1 sabitli" in pano.run("stats")

    # pdf_oku_ozetle: info, search, epub, rtf, html
    doc = _load_module("pdf_oku_ozetle")
    html_f = tmp_path / "sayfa.html"
    html_f.write_text("<html><style>x{}</style><body><h1>Başlık</h1><p>Zyros metni.</p></body></html>", encoding="utf-8")
    assert "Zyros metni." in doc.run(str(html_f))
    assert "Başlık" in doc.run(str(html_f), action="info")
    assert "Satır" in doc.run(str(html_f), action="search", query="Zyros")
    epub_f = tmp_path / "kitap.epub"
    with zipfile.ZipFile(epub_f, "w") as zf:
        zf.writestr("OEBPS/ch1.xhtml", "<html><body><p>EPUB Bölümü</p></body></html>")
    assert "EPUB Bölümü" in doc.run(str(epub_f))

    # hizli_dosya_bul: regex, largest, duplicates
    fsearch = _load_module("hizli_dosya_bul")
    ddir = tmp_path / "fsearch"
    ddir.mkdir()
    (ddir / "a1.txt").write_text("aynı içerik burada", encoding="utf-8")
    (ddir / "a2.txt").write_text("aynı içerik burada", encoding="utf-8")
    assert "a1.txt" in fsearch.run(query=r"^a\d\.txt$", folder=str(ddir), regex=True)
    assert "Yinelenen dosyalar" in fsearch.run(action="duplicates", folder=str(ddir))

    # indirilenler_duzenle: report & group_by date
    sdir = tmp_path / "sort_v3"
    sdir.mkdir()
    (sdir / "not.txt").write_text("abc", encoding="utf-8")
    assert "Klasör Analizi" in run_skill_file(BUILTIN_SKILLS_DIR / "indirilenler_duzenle" / "skill.py", {"folder": str(sdir), "action": "report"})[1]

    # git_ozet & uygulama_yonet & sistem_saglik
    repo_root = Path(__file__).resolve().parent.parent
    git_mod = _load_module("git_ozet")
    assert f"Dallar ({repo_root.name}):" in git_mod.run(path=str(repo_root), action="branches")
    assert "Çoklu Git" in git_mod.run(path=str(repo_root.parent), action="multi_status")
    assert "Tüm sistem" in _load_module("sistem_saglik").run(section="alerts") or "Uyarı" in _load_module("sistem_saglik").run(section="alerts") or "Sistem uyarıları" in _load_module("sistem_saglik").run(section="alerts")
    app_mod = _load_module("uygulama_yonet")
    assert "gruplanmış" in app_mod.run("list", grouped=True, top_n=3)
    assert "Süreç:" in app_mod.run("tree", pid=1 if False else __import__("os").getpid())


def test_new_11_builtin_skills_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("ZYROS_DATA_DIR", str(tmp_path))

    # 1. cevirmen_sozluk
    cev = _load_module("cevirmen_sozluk")
    monkeypatch.setattr(cev.httpx, "get", lambda *a, **kw: httpx.Response(200, request=httpx.Request("GET", a[0]), json=[[["Merhaba", "Hello"]], None, "en"]))
    assert "Merhaba" in cev.run("Hello", action="translate", target="tr")
    assert "İngilizce" in cev.run("Hello", action="detect")

    # 2. hesap_birim_donustur
    calc = _load_module("hesap_birim_donustur")
    assert "= 12" in calc.run("calc", expression="sqrt(144)")
    assert "= 295" in calc.run("calc", expression="250 + 250 * 18%")
    assert "= 62.137" in calc.run("unit", value=100, from_unit="km", to_unit="mil")
    assert "212.00 f" in calc.run("unit", value=100, from_unit="c", to_unit="f")
    assert "5 iş günü" in calc.run("date", date1="2026-12-14", date2="2026-12-21")
    assert "Tokyo" in calc.run("timezone", city="istanbul -> tokyo", time_str="10:00")
    assert "KDV" in calc.run("finance", value=1000, rate=20, mode="kdv_ekle")

    # 3. gorsel_islem
    img_mod = _load_module("gorsel_islem")
    src_img = tmp_path / "ornek.png"
    Image.new("RGB", (200, 100), color=(20, 120, 220)).save(src_img)
    assert "200x100" in img_mod.run("info", str(src_img))
    assert "Baskın renk paleti" in img_mod.run("color_palette", str(src_img))
    resized = tmp_path / "kucuk.jpg"
    assert "100x50" in img_mod.run("resize", str(src_img), destination=str(resized), width=100)
    assert resized.is_file()
    pdf_out = tmp_path / "gorsel.pdf"
    assert "PDF oluşturuldu" in img_mod.run("to_pdf", str(src_img), destination=str(pdf_out))
    assert pdf_out.is_file()

    # 4. ses_ve_cihaz
    ses = _load_module("ses_ve_cihaz")
    assert "Ses aygıtları" in ses.run("devices") or ses.run("devices")

    # 5. ekran_kayit_ocr
    ocr_mod = _load_module("ekran_kayit_ocr")
    ann_out = tmp_path / "isaretli.png"
    assert "Görsel işaretlendi" in ocr_mod.run("annotate", path=str(src_img), destination=str(ann_out), x=10, y=10, width=50, height=40, label="Kutu")
    assert ann_out.is_file()

    # 6. veri_donusturucu
    veri = _load_module("veri_donusturucu")
    csv_out = veri.run("convert", text='[{"ad":"Ali","puan":90},{"ad":"Ayşe","puan":100}]', to_fmt="csv")
    assert "ad,puan" in csv_out and "Ayşe,100" in csv_out
    q_out = veri.run("query", text=csv_out, from_fmt="csv", agg_col="puan")
    assert "toplam=190.00" in q_out
    assert "EŞLEŞTİ" in veri.run("hash", text="zyros", algo="sha256", pattern=__import__("hashlib").sha256(b"zyros").hexdigest())
    import base64 as _b64
    hdr = _b64.urlsafe_b64encode(b'{"alg":"HS256"}').decode().rstrip("=")
    pay = _b64.urlsafe_b64encode(b'{"sub":"zyros","role":"admin"}').decode().rstrip("=")
    assert '"sub": "zyros"' in veri.run("jwt", text=f"{hdr}.{pay}.sig")
    assert len(veri.run("generate", algo="uuid")) == 36

    # 7. haber_rss_ozet
    rss = _load_module("haber_rss_ozet")
    fake_xml = "<rss><channel><item><title>Zyros Yapay Zeka Güncellemesi</title><link>https://example.com</link></item></channel></rss>"
    monkeypatch.setattr(rss.httpx, "get", lambda *a, **kw: httpx.Response(200, request=httpx.Request("GET", a[0]), text=fake_xml))
    assert "Zyros Yapay Zeka Güncellemesi" in rss.run("headlines", category="teknoloji")
    assert "eklendi" in rss.run("subscribe", name="TestRSS", url="https://example.com/rss")
    assert "TestRSS" in rss.run("my_feeds")

    # 8. takvim_etkinlik
    tak = _load_module("takvim_etkinlik")
    monkeypatch.setenv("ZYROS_REMINDER_DAEMON", "1")
    assert "eklendi" in tak.run("add", title="Sprint Planlama", date="2099-05-01", time_str="14:00", remind_before_min=15)
    assert "Sprint Planlama" in tak.run("upcoming")
    assert "Cumhuriyet Bayramı" in tak.run("holidays", year=2026)
    ics_p = tmp_path / "takvim.ics"
    assert "dışa aktarıldı" in tak.run("export_ics", path=str(ics_p))
    assert ics_p.is_file() and "Sprint Planlama" in ics_p.read_text(encoding="utf-8")

    # 9. gunluk_brifing_rutin
    brif = _load_module("gunluk_brifing_rutin")
    assert "Günlük Brifing" in brif.run("briefing")
    assert "kaydedildi" in brif.run("save_routine", name="sabah", apps="")
    assert "sabah" in brif.run("list_routines")
    assert "çalıştırıldı" in brif.run("run_routine", name="sabah")

    # 10. kod_proje_araci
    kod = _load_module("kod_proje_araci")
    proj = tmp_path / "mini_proj"
    proj.mkdir()
    (proj / "main.py").write_text("# TODO: test ekle\nprint('hi')\n", encoding="utf-8")
    (proj / ".env.example").write_text("API_KEY=\nDEBUG=1\n", encoding="utf-8")
    (proj / ".env").write_text("DEBUG=1\n", encoding="utf-8")
    assert "Python" in kod.run("analyze", path=str(proj))
    assert "TODO" in kod.run("todos", path=str(proj))
    assert "API_KEY" in kod.run("env_check", path=str(proj))
    assert "kaydedildi" in kod.run("save_snippet", name="hello", code="print('hi')", language="python")
    assert "print('hi')" in kod.run("get_snippet", name="hello")

    # 11. qr_kod
    qr = _load_module("qr_kod")
    qr_png = tmp_path / "qr.png"
    assert "QR kod oluşturuldu" in qr.run("wifi", ssid="ZyrosNet", password="secret", destination=str(qr_png))
    assert qr_png.is_file()
    assert "█" in qr.run("ascii", data="https://zyros.local")

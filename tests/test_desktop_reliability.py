import json
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from PIL import Image, ImageDraw, ImageFont

from zyros import ocr
from zyros.builtin_skills.akilli_yedek import skill as backup
from zyros.builtin_skills.ekran_kayit_ocr import skill as screen
from zyros.builtin_skills.tarayici_asistan import skill as browser


@pytest.mark.parametrize("raw", ["null", "[]", "{}", '{"lines":3}', '{"lines":{"w":true}}'])
def test_malformed_ocr(raw):
    assert ocr.parse_ocr_payload(raw) == []


def test_retry_maps_to_original_screen(monkeypatch):
    observed = []
    def run(*args, **kwargs):
        path = Path(kwargs["env"]["ZYROS_OCR_IMG"])
        with Image.open(path) as image:
            observed.append((path, image.size, kwargs["timeout"]))
        words = [{"t": "bad", "x": None}, {"t": "Çıkış", "x": 20, "y": 4, "w": 80, "h": 20}]
        lines = [] if len(observed) == 1 else [{"w": words}]
        return SimpleNamespace(returncode=0, stdout="\ufeff" + json.dumps({"lines": lines}))

    monkeypatch.setattr(ocr.subprocess, "run", run)
    lines = ocr.recognize_image(Image.new("RGB", (200, 100)), origin=(-250, 40))
    assert [row[1] for row in observed] == [(200, 100), (400, 200)]
    assert 0 < observed[1][2] <= observed[0][2] <= 15
    assert not observed[0][0].exists()
    assert ocr.find_text(lines, "ÇIKIŞ düğmesi") == ("Çıkış", (-240, 42, -200, 52))


def test_no_guess_for_partial_or_ambiguous_text():
    line = ocr.OcrLine("Sil", (0, 0, 20, 10))
    assert ocr.find_text([line], "Tümünü sil") is None
    assert ocr.find_text([ocr.OcrLine("Silindir", line.rect)], "Sil") is None
    assert ocr.find_text([line, ocr.OcrLine("Sil", (100, 40, 150, 50))], "Sil") is None
    assert ocr.find_text([ocr.OcrLine("İleri", line.rect)], "ileri alanı")


@pytest.mark.parametrize("monitor", [-1, 0, 2])
def test_unknown_monitor_no_grab(monkeypatch, monitor):
    monkeypatch.setattr(screen, "_monitors", lambda: [(0, 0, 100, 100)])
    monkeypatch.setattr(screen.ImageGrab, "grab", lambda **kw: pytest.fail("unexpected capture"))
    assert screen.run("capture_monitor", monitor=monitor).startswith("HATA")


def test_ambiguous_window_no_grab(monkeypatch):
    windows = [SimpleNamespace(title=t) for t in ("Report A", "Report B")]
    monkeypatch.setattr(screen.pygetwindow, "getAllWindows", lambda: windows)
    assert screen.run("capture_window", title="Report").startswith("HATA")


def test_annotate_protects_original_and_checks_bounds(tmp_path):
    path = tmp_path / "src.png"
    Image.new("RGB", (20, 20)).save(path)
    original = path.read_bytes()
    assert screen.run("annotate", path=str(path), destination=str(path), x=0, y=0, width=10, height=10).startswith("HATA")
    assert screen.run("annotate", path=str(path), x=15, y=10, width=6, height=5).startswith("HATA")
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_screen_ocr_reads_real_image(tmp_path):
    image = Image.new("RGB", (400, 120), "white")
    ImageDraw.Draw(image).text((30, 35), "KAYDET 2026", font=ImageFont.load_default(size=36), fill="black")
    path = tmp_path / "example.png"
    image.save(path)
    result = screen.run("ocr_image", path=str(path))
    assert "2026" in result or "KAYDET" in result.upper(), result


def test_image_ocr_retry(monkeypatch):
    values = iter(['{"lines":[]}', '\ufeff{"lines":"Merhaba"}'])
    monkeypatch.setattr(screen.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=next(values)))
    assert screen._run_ocr_on_image(Image.new("RGB", (80, 40))) == "Merhaba"


@pytest.mark.parametrize("url", ["http://[", "https://host:99999", "https://host:0", "https://host:abc"])
def test_bad_address(url):
    assert not browser._web_url(url)


@pytest.mark.parametrize("enabled,readonly,actual,writes", [
    (False, False, "", 0), (True, True, "", 0), (True, False, "truncated", 1),
])
def test_no_false_fill_success(monkeypatch, enabled, readonly, actual, writes):
    sent = []
    site = "https://example.org/"
    def command(client, route, params=None):
        if route == "element/x/value":
            sent.append(params)
            return None
        return {"url": site, "title": "test", "elements": [{browser.ELEMENT: "x"}],
                "element/x/name": "input", "element/x/property/type": "text",
                "element/x/enabled": enabled, "element/x/property/readOnly": readonly,
                "element/x/property/value": actual if sent else ""}[route]

    monkeypatch.setattr(browser, "_command", command)
    assert browser._active(None, "fill", site, "#x", "expected").startswith("HATA")
    assert len(sent) == writes


def test_mismatched_backup_not_restored_or_reused(tmp_path):
    src, dest = tmp_path / "src", tmp_path / "dest"
    src.mkdir()
    (src / "item").write_bytes(b"original")
    assert "Yeni yedek" in backup.run("backup", str(src), str(dest))
    path = next(dest.glob("*.zip"))
    assert "doğrulandı" in backup.run("verify", str(path))
    with ZipFile(path) as archive:
        digest = archive.comment
    with ZipFile(path, "w") as archive:
        archive.writestr("item", b"changed")
        archive.comment = digest
    assert backup.run("verify", str(path)).startswith("HATA")
    out = tmp_path / "restored"
    assert backup.run("restore", str(path), str(out)).startswith("HATA")
    assert not out.exists()
    assert "Yeni yedek" in backup.run("backup", str(src), str(dest))
    assert len(list(dest.glob("*.zip"))) == 2


def test_plain_zip_not_reported_as_verified(tmp_path):
    path = tmp_path / "plain.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("x", b"ok")
    assert backup.run("verify", str(path)).startswith("HATA")

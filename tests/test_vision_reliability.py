import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from zyros import ocr, vision
from zyros.builtin_skills.ekran_kayit_ocr import skill as screen


@pytest.mark.parametrize("skill", [False, True])
@pytest.mark.parametrize("timeout", [False, True])
def test_retry_after_timeout_and_dark_mode(monkeypatch, skill, timeout):
    attempts = []

    def run(*args, **kwargs):
        path = Path(kwargs["env"]["ZYROS_OCR_IMG"])
        with Image.open(path) as image:
            attempts.append((path, kwargs["timeout"], image.getpixel((0, 0))))
        if timeout or len(attempts) == 1:
            raise subprocess.TimeoutExpired("ocr", kwargs["timeout"])
        lines = ["Ara"] if skill else [{"w": [{"t": "Ara", "x": 2, "y": 2, "w": 20, "h": 10}]}]
        return SimpleNamespace(returncode=0, stdout=json.dumps({"lines": lines}))

    monkeypatch.setattr(subprocess, "run", run)
    image = Image.new("RGB", (100, 80), "black")
    if skill:
        result = screen._run_ocr_on_image(image)
        assert result.startswith("HATA") if timeout else result == "Ara"
    else:
        result = ocr.recognize_image(image)
        assert not result if timeout else result[0].rect == (1, 1, 11, 6)
    assert len(attempts) == 2 and not attempts[0][0].exists()
    assert attempts[0][1] <= (15 if skill else 9)
    assert attempts[1][2] == (255, 255, 255)


@pytest.mark.parametrize("reader", [ocr.recognize_image, screen._run_ocr_on_image])
def test_transparent_ocr(monkeypatch, reader):
    observed = []
    def run(*args, **kwargs):
        with Image.open(kwargs["env"]["ZYROS_OCR_IMG"]) as image:
            observed.append(image.getpixel((0, 0)))
        return SimpleNamespace(returncode=0, stdout='{"lines":[]}')
    monkeypatch.setattr(subprocess, "run", run)
    reader(Image.new("RGBA", (40, 20), (0, 0, 0, 0)))
    assert observed == [(255, 255, 255)] * 2


@pytest.mark.parametrize("text", [
    "(-50, 200)", '{"box_2d":[10,20,30]}', '{"box_2d":[1,2,1,3]}',
    '{"box_2d":null,"label":"12,34"}', "mark: 5, 6",
    '[{"box_2d":[1,2,3,4]},{"box_2d":[10,20,30,40]}]',
    "(40,50) (100,200)",
])
def test_reject_bad_or_multiple_coordinates(text):
    assert vision.parse_box(text) is None


@pytest.mark.parametrize("text", ["mark: 1.5", "mark: 1 mark: 3", "mark: 3 box_2d: [1,2,3,4]"])
def test_ambiguous_mark(text):
    assert vision.parse_mark(text) is None


def test_monitor_boundary_and_invalid_ocr_box():
    shot = vision.Shot("", -900, -80, 900, 600, "test")
    assert vision.to_screen(shot, 1000, 1000) == (-1, 519)
    word = dict(t="x", x=40, y=0, w=70, h=5)
    assert not ocr.parse_ocr_payload(json.dumps({"lines": [{"w": [word]}]}), bounds=(100, 50))


def test_ambiguous_uia_stops_before_capture(monkeypatch):
    items = [vision.UiElement("İleri", (x, 0, x+40, 20), 50000, True) for x in (0, 100)]
    monkeypatch.setattr(vision, "target_window", lambda: SimpleNamespace(_hWnd=1))
    monkeypatch.setattr(vision, "uia_elements", lambda _: items)
    monkeypatch.setattr(vision, "capture", lambda _: pytest.fail("ambiguous UI"))
    assert vision.best_element(items[:1], "ileri") == items[0]
    assert vision.best_element(items, "ileri") is None
    assert vision.resolve_target(None, "ileri").startswith("HATA:")


def test_ambiguous_ocr_stops_before_model(monkeypatch):
    shot = vision.Shot("", 0, 0, 300, 100, "test", raw_image=Image.new("RGB", (300, 100)))
    monkeypatch.setattr(vision, "locate_by_name", lambda *a: None)
    monkeypatch.setattr(vision, "capture", lambda _: shot)
    lines = [ocr.OcrLine("Sil", (x, 0, x+40, 20)) for x in (0, 100)]
    monkeypatch.setattr(ocr, "recognize_image", lambda *a, **k: lines)
    assert vision.resolve_target(None, "Sil").startswith("HATA:")


@pytest.mark.parametrize("action", ["click", "type", "clear"])
def test_focus_change_stops_input(monkeypatch, action):
    keys = []
    windows = iter([1, 1, 2, 2, 3] if action == "clear" else [1, 2])
    monkeypatch.setattr(vision, "_foreground", lambda: next(windows))
    monkeypatch.setattr(vision, "resolve_target", lambda *a, **k: (45, 60, "test"))
    monkeypatch.setattr(vision.time, "sleep", lambda _: None)
    fake = SimpleNamespace(click=lambda *a: keys.append("click"), hotkey=lambda *a: keys.append("select"))
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    result = vision.click_element(None, "A") if action == "click" else vision.type_into(None, "A", "text")
    assert result.startswith("HATA:")
    assert keys == (["click", "select"] if action == "clear" else [])

"""Ekranı görme: ekran görüntüsü alır, beynin görüntü modeline sorar, koordinatları ekrana çevirir.

- Varsayılan alan, Zyros dışındaki en öndeki penceredir (ultra geniş ekranda tüm ekranı küçültmek yazıyı
  okunmaz yapar). "screen" tüm birincil ekranı alır.
- Zyros'un kendi pencereleri ekran yakalamadan hariç tutulur (WDA_EXCLUDEFROMCAPTURE).
- Konum önce Windows UI Automation ile aranır: öğe adı eşleşirse gerçek dikdörtgen kullanılır (kesin).
  Bulunamazsa (Tk, oyun, çizim alanı vb.) görüntü modeline sorulur; bu yaklaşıktır.
- Konumlar Gemini/Gemma'nın alışık olduğu "box_2d" [ymin, xmin, ymax, xmax] (0-1000) biçiminde istenir;
  kutunun merkezi gerçek ekran pikseline çevrilir.
"""
from __future__ import annotations

import base64
import ctypes
import io
import logging
import os
import re
from ctypes import wintypes
from dataclasses import dataclass

log = logging.getLogger(__name__)
MAX_SIDE = {"window": 1280, "screen": 2048}
WDA_EXCLUDEFROMCAPTURE = 0x11
SCALE = 1000


@dataclass(frozen=True)
class Shot:
    b64: str
    left: int
    top: int
    width: int
    height: int
    title: str


def _user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    return u


def _pid_of(user32, hwnd: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def hide_own_windows() -> None:
    """Zyros pencerelerini ekran yakalamadan hariç tutar (odak değiştirmez)."""
    import pygetwindow
    user32, me = _user32(), os.getpid()
    for win in pygetwindow.getAllWindows():
        if _pid_of(user32, win._hWnd) == me:
            user32.SetWindowDisplayAffinity(win._hWnd, WDA_EXCLUDEFROMCAPTURE)


def target_window():
    """Z sırasına göre Zyros'a ait olmayan, görünür ve küçültülmemiş ilk pencere."""
    import pygetwindow
    user32, me = _user32(), os.getpid()
    for win in pygetwindow.getAllWindows():  # EnumWindows: üstten alta
        if (win.title.strip() and win.visible and not win.isMinimized and win.width > 80 and win.height > 80
                and _pid_of(user32, win._hWnd) != me):
            return win
    return None


def capture(area: str = "window") -> Shot:
    import pyautogui
    hide_own_windows()
    screen_w, screen_h = pyautogui.size()
    win = target_window() if area == "window" else None
    if win:
        left, top = max(win.left, 0), max(win.top, 0)
        width, height = min(win.width, screen_w - left), min(win.height, screen_h - top)
        image, title = pyautogui.screenshot(region=(left, top, width, height)), win.title
    else:
        left, top, width, height = 0, 0, screen_w, screen_h
        image, title = pyautogui.screenshot(), "tüm ekran"
    image.thumbnail((MAX_SIDE["window" if win else "screen"],) * 2)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return Shot(base64.b64encode(buf.getvalue()).decode("ascii"), left, top, width, height, title)


def parse_box(text: str) -> tuple[float, float] | None:
    """box_2d [ymin, xmin, ymax, xmax] (0-1000) kutusunun merkezini (x, y) döndürür."""
    m = re.search(r"box_2d\D*?(-?\d+(?:\.\d+)?)\D+?(-?\d+(?:\.\d+)?)\D+?(-?\d+(?:\.\d+)?)\D+?(-?\d+(?:\.\d+)?)", text)
    if not m:
        return parse_point(text)
    ymin, xmin, ymax, xmax = (float(g) for g in m.groups())
    if not all(0 <= v <= SCALE for v in (ymin, xmin, ymax, xmax)) or ymax < ymin or xmax < xmin:
        return None
    return (xmin + xmax) / 2, (ymin + ymax) / 2


def parse_point(text: str) -> tuple[float, float] | None:
    """Model yanıtındaki ilk 'x, y' (0-1000) çiftini bulur."""
    m = re.search(r'"?x"?\s*[:=]\s*(-?\d+(?:\.\d+)?)\D+?"?y"?\s*[:=]\s*(-?\d+(?:\.\d+)?)', text)
    if not m:
        m = re.search(r"\(?\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*\)?", text)
    if not m:
        return None
    x, y = float(m.group(1)), float(m.group(2))
    return (x, y) if 0 <= x <= SCALE and 0 <= y <= SCALE else None


def to_screen(shot: Shot, x: float, y: float) -> tuple[int, int]:
    return round(shot.left + x / SCALE * shot.width), round(shot.top + y / SCALE * shot.height)


DESCRIBE_PROMPT = ("Bu, kullanıcının bilgisayar ekranından bir görüntü ({title}). Türkçe, kısa ve somut yanıtla; "
                   "gördüğün metinleri olduğu gibi aktar, emin olmadığın şeyi uydurma.\nSoru: {question}")
# İngilizce ve "label" alanlı biçim Gemma/Gemini'nin eğitimdeki algılama biçimi; Türkçe istemden belirgin daha isabetli.
LOCATE_PROMPT = ('Screenshot of a computer window ({title}). Detect "{target}". Output only JSON: '
                 '[{{"box_2d": [ymin, xmin, ymax, xmax], "label": "{target}"}}], coordinates normalized to 0-1000. '
                 'If it is not visible, output only {{"box_2d": null}}.')


FILLER = re.compile(r"\b(düğmesi|düğme|butonu|buton|bağlantısı|bağlantı|linki|simgesi|ikonu|alanı|kutusu|sekmesi|menüsü)\b")
UIA_IS_OFFSCREEN = 30022
TREE_SCOPE_DESCENDANTS = 4
_uia_client = None


def _clean(text: str) -> str:
    return " ".join(FILLER.sub(" ", text.casefold().replace("'", " ").replace('"', " ")).split())


def best_match(items: list[tuple[str, tuple[int, int, int, int]]], target: str):
    """(ad, (sol, üst, sağ, alt)) listesinden hedefe en uygun öğe: tam eşleşme > içerme (uzun ad önce)."""
    goal, best, best_score = _clean(target), None, (0, 0)
    if not goal:
        return None
    for name, rect in items:
        clean = _clean(name)
        if len(clean) < 2 or rect[2] <= rect[0] or rect[3] <= rect[1]:
            continue
        score = (2, len(clean)) if clean == goal else (1, len(clean)) if clean in goal or goal in clean else (0, 0)
        if score > best_score:
            best, best_score = (name, rect), score
    return best


def _uia():
    global _uia_client
    if _uia_client is None:
        import comtypes.client
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U
        _uia_client = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
    return _uia_client


def uia_items(hwnd: int) -> list[tuple[str, tuple[int, int, int, int]]]:
    """Penceredeki ekranda görünen, adı olan arayüz öğeleri."""
    import comtypes
    comtypes.CoInitialize()  # araçlar ayrı iş parçacığında çalışır
    uia = _uia()
    found = uia.ElementFromHandle(hwnd).FindAll(
        TREE_SCOPE_DESCENDANTS, uia.CreatePropertyCondition(UIA_IS_OFFSCREEN, False))
    items = []
    for i in range(found.Length):
        el = found.GetElement(i)
        r = el.CurrentBoundingRectangle
        if el.CurrentName:
            items.append((el.CurrentName, (r.left, r.top, r.right, r.bottom)))
    return items


def locate_by_name(target: str, area: str):
    win = target_window() if area == "window" else None
    if not win:
        return None
    try:
        return best_match(uia_items(win._hWnd), target)
    except Exception:  # noqa: BLE001 - UIA olmayan uygulamada görüntüye düşülür
        log.exception("UI Automation araması başarısız")
        return None


def describe(see, question: str, area: str = "window") -> str:
    shot = capture(area)
    answer = see(DESCRIBE_PROMPT.format(title=shot.title, question=question or "Ekranda ne var?"), shot.b64)
    return f"[{shot.title}] {answer}"


def locate(see, target: str, area: str = "window") -> str:
    match = locate_by_name(target, area)
    if match:
        name, (left, top, right, bottom) = match
        return (f"'{target}' bulundu: x={(left + right) // 2}, y={(top + bottom) // 2} (kesin; arayüz öğesi '{name}'). "
                "mouse_click ile tıklanabilir.")
    shot = capture(area)
    answer = see(LOCATE_PROMPT.format(title=shot.title, target=target), shot.b64)
    point = parse_box(answer)
    if not point:
        return f"'{target}' ekranda bulunamadı ({shot.title}). Model yanıtı: {answer[:200]}"
    x, y = to_screen(shot, *point)
    return (f"'{target}' bulundu: x={x}, y={y} (yaklaşık, görüntüden tahmin; tıkladıktan sonra look_at_screen ile "
            f"doğrula). Pencere: {shot.title}")

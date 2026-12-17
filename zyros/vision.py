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
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any

from zyros.ocr import AmbiguousTarget

log = logging.getLogger(__name__)
MAX_SIDE = {"window": 1280, "screen": 2048}
WDA_EXCLUDEFROMCAPTURE = 0x11
SCALE = 1000
JPEG_QUALITY = 85
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
MAX_UIA_SCAN = 1500
UIA_TIME_BUDGET = 1.5
MAX_LISTED_ELEMENTS = 60
MAX_SOM_MARKS = 45
CROP_MIN_SOURCE = 700

INTERACTIVE_TYPES: dict[int, str] = {
    50000: "düğme",
    50002: "onay kutusu",
    50003: "açılır liste",
    50004: "metin kutusu",
    50005: "bağlantı",
    50007: "liste öğesi",
    50011: "menü",
    50013: "seçenek",
    50015: "kaydırıcı",
    50018: "sekme",
    50024: "ağaç öğesi",
    50031: "düğme",
}
CONTROL_LABELS: dict[int, str] = {**INTERACTIVE_TYPES, 50020: "metin", 50006: "simge", 50030: "belge"}
INPUT_TYPES = frozenset({50004, 50003, 50030})  # Edit, ComboBox, Document
SEARCH_HINTS = ("ara", "arama", "search", "bul", "çal", "yaz", "mesaj", "adres", "giriş")
_dpi_initialized = False


@dataclass(frozen=True)
class Shot:
    b64: str
    left: int
    top: int
    width: int
    height: int
    title: str
    hwnd: int = 0
    raw_image: Any = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class UiElement:
    name: str
    rect: tuple[int, int, int, int]
    control_type: int = 0
    interactive: bool = True

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.rect
        return (l + r) // 2, (t + b) // 2

    @property
    def kind_tr(self) -> str:
        return CONTROL_LABELS.get(self.control_type, "öğe")


def _user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    u.GetSystemMetrics.argtypes = [ctypes.c_int]
    u.GetSystemMetrics.restype = ctypes.c_int
    return u


def ensure_dpi_aware() -> None:
    """Ölçekli ekranlarda koordinat kaymasını önlemek için DPI farkındalığını açar."""
    global _dpi_initialized
    if _dpi_initialized:
        return
    _dpi_initialized = True
    try:
        u = _user32()
        fn = getattr(u, "SetProcessDpiAwarenessContext", None)
        if fn is not None:
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = wintypes.BOOL
            if fn(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
                return
        u.SetProcessDPIAware()
    except Exception:
        log.debug("DPI farkındalığı ayarlanamadı", exc_info=True)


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


def clamp_box(win_box: tuple[int, int, int, int], bounds: tuple[int, int, int, int]) -> tuple[int, int, int, int] | None:
    """Pencere dikdörtgenini sanal ekran sınırlarına kırpar; çok küçükse None döner."""
    wl, wt, ww, wh = win_box
    vx, vy, vw, vh = bounds
    x1, y1 = max(wl, vx), max(wt, vy)
    x2, y2 = min(wl + ww, vx + vw), min(wt + wh, vy + vh)
    return (x1, y1, x2 - x1, y2 - y1) if x2 - x1 >= 20 and y2 - y1 >= 20 else None


def _virtual_bounds() -> tuple[int, int, int, int]:
    u = _user32()
    return (u.GetSystemMetrics(SM_XVIRTUALSCREEN), u.GetSystemMetrics(SM_YVIRTUALSCREEN),
            u.GetSystemMetrics(SM_CXVIRTUALSCREEN), u.GetSystemMetrics(SM_CYVIRTUALSCREEN))


def _encode_jpeg(image) -> str:
    if image.mode != "RGB":
        image = image.convert("RGB")
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _grab(area: str = "window") -> tuple[Any, int, int, int, int, str, int]:
    from PIL import ImageGrab
    ensure_dpi_aware()
    hide_own_windows()
    win = target_window() if area == "window" else None
    box = clamp_box((win.left, win.top, win.width, win.height), _virtual_bounds()) if win else None
    if win and box:
        left, top, width, height = box
        image = ImageGrab.grab(bbox=(left, top, left + width, top + height), all_screens=True)
        title = win.title
        hwnd = win._hWnd
    else:
        image = ImageGrab.grab()
        left, top = 0, 0
        width, height = image.size
        title = "tüm ekran"
        hwnd = 0
    return image, left, top, width, height, title, hwnd


def capture(area: str = "window") -> Shot:
    image, left, top, width, height, title, hwnd = _grab(area)
    thumb = image.copy()
    thumb.thumbnail((MAX_SIDE["window" if hwnd else "screen"],) * 2)
    return Shot(_encode_jpeg(thumb), left, top, width, height, title, hwnd, raw_image=image)


_NUM = r"(-?\d+(?:\.\d+)?)"
_BOX_RE = re.compile(r'box_2d"?\s*[:=]\s*\[\s*' + r"\s*,\s*".join([_NUM]*4) + r"\s*\]")


def parse_box_rect(text: str) -> tuple[float, float, float, float] | None:
    """box_2d [ymin, xmin, ymax, xmax] (0-1000) dikdörtgenini döndürür."""
    m = _BOX_RE.search(text)
    if not m or text.count("box_2d") != 1:
        return None
    ymin, xmin, ymax, xmax = (float(g) for g in m.groups())
    if not all(0 <= v <= SCALE for v in (ymin, xmin, ymax, xmax)) or ymax <= ymin or xmax <= xmin:
        return None
    return ymin, xmin, ymax, xmax


def parse_box(text: str) -> tuple[float, float] | None:
    """box_2d [ymin, xmin, ymax, xmax] (0-1000) kutusunun merkezini (x, y) döndürür."""
    rect = parse_box_rect(text)
    if rect is not None:
        ymin, xmin, ymax, xmax = rect
        return (xmin + xmax) / 2, (ymin + ymax) / 2
    return None if "box_2d" in text or "mark" in text.lower() else parse_point(text)


def parse_point(text: str) -> tuple[float, float] | None:
    """Model yanıtındaki tek 'x, y' (0-1000) çiftini bulur."""
    matches = re.findall(r'"?x"?\s*[:=]\s*' + _NUM + r'\s*,?\s*"?y"?\s*[:=]\s*' + _NUM, text)
    if not matches and not re.search(r'\b[xy]"?\s*[:=]', text):
        matches = re.findall(r"(?<![\d.,+-])" + _NUM + r"\s*,\s*" + _NUM + r"(?![\d.,])", text)
    if len(matches) != 1:
        return None
    x, y = map(float, matches[0])
    return (x, y) if 0 <= x <= SCALE and 0 <= y <= SCALE else None


def to_screen(shot: Shot, x: float, y: float) -> tuple[int, int]:
    px = min(shot.width - 1, max(0, round(x / SCALE * shot.width)))
    py = min(shot.height - 1, max(0, round(y / SCALE * shot.height)))
    return shot.left + px, shot.top + py


DESCRIBE_PROMPT = ("Bu, kullanıcının bilgisayar ekranından bir görüntü ({title}). Türkçe, kısa ve somut yanıtla; "
                   "gördüğün metinleri olduğu gibi aktar, emin olmadığın şeyi uydurma.\nSoru: {question}")
# İngilizce ve "label" alanlı biçim Gemma/Gemini'nin eğitimdeki algılama biçimi; Türkçe istemden belirgin daha isabetli.
LOCATE_PROMPT = ('Screenshot of a computer window ({title}). Detect "{target}". Output only JSON: '
                 '[{{"box_2d": [ymin, xmin, ymax, xmax], "label": "{target}"}}], coordinates normalized to 0-1000. '
                 'If it is not visible, output only {{"box_2d": null}}.')
SOM_LOCATE_PROMPT = (
    'Screenshot of a computer window ({title}) with numbered red boxes [1]..[{count}] on UI elements. '
    'Find "{target}". If it matches a numbered box, output ONLY JSON: {{"mark": <number>}}. '
    'If it is visible but NOT inside any numbered box, output ONLY JSON: '
    '[{{"box_2d": [ymin, xmin, ymax, xmax], "label": "{target}"}}] (0-1000). '
    'If it is not visible at all, output ONLY {{"box_2d": null}}.'
)
ZOOM_LOCATE_PROMPT = (
    'Zoomed high-resolution crop from a computer window ({title}). Locate the exact "{target}". '
    'Output only JSON: [{{"box_2d": [ymin, xmin, ymax, xmax], "label": "{target}"}}], '
    'coordinates normalized to 0-1000. If not visible, output only {{"box_2d": null}}.'
)


FILLER = re.compile(r"\b(düğmesi|düğme|butonu|buton|bağlantısı|bağlantı|linki|simgesi|ikonu|alanı|kutusu|sekmesi|menüsü)\b")
UIA_IS_OFFSCREEN = 30022
TREE_SCOPE_DESCENDANTS = 4
_uia_mod_lock = threading.Lock()
_uia_mod = None


def _clean(text: str) -> str:
    return " ".join(FILLER.sub(" ", text.casefold().replace("i\u0307", "i").replace("'", " ").replace('"', " ")).split())


def best_element(elements: list[UiElement], target: str, prefer_input: bool = False, *, strict=False) -> UiElement | None:
    """Öğe listesinden hedefe en uygun öğeyi seçer: tam eşleşme > tam sözcük, etkileşimli öncelikli."""
    goal, best, best_score = _clean(target), None, ()
    if not goal:
        return None
    tied = False
    for el in elements:
        clean = _clean(el.name)
        if len(clean) < 2 or el.rect[2] <= el.rect[0] or el.rect[3] <= el.rect[1]:
            continue
        if clean == goal:
            tier = 3
        elif re.search(rf"\b{re.escape(goal)}\b", clean):
            tier = 2
        else:
            continue
        input_bonus = 1 if (prefer_input and el.control_type in INPUT_TYPES) else 0
        score = (tier, input_bonus, int(el.interactive))
        if score > best_score:
            best, best_score, tied = el, score, False
        elif score == best_score and el.center != best.center:
            tied = True
    if tied:
        if strict:
            raise AmbiguousTarget(target)
        return None
    if best is None and prefer_input and goal in SEARCH_HINTS:
        edits = [
            e for e in elements
            if e.control_type == 50004 and (e.rect[2] - e.rect[0]) >= 40 and (e.rect[3] - e.rect[1]) >= 14
        ]
        edits = [e for e in edits if any(h in _clean(e.name).split() for h in (*SEARCH_HINTS, "çalmak"))]
        if len(edits) == 1:
            return edits[0]
        if len(edits) > 1 and strict:
            raise AmbiguousTarget(target)
    return best


def best_match(items: list[tuple[str, tuple[int, int, int, int]]], target: str):
    """(ad, (sol, üst, sağ, alt)) listesinden hedefe en uygun öğe: tam eşleşme > içerme (uzun ad önce)."""
    el = best_element([UiElement(name, rect, 0, True) for name, rect in items], target)
    return (el.name, el.rect) if el else None


def _uia_create():
    global _uia_mod
    import comtypes.client
    with _uia_mod_lock:
        if _uia_mod is None:
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as U
            _uia_mod = U
    return comtypes.client.CreateObject(_uia_mod.CUIAutomation, interface=_uia_mod.IUIAutomation)


def _uia_elements_in_apt(hwnd: int, include_unnamed: bool = False) -> list[UiElement]:
    uia = _uia_create()
    root = uia.ElementFromHandle(hwnd)
    if not root:
        return []
    rr = getattr(root, "CurrentBoundingRectangle", None)
    root_area = max((rr.right - rr.left) * (rr.bottom - rr.top), 1) if rr else 0
    found = root.FindAll(TREE_SCOPE_DESCENDANTS, uia.CreatePropertyCondition(UIA_IS_OFFSCREEN, False))
    limit = min(found.Length, MAX_UIA_SCAN)
    deadline = time.monotonic() + UIA_TIME_BUDGET
    raw: list[UiElement] = []
    for i in range(limit):
        if i & 63 == 0 and time.monotonic() > deadline:
            break
        el = found.GetElement(i)
        if not getattr(el, "CurrentIsEnabled", True):
            continue
        r = el.CurrentBoundingRectangle
        w, h = r.right - r.left, r.bottom - r.top
        if w < 4 or h < 4:
            continue
        ctype = int(getattr(el, "CurrentControlType", 0) or 0)
        interactive = (ctype in INTERACTIVE_TYPES) or (ctype == 0)
        name = (getattr(el, "CurrentName", "") or "").strip()
        if not name and not (include_unnamed and ctype in INTERACTIVE_TYPES):
            continue
        if root_area > 0 and w * h > 0.85 * root_area and ctype not in (50004, 50030):
            continue
        raw.append(UiElement(name, (r.left, r.top, r.right, r.bottom), ctype, interactive))
    dedup: dict[tuple[str, int, int], UiElement] = {}
    for el in raw:
        cx, cy = el.center
        key = (_clean(el.name), cx // 8, cy // 8)
        prev = dedup.get(key)
        el_area = (el.rect[2] - el.rect[0]) * (el.rect[3] - el.rect[1])
        if prev is None:
            dedup[key] = el
        else:
            prev_area = (prev.rect[2] - prev.rect[0]) * (prev.rect[3] - prev.rect[1])
            if (el.interactive, -el_area) > (prev.interactive, -prev_area):
                dedup[key] = el
    return list(dedup.values())


def uia_elements(hwnd: int, include_unnamed: bool = False) -> list[UiElement]:
    """Penceredeki ekranda görünen arayüz öğelerini döndürür."""
    import comtypes
    ensure_dpi_aware()
    comtypes.CoInitialize()  # araçlar ayrı iş parçacığında çalışır
    try:
        return _uia_elements_in_apt(hwnd, include_unnamed=include_unnamed)
    finally:
        comtypes.CoUninitialize()


def uia_items(hwnd: int) -> list[tuple[str, tuple[int, int, int, int]]]:
    """Penceredeki ekranda görünen, adı olan arayüz öğeleri."""
    return [(e.name, e.rect) for e in uia_elements(hwnd, include_unnamed=False)]


def _taskbar_hwnd() -> int:
    try:
        u = _user32()
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.FindWindowW.restype = wintypes.HWND
        return int(u.FindWindowW("Shell_TrayWnd", None) or 0)
    except Exception:
        return 0


def locate_by_name(target: str, area: str, prefer_input: bool = False):
    if area == "window":
        win = target_window()
        hwnd = win._hWnd if win else 0
    elif area == "screen":
        hwnd = _taskbar_hwnd()
    else:
        hwnd = 0
    if not hwnd:
        return None
    try:
        el = best_element(uia_elements(hwnd), target, prefer_input=prefer_input, strict=True)
        return (el.name, el.rect) if el else None
    except AmbiguousTarget:
        raise
    except Exception:  # noqa: BLE001 - UIA olmayan uygulamada görüntüye düşülür
        log.exception("UI Automation araması başarısız")
        return None


def list_elements(area: str = "window", filter_text: str = "") -> str:
    """Ekrandaki etkileşimli UIA öğelerini koordinatlarıyla listeler."""
    if area == "screen":
        hwnd, title = _taskbar_hwnd(), "Görev Çubuğu"
    else:
        win = target_window()
        hwnd, title = (win._hWnd, win.title) if win else (0, "pencere yok")
    if not hwnd:
        return f"Etkileşimli öğe listelenemedi ({title}). look_at_screen veya locate_on_screen kullan."
    try:
        elements = uia_elements(hwnd, include_unnamed=False)
    except Exception:  # noqa: BLE001
        log.exception("UI Automation listesi alınamadı")
        return f"Arayüz öğeleri okunamadı ({title}). look_at_screen veya locate_on_screen kullan."
    items = [e for e in elements if e.interactive and e.name]
    if not items:
        items = [e for e in elements if e.name]
    needle = _clean(filter_text)
    if needle:
        items = [e for e in items if needle in _clean(e.name)]
    if not items:
        return f"[{title}] Eşleşen arayüz öğesi bulunamadı. look_at_screen veya locate_on_screen kullan."
    items.sort(key=lambda e: (e.rect[1] // 16, e.rect[0]))
    total = len(items)
    shown = items[:MAX_LISTED_ELEMENTS]
    lines = [f"[{title}] {len(shown)}" + (f"/{total}" if total > len(shown) else "") + " etkileşimli öğe:"]
    for i, e in enumerate(shown, 1):
        cx, cy = e.center
        lines.append(f'[{i}] {e.kind_tr} "{e.name}" -> ({cx}, {cy})')
    return "\n".join(lines)


def parse_mark(text: str) -> int | None:
    if text.lower().count("mark") != 1 or "box_2d" in text:
        return None
    m = re.search(r'\bmark"?\s*[:=]\s*(\d{1,3})(?![\w.])', text, re.IGNORECASE)
    if not m:
        return None
    val = int(m.group(1))
    return val if val >= 1 else None


def select_som_elements(shot: Shot, elements: list[UiElement], limit: int = MAX_SOM_MARKS) -> list[UiElement]:
    """Set-of-Mark çizimi için pencere içindeki etkileşimli öğeleri seçer."""
    shot_area = max(shot.width * shot.height, 1)
    selected: list[UiElement] = []
    centers: list[tuple[int, int]] = []
    ordered = sorted(
        (e for e in elements if e.interactive),
        key=lambda e: (e.rect[1] // 16, e.rect[0]),
    )
    for e in ordered:
        l, t, r, b = e.rect
        w, h = r - l, b - t
        if w < 12 or h < 12 or w * h > 0.5 * shot_area:
            continue
        cx, cy = e.center
        if not (shot.left <= cx < shot.left + shot.width and shot.top <= cy < shot.top + shot.height):
            continue
        if any(abs(cx - px) < 14 and abs(cy - py) < 14 for px, py in centers):
            continue
        centers.append((cx, cy))
        selected.append(e)
        if len(selected) >= limit:
            break
    return selected


def annotate_som(image, shot: Shot, elements: list[UiElement]) -> tuple[Any, dict[int, UiElement]]:
    """Görüntüye numaralı [1..N] kutular çizer ve (yeni_görüntü, {numara: öğe}) döndürür."""
    from PIL import ImageDraw
    img = image.convert("RGB")
    draw = ImageDraw.Draw(img)
    sx = img.width / max(shot.width, 1)
    sy = img.height / max(shot.height, 1)
    marks: dict[int, UiElement] = {}
    for idx, el in enumerate(elements, 1):
        l, t, r, b = el.rect
        x1 = max(0, min(img.width - 2, round((l - shot.left) * sx)))
        y1 = max(0, min(img.height - 2, round((t - shot.top) * sy)))
        x2 = max(x1 + 2, min(img.width - 1, round((r - shot.left) * sx)))
        y2 = max(y1 + 2, min(img.height - 1, round((b - shot.top) * sy)))
        draw.rectangle((x1, y1, x2, y2), outline="#ff3b30", width=2)
        tag = str(idx)
        tw, th = 6 * len(tag) + 6, 13
        bx = max(0, min(img.width - tw - 1, x1))
        by = max(0, y1 - th if y1 >= th else y1)
        draw.rectangle((bx, by, bx + tw, by + th), fill="#111111")
        draw.text((bx + 3, by + 1), tag, fill="#ffea00")
        marks[idx] = el
    return img, marks


def _som_elements_for_shot(shot: Shot) -> list[UiElement]:
    if not shot.hwnd:
        return []
    try:
        return select_som_elements(shot, uia_elements(shot.hwnd, include_unnamed=True))
    except Exception:  # noqa: BLE001
        log.debug("SoM öğeleri alınamadı", exc_info=True)
        return []


def locate_by_ocr(shot: Shot, target: str) -> tuple[str, tuple[int, int, int, int]] | None:
    if shot.raw_image is None:
        return None
    try:
        from zyros import ocr
        lines = ocr.recognize_image(shot.raw_image, origin=(shot.left, shot.top), screen_size=(shot.width, shot.height))
        return ocr.find_text(lines, target, strict=True)
    except AmbiguousTarget:
        raise
    except Exception:  # noqa: BLE001
        log.debug("OCR konum araması başarısız", exc_info=True)
        return None


def read_text(area: str = "window", filter_text: str = "") -> str:
    """Ekrandaki metinleri Windows çevrimdışı OCR ile koordinatlı okur."""
    from zyros import ocr
    image, left, top, width, height, title, _ = _grab(area)
    lines = ocr.recognize_image(image, origin=(left, top), screen_size=(width, height))
    return ocr.format_lines(lines, title, filter_text)


def zoom_crop_box(
    shot: Shot,
    norm_x: float,
    norm_y: float,
    norm_box: tuple[float, float, float, float] | None = None,
) -> tuple[int, int, int, int]:
    """İlk kaba konum etrafında tam çözünürlüklü kırpma dikdörtgeni (sol, üst, genişlik, yükseklik) hesaplar."""
    cx, cy = to_screen(shot, norm_x, norm_y)
    cw = max(320, min(760, round(shot.width * 0.35)))
    ch = max(320, min(760, round(shot.height * 0.35)))
    if norm_box is not None:
        ymin, xmin, ymax, xmax = norm_box
        bw = round((xmax - xmin) / SCALE * shot.width * 2.2)
        bh = round((ymax - ymin) / SCALE * shot.height * 2.2)
        cw = max(cw, min(shot.width, bw))
        ch = max(ch, min(shot.height, bh))
    cw = min(cw, shot.width)
    ch = min(ch, shot.height)
    cl = max(shot.left, min(shot.left + shot.width - cw, cx - cw // 2))
    ct = max(shot.top, min(shot.top + shot.height - ch, cy - ch // 2))
    return cl, ct, cw, ch


def refine_with_zoom(
    see,
    shot: Shot,
    target: str,
    norm_x: float,
    norm_y: float,
    norm_box: tuple[float, float, float, float] | None = None,
) -> tuple[int, int] | None:
    """Büyük pencerede kaba tahmini tam çözünürlüklü kırpma üzerinde netleştirir."""
    if shot.raw_image is None or (shot.width < CROP_MIN_SOURCE and shot.height < CROP_MIN_SOURCE):
        return None
    cl, ct, cw, ch = zoom_crop_box(shot, norm_x, norm_y, norm_box)
    if cw >= shot.width * 0.85 and ch >= shot.height * 0.85:
        return None
    rw, rh = shot.raw_image.size
    sx, sy = rw / max(shot.width, 1), rh / max(shot.height, 1)
    px1 = max(0, round((cl - shot.left) * sx))
    py1 = max(0, round((ct - shot.top) * sy))
    px2 = min(rw, round((cl + cw - shot.left) * sx))
    py2 = min(rh, round((ct + ch - shot.top) * sy))
    if px2 - px1 < 20 or py2 - py1 < 20:
        return None
    crop_img = shot.raw_image.crop((px1, py1, px2, py2))
    answer2 = see(ZOOM_LOCATE_PROMPT.format(title=shot.title, target=target), _encode_jpeg(crop_img))
    point2 = parse_box(answer2)
    if not point2:
        return None
    return to_screen(Shot("", cl, ct, cw, ch, shot.title), *point2)


def describe(see, question: str, area: str = "window") -> str:
    shot = capture(area)
    answer = see(DESCRIBE_PROMPT.format(title=shot.title, question=question or "Ekranda ne var?"), shot.b64)
    return f"[{shot.title}] {answer}"


def resolve_target(see, target: str, area: str = "window", prefer_input: bool = False):
    if not _clean(target):
        return "HATA: Hedef adını belirtin."
    try:
        return _resolve_target(see, target, area, prefer_input)
    except AmbiguousTarget:
        return f"HATA: Birden fazla '{target}' bulundu. Hedefi daha açık belirtin."


def _resolve_target(
    see,
    target: str,
    area: str = "window",
    prefer_input: bool = False,
) -> tuple[int, int, str] | str:
    """Hedefi UIA → OCR → SoM → box_2d+zoom sırasıyla bulur; (x, y, kaynak) veya hata metni döndürür."""
    match = locate_by_name(target, area, prefer_input=True) if prefer_input else locate_by_name(target, area)
    if match:
        name, (left, top, right, bottom) = match
        return (left + right) // 2, (top + bottom) // 2, f"kesin; arayüz öğesi '{name}'"
    shot = capture(area)
    ocr_match = locate_by_ocr(shot, target)
    if ocr_match:
        text, (left, top, right, bottom) = ocr_match
        return (left + right) // 2, (top + bottom) // 2, f"kesin; OCR metni '{text}'"
    som_list = _som_elements_for_shot(shot)
    if som_list:
        from PIL import Image
        img = Image.open(io.BytesIO(base64.b64decode(shot.b64)))
        annotated_img, marks = annotate_som(img, shot, som_list)
        answer = see(
            SOM_LOCATE_PROMPT.format(title=shot.title, count=len(marks), target=target),
            _encode_jpeg(annotated_img),
        )
        mark_id = parse_mark(answer)
        if mark_id in marks:
            el = marks[mark_id]
            x, y = el.center
            desc = f" '{el.name}'" if el.name else ""
            return x, y, f"kesin; işaret #{mark_id} {el.kind_tr}{desc}"
    else:
        answer = see(LOCATE_PROMPT.format(title=shot.title, target=target), shot.b64)
    if re.search(r'\bmark"?\s*[:=]', answer, re.IGNORECASE):
        return "HATA: Görüntü modelinin işaret seçimi doğrulanamadı."
    norm_box = parse_box_rect(answer)
    point = parse_box(answer)
    if not point:
        return f"HATA: '{target}' ekranda bulunamadı ({shot.title}). Model yanıtı: {answer[:200]}"
    refined = refine_with_zoom(see, shot, target, point[0], point[1], norm_box)
    if refined:
        x, y = refined
        return x, y, f"yakınlaştırılmış görüntüden; pencere: {shot.title}"
    x, y = to_screen(shot, *point)
    return x, y, f"yaklaşık, görüntüden tahmin; pencere: {shot.title}"


def locate(see, target: str, area: str = "window") -> str:
    res = resolve_target(see, target, area, prefer_input=False)
    if isinstance(res, str):
        return res
    x, y, source = res
    if source.startswith("kesin"):
        return f"'{target}' bulundu: x={x}, y={y} ({source}). mouse_click ile tıklanabilir."
    return f"'{target}' bulundu: x={x}, y={y} ({source}; tıkladıktan sonra look_at_screen ile doğrula)."


def _foreground():
    user32 = _user32()
    user32.GetForegroundWindow.restype = wintypes.HWND
    return user32.GetForegroundWindow()


REGIONS = ("all", "left", "right", "top", "bottom")


def _region_bounds(win, region):
    x, y, w, h = win.left, win.top, win.width, win.height
    left = x + (w // 2 if region == "right" else 0)
    top = y + (h // 2 if region == "bottom" else 0)
    right = x + (w // 2 if region == "left" else w)
    bottom = y + (h // 2 if region == "top" else h)
    return left, top, right, bottom


def _window_at(x, y):
    user = _user32()
    user.WindowFromPoint.argtypes = [wintypes.POINT]
    user.WindowFromPoint.restype = wintypes.HWND
    user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetAncestor.restype = wintypes.HWND
    hwnd = user.WindowFromPoint(wintypes.POINT(x, y))
    return user.GetAncestor(hwnd, 2) if hwnd else None  # GA_ROOT


def _observe(win, target, region, prefer_input, deadline):
    from zyros import ocr
    bounds = _region_bounds(win, region)
    left, top, right, bottom = bounds
    try:
        items = uia_elements(win._hWnd)
    except Exception:
        log.debug("UIA okunamadı", exc_info=True)
        items = []
    matches = [e for e in items if left <= e.center[0] < right and top <= e.center[1] < bottom]
    el = best_element(matches, target, prefer_input, strict=True)
    if el:
        return el.name, el.rect, "UIA"
    if time.monotonic() >= deadline or _foreground() != win._hWnd:
        return None
    image, x, y, w, h, _, hwnd = _grab("window")
    remaining = deadline - time.monotonic()
    if hwnd != win._hWnd or remaining <= 0:
        return None
    lines = ocr.recognize_image(image, origin=(x, y), screen_size=(w, h), timeout=min(3, remaining))
    match = ocr.find_text(lines, target, strict=True, bounds=bounds)
    if match:
        return match[0], match[1], "OCR"
    return None


def _stable_target(target, region, timeout, cancel, prefer_input=False):
    if not isinstance(target, str) or not _clean(target) or region not in REGIONS:
        return "HATA: Geçerli hedef adı ve pencere bölgesi gerekli."
    if type(timeout) is not int or not 1 <= timeout <= 20:
        return "HATA: Bekleme süresi 1–20 saniye olmalı."
    cancel = cancel or threading.Event()
    deadline = time.monotonic() + timeout
    initial = _foreground()
    previous = None
    while not cancel.is_set() and time.monotonic() < deadline:
        win = target_window()
        if not initial or not win or win._hWnd != initial or _foreground() != initial:
            return "HATA: Beklenen pencere etkin değil."
        try:
            current = _observe(win, target, region, prefer_input, deadline)
        except AmbiguousTarget:
            return "HATA: Birden fazla eşleşme bulundu. Bölge veya daha açık bir ad belirtin."
        if cancel.is_set() or time.monotonic() >= deadline:
            break
        if _foreground() != initial:
            return "HATA: Beklerken pencere değişti."
        if current and current == previous:
            name, rect, source = current
            x, y = UiElement(name, rect).center
            if _window_at(x, y) == initial:
                return x, y, source
        previous = current
        cancel.wait(min(0.2, max(0, deadline - time.monotonic())))
    if cancel.is_set():
        return "HATA: Bekleme iptal edildi."
    return "HATA: Hedef süre içinde görünür ve sabit hale gelmedi."


def wait_for_element(target, region="all", timeout=8, cancel=None):
    found = _stable_target(target, region, timeout, cancel)
    if isinstance(found, str):
        return found
    x, y, source = found
    return f"'{target}' doğrulandı (x={x}, y={y}, {source}, {region})."


def _input_target(see, target, area, region, cancel, prefer_input):
    if area not in ("window", "screen") or (area == "screen" and region != "all"):
        return "HATA: Bölge seçimi yalnız pencere modunda kullanılabilir."
    if cancel and cancel.is_set():
        return "HATA: İşlem iptal edildi."
    initial = _foreground()
    if region == "all":
        res = resolve_target(see, target, area, prefer_input=prefer_input)
    else:
        res = _stable_target(target, region, 6, cancel, prefer_input)
    if isinstance(res, str):
        return res
    if not initial or initial != _foreground():
        return "HATA: Hedef aranırken etkin pencere değişti."
    x, y, source = res
    owner = _window_at(x, y)
    if not owner or (area == "window" and owner != initial):
        return "HATA: Hedef başka bir pencerenin altında veya ekran dışında."
    if cancel and cancel.is_set():
        return "HATA: İşlem iptal edildi."
    return x, y, source, owner


def click_element(see, target: str, area: str = "window", clicks: int = 1, button: str = "left",
                 region: str = "all", cancel=None) -> str:
    """Ekrandaki bir öğeyi otomatik bulup doğrudan tıklar."""
    import pyautogui
    res = _input_target(see, target, area, region, cancel, False)
    if isinstance(res, str):
        return res
    x, y, source, _ = res
    pyautogui.click(x, y, clicks=max(1, min(int(clicks), 3)), button=button)
    time.sleep(0.25)
    return f"'{target}' tıklandı: ({x}, {y}) ({source})."


def type_into(see, target: str, text: str, submit: bool = False, clear: bool = True, area: str = "window",
                 region: str = "all", cancel=None) -> str:
    """Ekrandaki arama/metin kutusunu bulup tıklar, temizler, metni yazar ve istenirse Enter'a basar."""
    import pyautogui
    res = _input_target(see, target, area, region, cancel, True)
    if isinstance(res, str):
        return res
    x, y, source, owner = res
    from zyros.tools import system as system_tools
    pyautogui.click(x, y)
    focused = _foreground()
    time.sleep(0.15)
    if focused != owner or focused != _foreground() or (cancel and cancel.is_set()):
        return "HATA: Yazmadan önce pencere değişti."
    if clear:
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.05)
        if focused != _foreground() or (cancel and cancel.is_set()):
            return "HATA: Seçim sırasında pencere değişti."
        pyautogui.press("backspace")
        time.sleep(0.05)
    if focused != _foreground() or (cancel and cancel.is_set()):
        return "HATA: Yazmadan önce pencere değişti."
    system_tools.type_text(text, submit=False)
    if submit:
        if focused != _foreground() or (cancel and cancel.is_set()):
            return "HATA: Metin yapıştırıldı ancak Enter gönderilmedi. Alanı kontrol edin."
        pyautogui.press("enter")
    return f"'{target}' alanına yazıldı ({x}, {y}) ({source})" + (" ve Enter'a basıldı." if submit else ".")

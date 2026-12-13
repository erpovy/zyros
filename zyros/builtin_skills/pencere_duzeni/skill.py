"""Açık pencereleri ekranın soluna, sağına, ortasına, tam ekranına, alt-üst veya dörtlü ızgaraya hizalar; küçültür veya kapatır."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

import pygetwindow


def _work_area() -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
        return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
    return 0, 0, 1920, 1040


def _find_win(query: str):
    q = (query or "").strip().lower()
    if not q:
        return None
    for w in pygetwindow.getAllWindows():
        t = (w.title or "").strip()
        if t and q in t.lower() and "zyros" not in t.lower():
            return w
    return None


def _place(win, x: int, y: int, w: int, h: int) -> None:
    try:
        if getattr(win, "isMinimized", False) or getattr(win, "isMaximized", False):
            win.restore()
    except Exception:
        pass
    try:
        win.moveTo(x, y)
        win.resizeTo(w, h)
    except Exception:
        hwnd = getattr(win, "_hWnd", None)
        if isinstance(hwnd, int) and hwnd:
            ctypes.windll.user32.MoveWindow(hwnd, x, y, w, h, True)
    try:
        win.activate()
    except Exception:
        hwnd = getattr(win, "_hWnd", None)
        if isinstance(hwnd, int) and hwnd:
            ctypes.windll.user32.BringWindowToTop(hwnd)
            ctypes.windll.user32.SetForegroundWindow(hwnd)


def run(layout: str, title: str, second_title: str = "", third_title: str = "", fourth_title: str = "") -> str:
    mode = (layout or "").strip().lower()
    win1 = _find_win(title)
    if not win1:
        return f"HATA: '{title}' içeren pencere bulunamadı."

    ax, ay, aw, ah = _work_area()
    half_w = aw // 2
    half_h = ah // 2

    if mode in ("sol", "left"):
        _place(win1, ax, ay, half_w, ah)
        return f"'{win1.title}' sol yarıya yerleştirildi."
    if mode in ("sag", "sağ", "right"):
        _place(win1, ax + half_w, ay, aw - half_w, ah)
        return f"'{win1.title}' sağ yarıya yerleştirildi."
    if mode in ("ortala", "center"):
        cw, ch = int(aw * 0.76), int(ah * 0.82)
        _place(win1, ax + (aw - cw) // 2, ay + (ah - ch) // 2, cw, ch)
        return f"'{win1.title}' ortaya hizalandı."
    if mode in ("kucult", "küçült", "minimize"):
        try:
            win1.minimize()
        except Exception:
            hwnd = getattr(win1, "_hWnd", None)
            if isinstance(hwnd, int) and hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 6)
        return f"'{win1.title}' simge durumuna küçültüldü."
    if mode in ("kapat", "close"):
        try:
            win1.close()
        except Exception:
            hwnd = getattr(win1, "_hWnd", None)
            if isinstance(hwnd, int) and hwnd:
                ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
        return f"'{win1.title}' kapatma isteği gönderildi."
    if mode in ("tam", "max", "maximize"):
        try:
            win1.maximize()
            win1.activate()
        except Exception:
            _place(win1, ax, ay, aw, ah)
        return f"'{win1.title}' tam ekran yapıldı."
    if mode in ("yan_yana", "split", "yanyana"):
        if not second_title or not second_title.strip():
            return "HATA: 'yan_yana' düzeni için second_title de verilmelidir."
        win2 = _find_win(second_title)
        if not win2:
            return f"HATA: '{second_title}' içeren ikinci pencere bulunamadı."
        _place(win1, ax, ay, half_w, ah)
        _place(win2, ax + half_w, ay, aw - half_w, ah)
        return f"'{win1.title}' sola, '{win2.title}' sağa hizalandı."
    if mode in ("ust_alt", "üst_alt", "vertical"):
        if not second_title or not second_title.strip():
            return "HATA: 'ust_alt' düzeni için second_title de verilmelidir."
        win2 = _find_win(second_title)
        if not win2:
            return f"HATA: '{second_title}' içeren ikinci pencere bulunamadı."
        _place(win1, ax, ay, aw, half_h)
        _place(win2, ax, ay + half_h, aw, ah - half_h)
        return f"'{win1.title}' üste, '{win2.title}' alta hizalandı."
    if mode in ("dortlu", "dörtlü", "grid"):
        queries = [q for q in (title, second_title, third_title, fourth_title) if q and q.strip()]
        slots = [
            (ax, ay, half_w, half_h),
            (ax + half_w, ay, aw - half_w, half_h),
            (ax, ay + half_h, half_w, ah - half_h),
            (ax + half_w, ay + half_h, aw - half_w, ah - half_h),
        ]
        placed: list[str] = []
        for idx, q in enumerate(queries[:4]):
            w = win1 if idx == 0 else _find_win(q)
            if w:
                _place(w, *slots[idx])
                placed.append(w.title)
        return f"Izgara düzenine yerleştirildi: {', '.join(placed)}"
    return "HATA: Geçersiz layout ('sol', 'sag', 'ortala', 'tam', 'kucult', 'kapat', 'yan_yana', 'ust_alt', 'dortlu')."

"""Açık pencereleri ekranın soluna, sağına, tam ekranına veya iki pencereyi yan yana hizalar."""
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


def run(layout: str, title: str, second_title: str = "") -> str:
    mode = (layout or "").strip().lower()
    win1 = _find_win(title)
    if not win1:
        return f"HATA: '{title}' içeren pencere bulunamadı."

    ax, ay, aw, ah = _work_area()
    half_w = aw // 2

    if mode in ("sol", "left"):
        _place(win1, ax, ay, half_w, ah)
        return f"'{win1.title}' sol yarıya yerleştirildi."
    if mode in ("sag", "sağ", "right"):
        _place(win1, ax + half_w, ay, aw - half_w, ah)
        return f"'{win1.title}' sağ yarıya yerleştirildi."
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
    return "HATA: layout değeri 'sol', 'sag', 'tam' veya 'yan_yana' olmalıdır."

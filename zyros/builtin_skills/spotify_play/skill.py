"""Spotify'da şarkı, sanatçı veya çalma listesi aratıp otomatik başlatır."""
from __future__ import annotations

import ctypes
import os
import time
from urllib.parse import quote

import pyautogui
import pygetwindow


def _activate_window(win) -> None:
    try:
        if getattr(win, "isMinimized", False):
            win.restore()
    except Exception:
        pass
    try:
        win.activate()
    except Exception:
        hwnd = getattr(win, "_hWnd", None)
        if isinstance(hwnd, int) and hwnd:
            try:
                ctypes.windll.user32.BringWindowToTop(hwnd)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass


def _find_spotify():
    for w in pygetwindow.getAllWindows():
        title = (w.title or "").strip()
        if "spotify" in title.lower():
            return w
    return None


def _find_play_button_uia(hwnd: int, win_bottom: int) -> tuple[int, int] | None:
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    try:
        uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
        uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=uia_mod.IUIAutomation)
        root = uia.ElementFromHandle(hwnd)
        cond = uia.CreatePropertyCondition(30003, 50000)  # ControlType == Button
        found = root.FindAll(4, cond)  # TreeScope_Descendants
        candidates: list[tuple[int, int, int, str]] = []
        max_y = win_bottom - 125  # Alt oynatıcı çubuğunu atla
        for i in range(min(found.Length, 150)):
            el = found.GetElement(i)
            name = (el.CurrentName or "").strip()
            low = name.lower()
            if not any(k in low for k in ("play", "oynat", "çal")):
                continue
            if any(k in low for k in ("pause", "duraklat", "önceki", "sonraki", "previous", "next")):
                continue
            r = el.CurrentBoundingRectangle
            if r.right <= r.left or r.bottom <= r.top or r.bottom > max_y:
                continue
            cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
            # En iyi sonuç kartındaki veya ilk şarkı satırındaki oynat düğmesini üstten seç
            candidates.append((cy, cx, r.right - r.left, name))
        if not candidates:
            return None
        candidates.sort()
        cy, cx, _, _ = candidates[0]
        return cx, cy
    except Exception:
        return None
    finally:
        comtypes.CoUninitialize()


def run(query: str) -> str:
    q = (query or "").strip()
    if not q:
        return "HATA: Şarkı veya sanatçı adı boş olamaz."

    os.startfile(f"spotify:search:{quote(q)}")
    win = None
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        win = _find_spotify()
        if win:
            break
        time.sleep(0.25)

    if not win:
        return f"Spotify'da '{q}' araması açıldı ama Spotify penceresi bulunamadı."

    _activate_window(win)
    time.sleep(2.0)

    hwnd = getattr(win, "_hWnd", 0)
    win_bottom = getattr(win, "top", 0) + getattr(win, "height", 800)
    pt = _find_play_button_uia(hwnd, win_bottom) if hwnd else None
    if pt:
        pyautogui.click(pt[0], pt[1])
        return f"Spotify'da '{q}' arandı ve oynatma başlatıldı."

    # UIA düğmesi bulunamazsa "En iyi sonuç" kartının ortasına tıkla / ilk parçaya çift tıkla
    left = getattr(win, "left", 0)
    top = getattr(win, "top", 0)
    width = getattr(win, "width", 1200)
    height = getattr(win, "height", 800)
    tx = left + int(width * 0.62)
    ty = top + int(height * 0.34)
    pyautogui.doubleClick(tx, ty)
    return f"Spotify'da '{q}' arandı ve ilk sonuç seçilerek çalma denendi."

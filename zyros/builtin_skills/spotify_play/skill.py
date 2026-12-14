"""Spotify'da şarkı, sanatçı veya çalma listesi aratıp otomatik başlatır."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import time
from urllib.parse import quote

import psutil
import pyautogui
import pygetwindow


def _pid_of(hwnd: int) -> int:
    try:
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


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
    title_match = None
    for w in pygetwindow.getAllWindows():
        title = (w.title or "").strip()
        if not title:
            continue
        width = getattr(w, "width", 0) or 0
        height = getattr(w, "height", 0) or 0
        if width < 200 or height < 200:
            continue
        hwnd = getattr(w, "_hWnd", 0)
        if hwnd:
            pid = _pid_of(hwnd)
            if pid:
                try:
                    if psutil.Process(pid).name().lower() == "spotify.exe":
                        return w
                except Exception:
                    pass
        if title_match is None and "spotify" in title.lower():
            title_match = w
    return title_match


def _find_play_button_uia(hwnd: int, rect: tuple[int, int, int, int], query: str = "") -> tuple[int, int] | None:
    import comtypes
    import comtypes.client

    win_left, win_top, win_width, win_height = rect
    win_bottom = win_top + win_height
    min_x = win_left + int(win_width * 0.18)
    min_y = win_top + 90
    max_y = win_bottom - 125
    q_words = [w for w in query.lower().split() if len(w) > 2]

    comtypes.CoInitialize()
    try:
        uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
        uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=uia_mod.IUIAutomation)
        root = uia.ElementFromHandle(hwnd)
        cond = uia.CreatePropertyCondition(30003, 50000)  # ControlType == Button
        found = root.FindAll(4, cond)  # TreeScope_Descendants
        candidates: list[tuple[int, int, int]] = []
        for i in range(min(found.Length, 180)):
            el = found.GetElement(i)
            name = (el.CurrentName or "").strip()
            low = name.lower()
            if not any(k in low for k in ("play", "oynat", "çal")):
                continue
            if any(k in low for k in ("pause", "duraklat", "önceki", "sonraki", "previous", "next")):
                continue
            r = el.CurrentBoundingRectangle
            if r.right <= r.left or r.bottom <= r.top:
                continue
            if r.left < min_x or r.top < min_y or r.bottom > max_y:
                continue
            cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
            q_hit = 0 if any(w in low for w in q_words) else 1
            candidates.append((q_hit, cy, cx))
        if not candidates:
            return None
        candidates.sort()
        _, cy, cx = candidates[0]
        return cx, cy
    except Exception:
        return None
    finally:
        comtypes.CoUninitialize()


def run(query: str) -> str:
    q = (query or "").strip()
    if not q:
        return "HATA: Şarkı veya sanatçı adı boş olamaz."

    uri = f"spotify:search:{quote(q)}"
    already_running = _find_spotify() is not None
    os.startfile(uri)

    win = None
    deadline = time.monotonic() + (5.0 if already_running else 10.0)
    while time.monotonic() < deadline:
        win = _find_spotify()
        if win:
            break
        time.sleep(0.25)

    if not win:
        return f"Spotify'da '{q}' araması açıldı ama Spotify penceresi bulunamadı."

    _activate_window(win)
    if not already_running:
        time.sleep(1.5)
        os.startfile(uri)
    time.sleep(1.0)

    hwnd = getattr(win, "_hWnd", 0)
    left = getattr(win, "left", 0)
    top = getattr(win, "top", 0)
    width = getattr(win, "width", 1200)
    height = getattr(win, "height", 800)
    rect = (left, top, width, height)

    pt = None
    if hwnd:
        for attempt in range(4):
            pt = _find_play_button_uia(hwnd, rect, q)
            if pt:
                break
            if attempt < 3:
                time.sleep(0.6)

    if pt:
        pyautogui.click(pt[0], pt[1])
        return f"Spotify'da '{q}' arandı ve oynatma başlatıldı."

    tx = left + int(width * 0.62)
    ty = top + int(height * 0.34)
    pyautogui.doubleClick(tx, ty)
    return f"Spotify'da '{q}' arandı ve ilk sonuç seçilerek çalma denendi."

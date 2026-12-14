"""Spotify'da şarkı/sanatçı/liste aratıp oynatır, çalan parçayı okur ve medya kontrollerini yönetir."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import re
import time
from urllib.parse import quote

import psutil
import pyautogui
import pygetwindow

WM_APPCOMMAND = 0x0319
APPCOMMAND_MEDIA_NEXTTRACK = 11
APPCOMMAND_MEDIA_PREVIOUSTRACK = 12
APPCOMMAND_MEDIA_PLAY_PAUSE = 14
SPOTIFY_URL_RE = re.compile(r"https?://open\.spotify\.com/(track|album|playlist|artist|episode|show)/([A-Za-z0-9]+)", re.I)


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
        cond = uia.CreatePropertyCondition(30003, 50000)
        found = root.FindAll(4, cond)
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


def _send_appcommand(win, cmd_id: int) -> bool:
    hwnd = getattr(win, "_hWnd", 0)
    if hwnd:
        try:
            ctypes.windll.user32.SendMessageW(hwnd, WM_APPCOMMAND, hwnd, cmd_id << 16)
            return True
        except Exception:
            pass
    return False


def _play_uri(uri: str, q_label: str) -> str:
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
        return f"Spotify'da '{q_label}' araması açıldı ama Spotify penceresi bulunamadı."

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
            pt = _find_play_button_uia(hwnd, rect, q_label)
            if pt:
                break
            if attempt < 3:
                time.sleep(0.6)

    if pt:
        pyautogui.click(pt[0], pt[1])
        return f"Spotify'da '{q_label}' arandı ve oynatma başlatıldı."

    tx = left + int(width * 0.62)
    ty = top + int(height * 0.34)
    pyautogui.doubleClick(tx, ty)
    return f"Spotify'da '{q_label}' arandı ve ilk sonuç seçilerek çalma denendi."


def run(query: str = "", action: str = "play", kind: str = "all") -> str:
    act = (action or "play").strip().lower()

    if act == "now_playing":
        win = _find_spotify()
        if not win:
            return "Spotify açık değil."
        title = (win.title or "").strip()
        if title.lower() in ("spotify", "spotify free", "spotify premium"):
            return "Spotify açık ama şu anda çalan bir parça yok (duraklatılmış)."
        return f"Şu anda Spotify'da çalan: {title}"

    if act in ("pause", "resume", "next", "prev"):
        win = _find_spotify()
        cmd_map = {
            "pause": (APPCOMMAND_MEDIA_PLAY_PAUSE, "playpause", "Spotify duraklatıldı."),
            "resume": (APPCOMMAND_MEDIA_PLAY_PAUSE, "playpause", "Spotify devam ettirildi."),
            "next": (APPCOMMAND_MEDIA_NEXTTRACK, "nexttrack", "Sonraki şarkıya geçildi."),
            "prev": (APPCOMMAND_MEDIA_PREVIOUSTRACK, "prevtrack", "Önceki şarkıya dönüldü."),
        }
        app_cmd, key_name, msg = cmd_map[act]
        if win and _send_appcommand(win, app_cmd):
            return msg
        pyautogui.press(key_name)
        return msg

    if act in ("like", "shuffle", "repeat"):
        win = _find_spotify()
        if not win:
            return "HATA: Spotify penceresi bulunamadı."
        _activate_window(win)
        time.sleep(0.2)
        if act == "like":
            pyautogui.hotkey("alt", "shift", "b")
            return "Spotify'da çalan parça beğenildi/kütüphaneye eklendi."
        if act == "shuffle":
            pyautogui.hotkey("ctrl", "s")
            return "Spotify karıştırma (shuffle) modu değiştirildi."
        pyautogui.hotkey("ctrl", "r")
        return "Spotify tekrar (repeat) modu değiştirildi."

    q = (query or "").strip()
    if not q:
        return "HATA: Şarkı veya sanatçı adı boş olamaz."

    m_url = SPOTIFY_URL_RE.search(q)
    if act == "open_uri" or m_url or q.lower().startswith("spotify:"):
        if m_url:
            uri = f"spotify:{m_url.group(1).lower()}:{m_url.group(2)}"
        elif q.lower().startswith("spotify:"):
            uri = q
        else:
            return f"HATA: Geçerli Spotify bağlantısı değil: {q}"
        return _play_uri(uri, q)

    if act != "play":
        return "HATA: Geçersiz action."

    k = (kind or "all").strip().lower()
    suffix = f" {k}" if k in ("track", "artist", "album", "playlist", "podcast") and k != "all" else ""
    uri = f"spotify:search:{quote(q + suffix)}"
    return _play_uri(uri, q)

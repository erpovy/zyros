"""Seç ve Sor: aktif penceredeki seçili metni panoyu bozmadan yakalar ve yerine yapıştırır."""
from __future__ import annotations

import logging
import time
from typing import Any

from zyros import prefs

log = logging.getLogger(__name__)


def saved_select_hotkey_enabled() -> bool:
    return bool(prefs.load().get("select_hotkey_enabled", True))


def _paste_clipboard() -> str:
    try:
        import pyperclip
        return str(pyperclip.paste() or "")
    except Exception:
        return ""


def _copy_clipboard(text: str) -> None:
    try:
        import pyperclip
        pyperclip.copy(text)
    except Exception:
        pass


def _send_hotkey(combo: str) -> None:
    try:
        import keyboard
        keyboard.send(combo)
        return
    except Exception:
        pass
    try:
        import pyautogui
        pyautogui.hotkey(*combo.split("+"))
    except Exception:
        pass


def capture_selection() -> dict[str, Any]:
    """Öndeki pencereden Ctrl+C ile seçili metni alır ve eski panoyu geri yükler."""
    hwnd = 0
    title = ""
    try:
        import pygetwindow
        win = pygetwindow.getActiveWindow()
        if win is not None:
            hwnd = int(getattr(win, "_hWnd", 0) or 0)
            title = str(getattr(win, "title", "") or "")
    except Exception:
        pass

    old_clip = _paste_clipboard()
    selected = ""
    try:
        _copy_clipboard("")
        time.sleep(0.08)
        _send_hotkey("ctrl+c")
        deadline = time.monotonic() + 0.35
        while time.monotonic() < deadline:
            cur = _paste_clipboard()
            if cur:
                selected = cur
                break
            time.sleep(0.03)
    finally:
        _copy_clipboard(old_clip)

    return {
        "ok": bool(selected.strip()),
        "text": selected.strip(),
        "window": title,
        "hwnd": hwnd,
    }


def replace_selection_in_window(hwnd: int, new_text: str) -> str:
    """Metni hedef pencereye Ctrl+V ile yapıştırır ve önceki panoyu geri yükler."""
    text = str(new_text or "")
    if not text:
        return "HATA: yapıştırılacak metin boş."
    if not hwnd:
        return "HATA: önce hedef pencerede metin seçip Seç ve Sor kısayolunu kullanın."
    try:
        import ctypes
        user32 = ctypes.windll.user32
        if not user32.IsWindow(hwnd):
            return "HATA: hedef pencere artık açık değil."
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.12)
        if user32.GetForegroundWindow() != hwnd:
            return "HATA: hedef pencere öne getirilemedi."
    except Exception as exc:
        log.debug("Hedef pencere odaklanamadı: %s", exc)
        return "HATA: hedef pencere öne getirilemedi."
    old_clip = _paste_clipboard()
    try:
        _copy_clipboard(text)
        time.sleep(0.05)
        if user32.GetForegroundWindow() != hwnd:
            return "HATA: yapıştırmadan önce pencere odağı değişti."
        _send_hotkey("ctrl+v")
        time.sleep(0.10)
    finally:
        _copy_clipboard(old_clip)
    return "Metin hedef pencereye yapıştırıldı."

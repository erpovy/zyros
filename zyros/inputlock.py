"""Zyros fare/klavye kullanırken kullanıcının fiziksel girdisini geçici olarak kilitler.

Yönetici izni gerekmez: düşük seviyeli klavye/fare kancaları (WH_KEYBOARD_LL, WH_MOUSE_LL)
fiziksel olayları yutar, programların gönderdiği (INJECTED bayraklı) olayları geçirir;
böylece pyautogui/keyboard ile yapılan tuş ve tıklamalar çalışmaya devam eder.

Güvenlik çıkışları:
  - Esc tuşuna 1,5 sn içinde 3 kez basmak kilidi açar.
  - Son kilitleme isteğinden MAX_SECONDS sonra kilit kendiliğinden açılır.
  - Ctrl+Alt+Del Windows tarafından her zaman işlenir (kancalanamaz).
"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes
from typing import Callable

log = logging.getLogger(__name__)

MAX_SECONDS = 120
ESC_PRESSES = 3
ESC_WINDOW = 1.5

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_KEYDOWN, WM_SYSKEYDOWN, WM_QUIT = 0x0100, 0x0104, 0x0012
VK_ESCAPE = 0x1B
LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


def _user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    u.SetWindowsHookExW.restype = wintypes.HHOOK
    u.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    u.CallNextHookEx.restype = LRESULT
    u.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    return u


class EscCounter:
    """Kısa sürede art arda gelen Esc basışlarını sayar (kilit açma çıkışı)."""

    def __init__(self) -> None:
        self.times: list[float] = []

    def press(self, now: float) -> bool:
        self.times = [t for t in self.times if now - t <= ESC_WINDOW] + [now]
        return len(self.times) >= ESC_PRESSES


class InputLock:
    def __init__(self, on_change: Callable[[bool], None] = lambda locked: None) -> None:
        self.on_change = on_change
        self._mutex = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self.deadline = 0.0
        self.overridden = False  # kullanıcı Esc ile açtıysa bu görev boyunca yeniden kilitlenmez

    @property
    def active(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def acquire(self) -> None:
        """Kilidi kurar ya da süresini uzatır."""
        with self._mutex:
            if self.overridden:
                return
            self.deadline = time.monotonic() + MAX_SECONDS
            if self.active:
                return
            ready = threading.Event()
            self._thread = threading.Thread(target=self._hook_loop, args=(ready,), name="inputlock", daemon=True)
            self._thread.start()
            ready.wait(2)
        threading.Thread(target=self._watchdog, name="inputlock-watchdog", daemon=True).start()

    def reset(self) -> None:
        """Yeni görev başında: kullanıcının Esc ile verdiği iptal kararını unutur."""
        self.overridden = False

    def release(self) -> None:
        with self._mutex:
            thread = self._thread
            tid = self._thread_id
            if thread is not None and thread.is_alive() and tid:
                _user32().PostThreadMessageW(tid, WM_QUIT, 0, 0)
            else:
                thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def _notify(self, locked: bool) -> None:
        # Kanca iş parçacığı asla bekletilmez; yoksa Windows kancayı zaman aşımına sokar.
        threading.Thread(target=self.on_change, args=(locked,), daemon=True).start()

    def _watchdog(self) -> None:
        while self.active:
            if time.monotonic() > self.deadline:
                log.info("Girdi kilidi süre dolduğu için açıldı.")
                self.release()
                return
            time.sleep(0.5)

    def _hook_loop(self, ready: threading.Event) -> None:
        user32 = _user32()
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._thread_id = kernel32.GetCurrentThreadId()
        esc = EscCounter()

        def keyboard_proc(code: int, wparam: int, lparam: int) -> int:
            if code == 0:
                info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if not info.flags & LLKHF_INJECTED:
                    if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN) and info.vkCode == VK_ESCAPE and esc.press(time.monotonic()):
                        self.overridden = True
                        user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
                    return 1  # fiziksel tuş yutulur
            return user32.CallNextHookEx(None, code, wparam, lparam)

        def mouse_proc(code: int, wparam: int, lparam: int) -> int:
            if code == 0:
                info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if not info.flags & LLMHF_INJECTED:
                    return 1  # fiziksel fare olayı yutulur
            return user32.CallNextHookEx(None, code, wparam, lparam)

        kb_cb, mouse_cb = HOOKPROC(keyboard_proc), HOOKPROC(mouse_proc)  # çöp toplayıcıdan korunur
        hooks = [user32.SetWindowsHookExW(WH_KEYBOARD_LL, kb_cb, None, 0),
                 user32.SetWindowsHookExW(WH_MOUSE_LL, mouse_cb, None, 0)]
        try:
            if not all(hooks):
                log.error("Girdi kilidi kurulamadı (hata %s).", ctypes.get_last_error())
                return
            self._notify(True)
            ready.set()
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            for hook in hooks:
                if hook:
                    user32.UnhookWindowsHookEx(hook)
            ready.set()
            self._thread_id = 0
            if all(hooks):
                self._notify(False)

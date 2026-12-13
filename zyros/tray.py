"""Windows sistem tepsisi (WinForms NotifyIcon) ve Windows başlangıç kaydı."""
from __future__ import annotations

import logging
import sys
import threading
import winreg
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE = "Zyros"


def autostart_command() -> str:
    """Windows açılışında konsolsuz çalışacak Zyros başlatma komutunu döndürür."""
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    target = pythonw if pythonw.is_file() else exe
    return f'"{target}" -m zyros'


def is_autostart_enabled() -> bool:
    """HKCU Run altında Zyros başlangıç kaydının varlığını denetler."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE)
            return bool(str(val).strip())
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    """Windows kullanıcı oturumu açılışında Zyros'u başlatma kaydını ekler veya siler."""
    try:
        if enabled:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH) as key:
                winreg.SetValueEx(key, AUTOSTART_VALUE, 0, winreg.REG_SZ, autostart_command())
            return True
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            try:
                winreg.DeleteValue(key, AUTOSTART_VALUE)
            except FileNotFoundError:
                pass
        return False
    except OSError:
        log.warning("Windows başlangıç ayarı güncellenemedi.", exc_info=True)
        return is_autostart_enabled()


def _create_tray_icon(drawing_mod):
    """Obsidian zemin üzerinde altın Zyros çember simgesi üretir."""
    try:
        bmp = drawing_mod.Bitmap(32, 32)
        g = drawing_mod.Graphics.FromImage(bmp)
        g.SmoothingMode = drawing_mod.Drawing2D.SmoothingMode.AntiAlias
        bg = drawing_mod.Color.FromArgb(255, 11, 11, 14)
        gold = drawing_mod.Color.FromArgb(255, 232, 197, 110)
        g.Clear(bg)
        pen = drawing_mod.Pen(gold, 2.5)
        g.DrawEllipse(pen, 4, 4, 24, 24)
        brush = drawing_mod.SolidBrush(gold)
        g.FillEllipse(brush, 12, 12, 8, 8)
        pen.Dispose()
        brush.Dispose()
        g.Dispose()
        return drawing_mod.Icon.FromHandle(bmp.GetHicon())
    except Exception:
        return drawing_mod.SystemIcons.Application


class TrayController:
    """WinForms NotifyIcon tabanlı sistem tepsisi denetleyicisi."""

    def __init__(
        self,
        title: str,
        on_show: Callable[[], None],
        on_wake: Callable[[], None],
        on_toggle_mic: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self.title = title
        self.on_show = on_show
        self.on_wake = on_wake
        self.on_toggle_mic = on_toggle_mic
        self.on_quit = on_quit
        self._ready = threading.Event()
        self._active = False
        self._thread: threading.Thread | None = None
        self._ctx = None
        self._icon = None

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> bool:
        if self._thread is not None:
            return self._active
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="tray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self._active

    def _run(self) -> None:
        try:
            import clr
            clr.AddReference("System.Windows.Forms")
            clr.AddReference("System.Drawing")
            import System.Drawing as sd
            import System.Windows.Forms as wf
        except Exception:
            log.debug("Sistem tepsisi kullanılamıyor.", exc_info=True)
            self._active = False
            self._ready.set()
            return

        icon = wf.NotifyIcon()
        icon.Text = self.title[:63]
        icon.Icon = _create_tray_icon(sd)

        menu = wf.ContextMenuStrip()
        show_item = menu.Items.Add("Zyros'u Göster")
        wake_item = menu.Items.Add("Uyandır (Dinle)")
        mic_item = menu.Items.Add("Mikrofonu Aç/Kapat")
        menu.Items.Add("-")
        quit_item = menu.Items.Add("Çıkış")

        def _dispatch(cb: Callable[[], None]) -> None:
            threading.Thread(target=cb, daemon=True).start()

        show_item.Click += lambda _s, _e: _dispatch(self.on_show)
        wake_item.Click += lambda _s, _e: _dispatch(self.on_wake)
        mic_item.Click += lambda _s, _e: _dispatch(self.on_toggle_mic)
        quit_item.Click += lambda _s, _e: _dispatch(self.on_quit)
        icon.DoubleClick += lambda _s, _e: _dispatch(self.on_show)

        icon.ContextMenuStrip = menu
        icon.Visible = True
        ctx = wf.ApplicationContext()
        self._icon = icon
        self._ctx = ctx
        self._active = True
        self._ready.set()
        try:
            wf.Application.Run(ctx)
        except Exception:
            log.debug("Tepsi döngüsü sonlandı.", exc_info=True)
        finally:
            self._active = False
            try:
                icon.Visible = False
                icon.Dispose()
            except Exception:
                pass
            try:
                menu.Dispose()
            except Exception:
                pass

    def stop(self) -> None:
        self._active = False
        icon = self._icon
        ctx = self._ctx
        if icon is not None:
            try:
                icon.Visible = False
            except Exception:
                pass
        if ctx is not None:
            try:
                ctx.ExitThread()
            except Exception:
                pass

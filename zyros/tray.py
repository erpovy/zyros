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
    if getattr(sys, "frozen", False):
        return f'"{exe}"'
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


def create_desktop_shortcut() -> str:
    """Masaüstüne Zyros Z simgeli kısayol (Zyros.lnk) oluşturur."""
    import subprocess
    from zyros.config import BUNDLE_DIR, IS_FROZEN
    if IS_FROZEN:
        target = Path(sys.executable).resolve()
        workdir = target.parent
        ico = target
        icon_loc = f"{target},0"
    else:
        root = Path(__file__).resolve().parent.parent
        target = root / "baslat.bat"
        workdir = root
        ico = BUNDLE_DIR / "zyros" / "hud" / "zyros.ico"
        if not ico.is_file():
            ico = root / "zyros" / "hud" / "zyros.ico"
        icon_loc = f"{ico},0" if ico.is_file() else ""
        if not target.is_file():
            return "HATA: baslat.bat bulunamadı."
    t_q = str(target).replace("'", "''")
    w_q = str(workdir).replace("'", "''")
    i_q = icon_loc.replace("'", "''")
    icon_line = f"$sc.IconLocation = '{i_q}'; " if i_q else ""
    ps = (
        "$desktop = [Environment]::GetFolderPath('Desktop'); "
        "$lnk = Join-Path $desktop 'Zyros.lnk'; "
        "$sh = New-Object -ComObject WScript.Shell; "
        "$sc = $sh.CreateShortcut($lnk); "
        f"$sc.TargetPath = '{t_q}'; "
        f"$sc.WorkingDirectory = '{w_q}'; "
        "$sc.Description = 'Zyros Sesli Asistan'; "
        f"{icon_line}"
        "$sc.Save(); "
        "$lnk"
    )
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, creationflags=no_win,
        )
        if proc.returncode == 0:
            return "Masaüstü kısayolu oluşturuldu (Zyros.lnk)."
        return f"Kısayol oluşturulamadı: {(proc.stderr or proc.stdout).strip()[:120]}"
    except Exception as exc:
        return f"Kısayol oluşturulamadı: {type(exc).__name__}"


def _create_tray_icon(drawing_mod):
    """Zyros.ico dosyasından veya programatik Z monogramından tepsi simgesi üretir."""
    from zyros.config import BUNDLE_DIR
    ico = BUNDLE_DIR / "zyros" / "hud" / "zyros.ico"
    if not ico.is_file():
        ico = Path(__file__).parent / "hud" / "zyros.ico"
    if ico.is_file():
        try:
            return drawing_mod.Icon(str(ico))
        except Exception:
            pass
    try:
        bmp = drawing_mod.Bitmap(32, 32)
        g = drawing_mod.Graphics.FromImage(bmp)
        g.SmoothingMode = drawing_mod.Drawing2D.SmoothingMode.AntiAlias
        bg = drawing_mod.Color.FromArgb(255, 11, 11, 14)
        gold = drawing_mod.Color.FromArgb(255, 232, 197, 110)
        g.Clear(bg)
        pen = drawing_mod.Pen(gold, 1.5)
        g.DrawRectangle(pen, 2, 2, 27, 27)
        brush = drawing_mod.SolidBrush(gold)
        pts = [
            drawing_mod.Point(9, 8), drawing_mod.Point(24, 8), drawing_mod.Point(24, 10),
            drawing_mod.Point(12, 22), drawing_mod.Point(24, 22), drawing_mod.Point(22, 24),
            drawing_mod.Point(8, 24), drawing_mod.Point(8, 22), drawing_mod.Point(20, 10),
            drawing_mod.Point(8, 10),
        ]
        g.FillPolygon(brush, pts)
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
        on_toggle_compact: Callable[[], None] | None = None,
    ) -> None:
        self.title = title
        self.on_show = on_show
        self.on_wake = on_wake
        self.on_toggle_mic = on_toggle_mic
        self.on_quit = on_quit
        self.on_toggle_compact = on_toggle_compact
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
        compact_item = menu.Items.Add("Mini Mod (Kayan Asistan)") if self.on_toggle_compact else None
        wake_item = menu.Items.Add("Uyandır (Dinle)")
        mic_item = menu.Items.Add("Mikrofonu Aç/Kapat")
        menu.Items.Add("-")
        quit_item = menu.Items.Add("Çıkış")

        def _dispatch(cb: Callable[[], None]) -> None:
            threading.Thread(target=cb, daemon=True).start()

        show_item.Click += lambda _s, _e: _dispatch(self.on_show)
        if compact_item is not None and self.on_toggle_compact is not None:
            compact_item.Click += lambda _s, _e: _dispatch(self.on_toggle_compact)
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

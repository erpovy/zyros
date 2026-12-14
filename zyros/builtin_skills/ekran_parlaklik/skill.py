"""Ekran parlaklığını (WMI + DDC/CI), Windows koyu/açık temasını, hazır profilleri ve monitör bilgisini yönetir."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import subprocess

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PRESETS: dict[str, tuple[int, str]] = {
    "gece": (20, "dark"),
    "sinema": (35, "dark"),
    "okuma": (65, "light"),
    "gunes": (100, "light"),
    "varsayilan": (75, "dark"),
}


class _PHYS_MON(ctypes.Structure):
    _fields_ = [("hPhysicalMonitor", wintypes.HANDLE), ("szPhysicalMonitorDescription", ctypes.c_wchar * 128)]


class _MON_INFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _ps(cmd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", f"[Console]::OutputEncoding=[Text.Encoding]::UTF8; {cmd}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=NO_WINDOW,
    )


def _ddc_get() -> int | None:
    try:
        user32 = ctypes.windll.user32
        dxva2 = ctypes.windll.dxva2
        found: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
        def cb(hmon, _hdc, _rect, _lparam):
            cnt = wintypes.DWORD()
            if dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hmon, ctypes.byref(cnt)) and cnt.value > 0:
                arr = (_PHYS_MON * cnt.value)()
                if dxva2.GetPhysicalMonitorsFromHMONITOR(hmon, cnt.value, arr):
                    mn, cur, mx = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
                    if dxva2.GetMonitorBrightness(arr[0].hPhysicalMonitor, ctypes.byref(mn), ctypes.byref(cur), ctypes.byref(mx)):
                        if mx.value > mn.value:
                            found.append(int(round((cur.value - mn.value) * 100 / (mx.value - mn.value))))
                    dxva2.DestroyPhysicalMonitors(cnt.value, arr)
            return True

        user32.EnumDisplayMonitors(0, 0, cb, 0)
        return found[0] if found else None
    except Exception:
        return None


def _ddc_set(target: int) -> bool:
    try:
        user32 = ctypes.windll.user32
        dxva2 = ctypes.windll.dxva2
        ok_any = False

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
        def cb(hmon, _hdc, _rect, _lparam):
            nonlocal ok_any
            cnt = wintypes.DWORD()
            if dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hmon, ctypes.byref(cnt)) and cnt.value > 0:
                arr = (_PHYS_MON * cnt.value)()
                if dxva2.GetPhysicalMonitorsFromHMONITOR(hmon, cnt.value, arr):
                    for i in range(cnt.value):
                        mn, cur, mx = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
                        if dxva2.GetMonitorBrightness(arr[i].hPhysicalMonitor, ctypes.byref(mn), ctypes.byref(cur), ctypes.byref(mx)) and mx.value > mn.value:
                            val = mn.value + int(round((mx.value - mn.value) * target / 100))
                            if dxva2.SetMonitorBrightness(arr[i].hPhysicalMonitor, val):
                                ok_any = True
                    dxva2.DestroyPhysicalMonitors(cnt.value, arr)
            return True

        user32.EnumDisplayMonitors(0, 0, cb, 0)
        return ok_any
    except Exception:
        return False


def _monitors_list() -> list[str]:
    mons: list[str] = []
    try:
        user32 = ctypes.windll.user32

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
        def cb(hmon, _hdc, _rect, _lparam):
            info = _MON_INFO()
            info.cbSize = ctypes.sizeof(_MON_INFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.rcMonitor
                w, h = r.right - r.left, r.bottom - r.top
                prim = " [Birincil]" if (info.dwFlags & 1) else ""
                mons.append(f"Ekran {len(mons) + 1}: {w}x{h}{prim}")
            return True

        user32.EnumDisplayMonitors(0, 0, cb, 0)
    except Exception:
        pass
    return mons


def _current_theme_value() -> int | None:
    proc = _ps("(Get-ItemProperty -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize' -Name AppsUseLightTheme -ErrorAction SilentlyContinue).AppsUseLightTheme")
    txt = proc.stdout.strip()
    return int(txt) if txt in ("0", "1") else None


def _read_brightness() -> int | None:
    cur = _ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction SilentlyContinue | Select-Object -First 1).CurrentBrightness")
    txt = cur.stdout.strip()
    if txt.isdigit():
        return int(txt)
    return _ddc_get()


def _apply_brightness(target_b: int) -> str:
    proc = _ps(
        "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | Select-Object -First 1; "
        f"Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={target_b}}} | Out-Null; 'OK'"
    )
    if proc.returncode == 0 and "OK" in proc.stdout:
        return f"Ekran parlaklığı %{target_b} yapıldı."
    if _ddc_set(target_b):
        return f"Harici monitör parlaklığı (DDC/CI) %{target_b} yapıldı."
    return "Bu monitör WMI veya DDC/CI üzerinden parlaklık değişimini desteklemiyor."


def _apply_theme(theme: str) -> str:
    t = theme.strip().lower()
    if t == "toggle":
        cur = _current_theme_value()
        t = "light" if cur == 0 else "dark"
    if t in ("dark", "koyu", "karanlık", "karanlik"):
        v, label = 0, "koyu"
    elif t in ("light", "açık", "acik", "aydınlık", "aydinlik"):
        v, label = 1, "açık"
    else:
        return "HATA: theme değeri 'dark', 'light' veya 'toggle' olmalıdır."
    proc = _ps(
        "$p = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize'; "
        f"Set-ItemProperty -Path $p -Name AppsUseLightTheme -Value {v}; "
        f"Set-ItemProperty -Path $p -Name SystemUsesLightTheme -Value {v}; 'OK'"
    )
    if proc.returncode == 0:
        return f"Windows teması {label} moda geçirildi."
    return f"Tema değiştirilemedi: {proc.stderr.strip()[:200]}"


def run(
    brightness: int | None = None,
    delta: int | None = None,
    theme: str | None = None,
    preset: str | None = None,
    night_light: bool = False,
    info: bool = False,
) -> str:
    results: list[str] = []

    if preset:
        key = preset.strip().lower()
        if key not in PRESETS:
            return f"HATA: Geçersiz preset. Kullanılabilir: {', '.join(PRESETS)}."
        b_val, t_val = PRESETS[key]
        results.append(f"'{key}' profili uygulandı:")
        results.append(_apply_brightness(b_val))
        results.append(_apply_theme(t_val))
        return " ".join(results)

    target_b: int | None = None
    if brightness is not None:
        target_b = max(0, min(int(brightness), 100))
    elif delta is not None:
        current_val = _read_brightness()
        if current_val is not None:
            target_b = max(0, min(current_val + int(delta), 100))
        else:
            results.append("Mevcut parlaklık okunamadı (harici monitör DDC/CI veya WMI desteklemiyor olabilir).")

    if target_b is not None:
        results.append(_apply_brightness(target_b))

    if theme is not None:
        res_t = _apply_theme(theme)
        if res_t.startswith("HATA:"):
            return res_t
        results.append(res_t)

    if night_light:
        os.startfile("ms-settings:nightlight")
        results.append("Windows Gece Işığı ayarları açıldı.")

    if info or not results:
        t_val = _current_theme_value()
        t_str = "Koyu" if t_val == 0 else ("Açık" if t_val == 1 else "Bilinmiyor")
        b_val = _read_brightness()
        b_str = f"%{b_val}" if b_val is not None else "Desteklenmiyor"
        mons = _monitors_list()
        mon_str = " | " + ", ".join(mons) if mons else ""
        return f"Tema: {t_str} | Parlaklık: {b_str}{mon_str}"

    return " ".join(results)

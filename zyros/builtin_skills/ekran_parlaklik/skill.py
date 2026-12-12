"""Ekran parlaklığını ve Windows koyu/açık temasını kontrol eder."""
from __future__ import annotations

import subprocess

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ps(cmd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", f"[Console]::OutputEncoding=[Text.Encoding]::UTF8; {cmd}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=NO_WINDOW,
    )


def run(brightness: int | None = None, theme: str | None = None) -> str:
    results: list[str] = []

    if brightness is not None:
        val = max(0, min(int(brightness), 100))
        proc = _ps(
            f"$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | Select-Object -First 1; "
            f"Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={val}}} | Out-Null; "
            f"'OK'"
        )
        if proc.returncode == 0 and "OK" in proc.stdout:
            results.append(f"Ekran parlaklığı %{val} yapıldı.")
        else:
            results.append("Bu monitör Windows WMI üzerinden parlaklık değişimini desteklemiyor (masaüstü harici ekran olabilir).")

    if theme is not None:
        t = theme.strip().lower()
        if t in ("dark", "koyu", "karanlık", "karanlik"):
            v, label = 0, "koyu"
        elif t in ("light", "açık", "acik", "aydınlık", "aydinlik"):
            v, label = 1, "açık"
        else:
            return "HATA: theme değeri 'dark' veya 'light' olmalıdır."
        proc = _ps(
            f"$p = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize'; "
            f"Set-ItemProperty -Path $p -Name AppsUseLightTheme -Value {v}; "
            f"Set-ItemProperty -Path $p -Name SystemUsesLightTheme -Value {v}; 'OK'"
        )
        if proc.returncode == 0:
            results.append(f"Windows teması {label} moda geçirildi.")
        else:
            results.append(f"Tema değiştirilemedi: {proc.stderr.strip()[:200]}")

    if not results:
        proc = _ps(
            "$p = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize'; "
            "$t = (Get-ItemProperty -Path $p -Name AppsUseLightTheme -ErrorAction SilentlyContinue).AppsUseLightTheme; "
            "$b = (Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction SilentlyContinue | Select-Object -First 1).CurrentBrightness; "
            "\"Tema=$(if ($t -eq 0) {'Koyu'} elseif ($t -eq 1) {'Açık'} else {'Bilinmiyor'}); Parlaklık=$(if ($null -ne $b) { \"$b%\" } else {'Desteklenmiyor'})\""
        )
        return proc.stdout.strip() or "Durum okunamadı."

    return " ".join(results)

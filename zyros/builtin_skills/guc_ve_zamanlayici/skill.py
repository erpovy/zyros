"""Güç yönetimi, saatli kapatma/yeniden başlatma, ekran kapatma/kilitleme, güç planı ve pil sağlığı."""
from __future__ import annotations

import ctypes
import datetime as dt
import re
import subprocess
import time

import psutil

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
POWER_PLANS = {
    "balanced": ("381b4222-f694-41f0-9685-ff5bb260df2e", "Dengeli"),
    "high_performance": ("8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c", "Yüksek Performans"),
    "power_saver": ("a1841308-3541-4fab-bc81-f71556f20b4a", "Güç Tasarrufu"),
}


def _run_shutdown(args: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=15, creationflags=NO_WINDOW,
    )
    return proc.returncode, ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()


def _delay_from_args(minutes: float, at_time: str) -> tuple[int, str] | str:
    if at_time and at_time.strip():
        m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", at_time)
        if not m:
            return "HATA: at_time HH:MM biçiminde olmalıdır (ör. '23:30')."
        hh, mm = int(m.group(1)), int(m.group(2))
        if hh > 23 or mm > 59:
            return "HATA: Geçersiz saat değeri."
        now = dt.datetime.now()
        target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if target <= now:
            target += dt.timedelta(days=1)
        sec = max(1, min(int((target - now).total_seconds()), 86400))
        return sec, f"{target:%H:%M} ({sec // 60} dk)"
    sec = max(0, min(int(round(float(minutes or 0) * 60)), 86400))
    return sec, f"{minutes:g} dk"


def _battery_report() -> str:
    bat = psutil.sensors_battery()
    if bat is None:
        return "Bu bilgisayarda pil algılanmadı (masaüstü sistem olabilir)."
    left = ""
    if not bat.power_plugged and bat.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN, -1, -2):
        h, rem = divmod(int(bat.secsleft), 3600)
        left = f" | Kalan süre: ~{h} sa {rem // 60} dk"
    health = ""
    rc, out = _run_shutdown([
        "powershell", "-NoProfile", "-NonInteractive", "-Command",
        "$d = (Get-CimInstance -Namespace root/WMI -ClassName BatteryStaticData -ErrorAction SilentlyContinue | Select-Object -First 1).DesignedCapacity; "
        "$f = (Get-CimInstance -Namespace root/WMI -ClassName BatteryFullChargedCapacity -ErrorAction SilentlyContinue | Select-Object -First 1).FullChargedCapacity; "
        "if ($d -gt 0 -and $f -gt 0) { [Math]::Round(($f / $d) * 100, 1) }"
    ])
    if rc == 0 and out:
        try:
            health = f" | Pil sağlığı: %{float(out.splitlines()[0].replace(',', '.')):.1f}"
        except ValueError:
            pass
    return f"Pil: %{bat.percent:.0f} ({'şarjda' if bat.power_plugged else 'pilde'}){left}{health}"


def _power_plan(plan: str) -> str:
    p = (plan or "").strip().lower()
    if p:
        if p not in POWER_PLANS:
            return "HATA: Geçersiz plan. Seçenekler: balanced, high_performance, power_saver."
        guid, label = POWER_PLANS[p]
        rc, out = _run_shutdown(["powercfg", "/setactive", guid])
        if rc == 0:
            return f"Güç planı '{label}' olarak ayarlandı."
        return f"HATA: Güç planı değiştirilemedi: {out}"
    _, active = _run_shutdown(["powercfg", "/getactivescheme"])
    _, all_plans = _run_shutdown(["powercfg", "/list"])
    return f"Etkin plan: {active}\n{all_plans}"


def run(action: str, minutes: float = 0, at_time: str = "", plan: str = "") -> str:
    act = (action or "").strip().lower()

    if act == "cancel":
        rc, out = _run_shutdown(["shutdown", "/a"])
        return "Zamanlanmış kapatma/yeniden başlatma iptal edildi." if rc == 0 else (out or "Aktif kapatma zamanlayıcısı yok.")

    if act == "lock":
        ctypes.windll.user32.LockWorkStation()
        return "Bilgisayar ekranı kilitlendi."

    if act == "display_off":
        ctypes.windll.user32.SendMessageW(0xFFFF, 0x0112, 0xF170, 2)
        return "Monitör ekranı kapatıldı."

    if act == "battery":
        return _battery_report()

    if act == "power_plan":
        return _power_plan(plan)

    if act == "uptime":
        boot_ts = psutil.boot_time()
        boot_dt = dt.datetime.fromtimestamp(boot_ts)
        up = dt.timedelta(seconds=int(max(0, time.time() - boot_ts)))
        _, wake = _run_shutdown(["powercfg", "/lastwake"])
        wake_line = " | ".join(ln.strip() for ln in wake.splitlines()[:4] if ln.strip())
        return f"Açılış: {boot_dt:%d.%m.%Y %H:%M} | Çalışma süresi: {up}" + (f"\nSon uyanma: {wake_line}" if wake_line else "")

    if act in ("shutdown", "restart"):
        parsed = _delay_from_args(minutes, at_time)
        if isinstance(parsed, str):
            return parsed
        delay_sec, label = parsed
        flag = "/s" if act == "shutdown" else "/r"
        rc, out = _run_shutdown(["shutdown", flag, "/t", str(delay_sec)])
        verb = "Kapatma" if act == "shutdown" else "Yeniden başlatma"
        done_msg = "Bilgisayar kapatılıyor." if act == "shutdown" else "Bilgisayar yeniden başlatılıyor."
        later_msg = "kapatılacak" if act == "shutdown" else "yeniden başlatılacak"
        if rc != 0:
            return f"HATA: {verb} başlatılamadı: {out}"
        return f"Bilgisayar {delay_sec} saniye ({label}) sonra {later_msg}." if delay_sec else done_msg

    if act == "sleep":
        ok = bool(ctypes.windll.powrprof.SetSuspendState(0, 0, 0))
        return "Bilgisayar uyku moduna geçirildi." if ok else "HATA: Uyku modu başlatılamadı."

    if act == "hibernate":
        ok = bool(ctypes.windll.powrprof.SetSuspendState(1, 0, 0))
        return "Bilgisayar hazırda bekletme moduna geçirildi." if ok else "HATA: Hazırda bekletme başlatılamadı."

    return "HATA: Geçersiz action. Kullanılabilir değerler: shutdown, restart, sleep, hibernate, cancel, lock, display_off, power_plan, battery, uptime."

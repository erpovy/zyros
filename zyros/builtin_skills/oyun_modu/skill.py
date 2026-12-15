"""Tek bir kullanıcı sürecini geçici olarak normal üstü önceliğe alır."""
import json
import os
from pathlib import Path

import psutil


def _change(proc, action):
    if not hasattr(psutil, "ABOVE_NORMAL_PRIORITY_CLASS"):
        return "HATA: Oyun önceliği Windows gerektiriyor."
    name = proc.name()
    own = psutil.Process()
    if (proc.username() != own.username() or proc.pid in {own.pid, own.ppid()}
            or name.casefold() in {"explorer.exe", "zyros.exe", "dwm.exe", "taskmgr.exe"}):
        return "HATA: Yalnızca kullanıcıya ait bir oyun sürecini seçin."
    root = Path(os.getenv("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    state = root / f"oyun-{proc.pid}-{int(proc.create_time() * 1000)}.json"
    current = proc.nice()
    boost = psutil.ABOVE_NORMAL_PRIORITY_CLASS
    allowed = {psutil.IDLE_PRIORITY_CLASS, psutil.BELOW_NORMAL_PRIORITY_CLASS, psutil.NORMAL_PRIORITY_CLASS}
    if action == "restore":
        if not state.is_file():
            return "HATA: Bu süreç için kaydedilmiş bir oyun ayarı yok."
        saved = json.loads(state.read_text(encoding="utf-8"))
        if saved["name"] != name or saved["original"] not in allowed or current != boost:
            return "HATA: Süreç veya öncelik değişmiş. İşlem yapılmadı."
        proc.nice(saved["original"])
        state.unlink()
        return f"{name} ({proc.pid}) önceki önceliğine döndü."
    if current not in allowed or state.exists():
        return "HATA: Oyun önceliği zaten yüksek veya kayıtlı. Önce durumu kontrol edin."
    root.mkdir(parents=True, exist_ok=True)
    with state.open("x", encoding="utf-8") as stream:
        json.dump({"name": name, "original": int(current)}, stream)
    try:
        proc.nice(boost)
    except psutil.Error:
        state.unlink()
        raise
    return f"{name} ({proc.pid}) normal üstü önceliğe alındı. Geri almak için aynı PID ile restore kullanın."


def run(action: str = "", pid: int = 0) -> str:
    if action not in ("status", "boost", "restore") or type(pid) is not int or pid < 0:
        return "HATA: Geçersiz işlem veya PID."
    try:
        if action == "status":
            output = f"CPU %{psutil.cpu_percent(interval=0.3)} • RAM %{psutil.virtual_memory().percent}"
            if pid:
                proc = psutil.Process(pid)
                priority = proc.nice()
                output += (f"\n{proc.name()} ({pid}) • {proc.memory_info().rss / 1024**2:.1f} MiB"
                           f" • Öncelik {getattr(priority, 'name', priority)}")
            return output
        if pid <= 4:
            return "HATA: Oyunun PID değerini belirtin."
        return _change(psutil.Process(pid), action)
    except (psutil.Error, OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        return f"HATA: Oyun işlemi tamamlanamadı ({type(exc).__name__})."

"""Bilgisayarı kapatma, yeniden başlatma, uyku, hazırda bekletme veya zamanlanmış kapatmayı iptal etme."""
from __future__ import annotations

import ctypes
import subprocess

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run_shutdown(args: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=15, creationflags=NO_WINDOW,
    )
    return proc.returncode, ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()


def run(action: str, minutes: float = 0) -> str:
    act = (action or "").strip().lower()
    delay_sec = max(0, min(int(round(float(minutes or 0) * 60)), 86400))

    if act == "cancel":
        rc, out = _run_shutdown(["shutdown", "/a"])
        return "Zamanlanmış kapatma/yeniden başlatma iptal edildi." if rc == 0 else (out or "Aktif kapatma zamanlayıcısı yok.")

    if act == "shutdown":
        rc, out = _run_shutdown(["shutdown", "/s", "/t", str(delay_sec)])
        if rc != 0:
            return f"HATA: Kapatma başlatılamadı: {out}"
        return f"Bilgisayar {delay_sec} saniye ({minutes:g} dk) sonra kapatılacak." if delay_sec else "Bilgisayar kapatılıyor."

    if act == "restart":
        rc, out = _run_shutdown(["shutdown", "/r", "/t", str(delay_sec)])
        if rc != 0:
            return f"HATA: Yeniden başlatma başlatılamadı: {out}"
        return f"Bilgisayar {delay_sec} saniye ({minutes:g} dk) sonra yeniden başlatılacak." if delay_sec else "Bilgisayar yeniden başlatılıyor."

    if act == "sleep":
        ok = bool(ctypes.windll.powrprof.SetSuspendState(0, 0, 0))
        return "Bilgisayar uyku moduna geçirildi." if ok else "HATA: Uyku modu başlatılamadı."

    if act == "hibernate":
        ok = bool(ctypes.windll.powrprof.SetSuspendState(1, 0, 0))
        return "Bilgisayar hazırda bekletme moduna geçirildi." if ok else "HATA: Hazırda bekletme başlatılamadı."

    return "HATA: Geçersiz action. Kullanılabilir değerler: shutdown, restart, sleep, hibernate, cancel."

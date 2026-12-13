"""Çalışan uygulamaları/süreçleri listeler, arar, TCP portunu kullanan süreci bulur veya uygulamayı kapatır."""
from __future__ import annotations

import os
import psutil

PROTECTED_NAMES = {
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "svchost.exe",
    "dwm.exe", "explorer.exe",
}


def _protected_pids() -> set[int]:
    pids = {0, 4, os.getpid()}
    try:
        me = psutil.Process(os.getpid())
        for parent in me.parents():
            pids.add(parent.pid)
    except Exception:
        pass
    return pids


def run(
    action: str = "list",
    name: str = "",
    pid: int | None = None,
    port: int | None = None,
    force: bool = False,
    top_n: int = 10,
) -> str:
    act = (action or "list").strip().lower()
    limit = max(1, min(int(top_n or 10), 25))

    if act == "list":
        rows: list[tuple[float, str, int]] = []
        for proc in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                mem = proc.info["memory_info"]
                mb = (mem.rss / (1024 ** 2)) if mem else 0.0
                if mb >= 10:
                    rows.append((mb, proc.info["name"] or "?", proc.info["pid"]))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        rows.sort(reverse=True)
        if not rows:
            return "Listelenecek süreç bulunamadı."
        return "En çok bellek kullanan uygulamalar:\n" + "\n".join(
            f"- {pname} (PID {p}): {mb:.0f} MB" for mb, pname, p in rows[:limit]
        )

    if act == "find":
        q = (name or "").strip().lower()
        if not q:
            return "HATA: Aranacak uygulama adı belirtilmelidir."
        hits: list[str] = []
        for proc in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                pname = proc.info["name"] or ""
                if q in pname.lower():
                    mem = proc.info["memory_info"]
                    mb = (mem.rss / (1024 ** 2)) if mem else 0.0
                    hits.append(f"- {pname} (PID {proc.info['pid']}): {mb:.0f} MB")
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return "\n".join(hits[:limit]) if hits else f"'{name}' ile eşleşen çalışan süreç bulunamadı."

    if act == "port":
        if port is None or int(port) < 1 or int(port) > 65535:
            return "HATA: Geçerli bir port numarası (1-65535) verin."
        target_port = int(port)
        matches: list[str] = []
        seen_pids: set[int] = set()
        try:
            conns = psutil.net_connections(kind="inet")
        except psutil.AccessDenied:
            conns = []
            for proc in psutil.process_iter(["pid", "name"]):
                try:
                    for c in proc.net_connections(kind="inet"):
                        if c.laddr and c.laddr.port == target_port:
                            seen_pids.add(proc.pid)
                            matches.append(f"- Port {target_port}: {proc.info['name']} (PID {proc.pid}, {c.status})")
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        for c in conns:
            if c.laddr and c.laddr.port == target_port and c.pid:
                if c.pid in seen_pids:
                    continue
                seen_pids.add(c.pid)
                try:
                    pname = psutil.Process(c.pid).name()
                except Exception:
                    pname = "?"
                matches.append(f"- Port {target_port}: {pname} (PID {c.pid}, {c.status})")
        return "\n".join(matches) if matches else f"Port {target_port} şu anda hiçbir süreç tarafından kullanılmıyor."

    if act == "close":
        protected = _protected_pids()
        targets: list[psutil.Process] = []
        if pid is not None:
            t_pid = int(pid)
            if t_pid in protected:
                return f"HATA: Kritik veya etkin süreç kapatılamaz (PID {t_pid})."
            try:
                p = psutil.Process(t_pid)
                if (p.name() or "").lower() in PROTECTED_NAMES:
                    return f"HATA: Korumalı sistem süreci kapatılamaz ({p.name()})."
                targets.append(p)
            except psutil.NoSuchProcess:
                return f"HATA: PID {t_pid} bulunamadı."
        elif name and name.strip():
            q = name.strip().lower()
            if q in PROTECTED_NAMES or "zyros" in q:
                return f"HATA: Korumalı süreç kapatılamaz ({name})."
            for proc in psutil.process_iter(["pid", "name"]):
                try:
                    pname = (proc.info["name"] or "").lower()
                    if proc.pid in protected or pname in PROTECTED_NAMES:
                        continue
                    if q in pname:
                        targets.append(proc)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        else:
            return "HATA: Kapatmak için name veya pid verilmelidir."

        if not targets:
            return f"Kapatılacak eşleşen süreç bulunamadı ({name or pid})."
        closed: list[str] = []
        errors: list[str] = []
        for p in targets[:10]:
            try:
                label = f"{p.name()} (PID {p.pid})"
                p.kill() if force else p.terminate()
                closed.append(label)
            except Exception as exc:
                errors.append(f"PID {p.pid}: {type(exc).__name__}")
        msg = "Kapatıldı: " + ", ".join(closed) if closed else "Hiçbir süreç kapatılamadı."
        if errors:
            msg += " | Hatalar: " + ", ".join(errors)
        return msg

    return "HATA: Geçersiz action. Kullanılabilir değerler: list, find, close, port."

"""Çalışan uygulamalar, gruplanmış bellek özeti, TCP portları, süreç ağacı, kurulu programlar ve servisler."""
from __future__ import annotations

from collections import defaultdict
import datetime as dt
import os
import winreg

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


def _port_holders(target_port: int | None = None) -> list[tuple[int, str, int, str]]:
    rows: list[tuple[int, str, int, str]] = []
    seen: set[tuple[int, int]] = set()
    try:
        conns = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, OSError, RuntimeError):
        conns = []
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                for c in proc.net_connections(kind="inet"):
                    if not c.laddr:
                        continue
                    if target_port is not None and c.laddr.port != target_port:
                        continue
                    if target_port is None and c.status != psutil.CONN_LISTEN:
                        continue
                    key = (c.laddr.port, proc.pid)
                    if key not in seen:
                        seen.add(key)
                        rows.append((c.laddr.port, proc.info["name"] or "?", proc.pid, c.status))
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError, RuntimeError):
                continue
        return sorted(rows)

    for c in conns:
        if not c.laddr or not c.pid:
            continue
        if target_port is not None and c.laddr.port != target_port:
            continue
        if target_port is None and c.status != psutil.CONN_LISTEN:
            continue
        key = (c.laddr.port, c.pid)
        if key in seen:
            continue
        seen.add(key)
        try:
            pname = psutil.Process(c.pid).name()
        except Exception:
            pname = "?"
        rows.append((c.laddr.port, pname, c.pid, c.status))
    return sorted(rows)


def _installed_programs(query: str, limit: int) -> str:
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    q = (query or "").strip().lower()
    seen: dict[str, str] = {}
    for hive, sub in roots:
        try:
            with winreg.OpenKey(hive, sub) as key:
                count = winreg.QueryInfoKey(key)[0]
                for idx in range(count):
                    try:
                        subname = winreg.EnumKey(key, idx)
                        with winreg.OpenKey(key, subname) as item:
                            dname, _ = winreg.QueryValueEx(item, "DisplayName")
                            dname = str(dname).strip()
                            if not dname or (q and q not in dname.lower()):
                                continue
                            try:
                                ver, _ = winreg.QueryValueEx(item, "DisplayVersion")
                            except OSError:
                                ver = ""
                            seen.setdefault(dname, str(ver).strip())
                    except OSError:
                        continue
        except OSError:
            continue
    if not seen:
        return f"'{query}' ile eşleşen kurulu program bulunamadı." if q else "Kurulu program bulunamadı."
    items = sorted(seen.items(), key=lambda x: x[0].lower())[:limit]
    lines = [f"- {dn}" + (f" (v{v})" if v else "") for dn, v in items]
    return f"Kurulu programlar ({len(items)}/{len(seen)}):\n" + "\n".join(lines)


def _process_tree(name: str, pid: int | None) -> str:
    proc: psutil.Process | None = None
    if pid is not None:
        try:
            proc = psutil.Process(int(pid))
        except psutil.NoSuchProcess:
            return f"HATA: PID {pid} bulunamadı."
    elif name and name.strip():
        q = name.strip().lower()
        for p in psutil.process_iter(["pid", "name"]):
            if q in (p.info["name"] or "").lower():
                proc = p
                break
        if proc is None:
            return f"HATA: '{name}' ile eşleşen süreç bulunamadı."
    else:
        return "HATA: İncelemek için name veya pid verilmelidir."

    try:
        with proc.oneshot():
            pname = proc.name()
            mem_mb = proc.memory_info().rss / (1024 ** 2)
            threads = proc.num_threads()
            created = dt.datetime.fromtimestamp(proc.create_time()).strftime("%d.%m %H:%M")
            exe = ""
            cmd = ""
            ppid = proc.ppid()
            try:
                exe = proc.exe()
                cmd = " ".join(proc.cmdline())[:180]
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                pass
            children = proc.children()
            ports = []
            try:
                ports = sorted({c.laddr.port for c in proc.net_connections(kind="inet") if c.laddr})[:10]
            except (psutil.AccessDenied, psutil.NoSuchProcess, OSError, RuntimeError):
                pass
        lines = [
            f"Süreç: {pname} (PID {proc.pid}, Üst PID {ppid})",
            f"Bellek: {mem_mb:.1f} MB | Thread: {threads} | Başlangıç: {created}",
        ]
        if exe:
            lines.append(f"Yol: {exe}")
        if cmd:
            lines.append(f"Komut: {cmd}")
        if ports:
            lines.append("Portlar: " + ", ".join(str(p) for p in ports))
        if children:
            lines.append("Alt süreçler: " + ", ".join(f"{c.name()}({c.pid})" for c in children[:8]))
        return "\n".join(lines)
    except Exception as exc:
        return f"HATA: Süreç bilgisi okunamadı: {exc}"


def _close_processes(targets: list[psutil.Process], protected: set[int], force: bool) -> str:
    closed: list[str] = []
    errors: list[str] = []
    for p in targets[:10]:
        try:
            pname = (p.name() or "").lower()
            if p.pid in protected or pname in PROTECTED_NAMES or "zyros" in pname:
                errors.append(f"PID {p.pid} korumalı")
                continue
            label = f"{p.name()} (PID {p.pid})"
            p.kill() if force else p.terminate()
            closed.append(label)
        except Exception as exc:
            errors.append(f"PID {p.pid}: {type(exc).__name__}")
    msg = "Kapatıldı: " + ", ".join(closed) if closed else "Hiçbir süreç kapatılamadı."
    if errors:
        msg += " | Hatalar: " + ", ".join(errors)
    return msg


def run(
    action: str = "list",
    name: str = "",
    pid: int | None = None,
    port: int | None = None,
    force: bool = False,
    grouped: bool = False,
    top_n: int = 10,
) -> str:
    act = (action or "list").strip().lower()
    limit = max(1, min(int(top_n or 10), 30))

    if act == "list":
        if grouped:
            sums: dict[str, list[float | int]] = defaultdict(lambda: [0.0, 0])
            for proc in psutil.process_iter(["name", "memory_info"]):
                try:
                    mem = proc.info["memory_info"]
                    mb = (mem.rss / (1024 ** 2)) if mem else 0.0
                    pname = proc.info["name"] or "?"
                    sums[pname][0] += mb
                    sums[pname][1] += 1
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            ranked = sorted(((v[0], k, int(v[1])) for k, v in sums.items() if v[0] >= 10), reverse=True)
            if not ranked:
                return "Listelenecek süreç bulunamadı."
            return "En çok bellek kullanan uygulamalar (gruplanmış):\n" + "\n".join(
                f"- {pname} ({cnt} süreç): {mb:.0f} MB" for mb, pname, cnt in ranked[:limit]
            )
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
        holders = _port_holders(target_port)
        if not holders:
            return f"Port {target_port} şu anda hiçbir süreç tarafından kullanılmıyor."
        return "\n".join(f"- Port {p}: {pn} (PID {pid_v}, {st})" for p, pn, pid_v, st in holders)

    if act == "ports":
        holders = _port_holders(None)
        if not holders:
            return "Dinlenen (LISTEN) TCP portu bulunamadı."
        return "Dinlenen TCP portları:\n" + "\n".join(
            f"- :{p} -> {pn} (PID {pid_v})" for p, pn, pid_v, _ in holders[:limit]
        )

    if act == "kill_port":
        if port is None or int(port) < 1 or int(port) > 65535:
            return "HATA: Geçerli bir port numarası (1-65535) verin."
        holders = _port_holders(int(port))
        if not holders:
            return f"Port {port} üzerinde çalışan süreç bulunamadı."
        protected = _protected_pids()
        targets: list[psutil.Process] = []
        for _, _, p_id, _ in holders:
            if p_id in protected:
                return f"HATA: Kritik veya etkin süreç kapatılamaz (PID {p_id})."
            try:
                targets.append(psutil.Process(p_id))
            except psutil.NoSuchProcess:
                continue
        return _close_processes(targets, protected, force)

    if act == "tree":
        return _process_tree(name, pid)

    if act == "installed":
        return _installed_programs(name, limit)

    if act == "services":
        q = (name or "").strip().lower()
        svcs: list[str] = []
        for svc in psutil.win_service_iter():
            try:
                info = svc.as_dict()
                sname = info.get("name", "")
                dname = info.get("display_name", "")
                if q and q not in sname.lower() and q not in dname.lower():
                    continue
                svcs.append(f"- {sname} ({info.get('status', '?')}): {dname}")
                if len(svcs) >= limit:
                    break
            except Exception:
                continue
        return "Windows servisleri:\n" + "\n".join(svcs) if svcs else "Eşleşen Windows servisi bulunamadı."

    if act == "close":
        protected = _protected_pids()
        targets = []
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
        return _close_processes(targets, protected, force)

    return "HATA: Geçersiz action. Kullanılabilir değerler: list, find, close, port, ports, kill_port, tree, installed, services."

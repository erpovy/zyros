"""CPU, RAM, disk, pil, GPU, canlı ağ/disk G/Ç hızı, başlangıç programları ve sistem sağlığı uyarıları."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import platform
import subprocess
import time

import psutil

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _gpu_summary() -> str | None:
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,temperature.gpu,memory.used,memory.total,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, creationflags=NO_WINDOW,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
            if len(parts) >= 5:
                name, temp, used, total, util = parts[:5]
                return f"{name}: %{util} yük, {temp}°C, VRAM {float(used)/1024:.1f}/{float(total)/1024:.1f} GB"
    except Exception:
        pass
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Name)"],
            capture_output=True, text=True, timeout=4, creationflags=NO_WINDOW,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().splitlines()[0]
    except Exception:
        pass
    return None


def _dir_size_mb(folder: Path, limit: int = 3000) -> float:
    total = 0
    seen = 0
    if not folder.is_dir():
        return 0.0
    for root, _, files in os.walk(folder):
        for fname in files:
            seen += 1
            if seen > limit:
                return total / (1024 ** 2)
            try:
                total += (Path(root) / fname).stat().st_size
            except OSError:
                continue
    return total / (1024 ** 2)


def _alerts() -> list[str]:
    warns: list[str] = []
    vm = psutil.virtual_memory()
    if vm.percent >= 85:
        warns.append(f"Yüksek RAM kullanımı (%{vm.percent:.0f})")
    for p in psutil.disk_partitions():
        if "cdrom" in p.opts:
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
            if u.percent >= 90:
                warns.append(f"{p.device} diski dolmak üzere (%{u.percent:.0f} dolu, {u.free // (1024**3)} GB boş)")
        except OSError:
            continue
    bat = psutil.sensors_battery()
    if bat is not None and not bat.power_plugged and bat.percent <= 15:
        warns.append(f"Düşük pil (%{bat.percent:.0f})")
    gpu = _gpu_summary() or ""
    if "°C" in gpu:
        try:
            temp = int(gpu.split("°C")[0].rsplit(",", 1)[-1].strip())
            if temp >= 83:
                warns.append(f"Yüksek GPU sıcaklığı ({temp}°C)")
        except ValueError:
            pass
    return warns


def _hardware_info() -> str:
    vm = psutil.virtual_memory()
    freq = psutil.cpu_freq()
    freq_s = f" @ {freq.current:.0f} MHz" if freq else ""
    cpu_name = platform.processor() or "Bilinmiyor"
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Name)"],
            capture_output=True, text=True, timeout=4, creationflags=NO_WINDOW,
        )
        if p.returncode == 0 and p.stdout.strip():
            cpu_name = p.stdout.strip().splitlines()[0]
    except Exception:
        pass
    lines = [
        f"OS: {platform.system()} {platform.release()} ({platform.version()})",
        f"CPU: {cpu_name} | {psutil.cpu_count(logical=False) or '?'} fiziksel / {psutil.cpu_count(logical=True) or '?'} mantıksal çekirdek{freq_s}",
        f"RAM: {vm.total / (1024**3):.1f} GB toplam (%{vm.percent:.0f} kullanımda)",
    ]
    gpu = _gpu_summary()
    if gpu:
        lines.append(f"GPU: {gpu}")
    return "\n".join(lines)


def _startup_items() -> str:
    cmd = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "Get-CimInstance Win32_StartupCommand -ErrorAction SilentlyContinue | "
        "Select-Object -First 20 | ForEach-Object { \"$($_.Name) -> $($_.Command)\" }"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8, creationflags=NO_WINDOW,
    )
    rows = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    return "Başlangıç programları:\n" + "\n".join(f"- {r[:140]}" for r in rows) if rows else "Başlangıç öğesi okunamadı."


def _storage_info() -> str:
    lines: list[str] = []
    for p in psutil.disk_partitions():
        if "cdrom" in p.opts:
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
            lines.append(f"- {p.device} ({p.fstype or '?'}): {u.used/(1024**3):.1f}/{u.total/(1024**3):.1f} GB (%{u.percent:.0f} dolu, {u.free/(1024**3):.1f} GB boş)")
        except OSError:
            continue
    temp_dir = Path(os.environ.get("TEMP") or os.environ.get("TMP") or "")
    if temp_dir.is_dir():
        lines.append(f"- Geçici dosyalar (%TEMP%): ~{_dir_size_mb(temp_dir):.0f} MB")
    return "Depolama durumu:\n" + "\n".join(lines) if lines else "Disk bilgisi okunamadı."


def _battery() -> str:
    bat = psutil.sensors_battery()
    if bat is None:
        return "Pil: Windows bu cihazda pil bildirmiyor."
    return f"Pil: %{bat.percent:.0f} ({'şarjda' if bat.power_plugged else 'pilde'})"


def run(top_n: int = 5, section: str = "summary") -> str:
    sec = (section or "summary").strip().lower()
    if sec == "battery":
        return _battery()
    if sec == "hardware":
        return _hardware_info()
    if sec == "startup":
        return _startup_items()
    if sec == "storage":
        return _storage_info()
    if sec == "alerts":
        warns = _alerts()
        return "Sistem uyarıları:\n" + "\n".join(f"- {w}" for w in warns) if warns else "Tüm sistem göstergeleri normal."

    n = max(1, min(int(top_n or 5), 15))
    # Süreç CPU yüzdesi ve anlık ağ/disk hızı için kısa çift örnekleme
    for proc in psutil.process_iter(["pid"]):
        try:
            proc.cpu_percent(None)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    try:
        net1 = psutil.net_io_counters()
    except Exception:
        net1 = None
    try:
        disk1 = psutil.disk_io_counters()
    except Exception:
        disk1 = None
    t0 = time.perf_counter()
    cpu = psutil.cpu_percent(interval=0.3)
    dt_s = max(0.1, time.perf_counter() - t0)
    try:
        net2 = psutil.net_io_counters()
    except Exception:
        net2 = None
    try:
        disk2 = psutil.disk_io_counters()
    except Exception:
        disk2 = None

    vm = psutil.virtual_memory()
    swap = None
    try:
        swap = psutil.swap_memory()
    except Exception:
        pass
    uptime_s = int(max(0, time.time() - psutil.boot_time()))
    uptime = str(dt.timedelta(seconds=uptime_s))

    disks = []
    for p in psutil.disk_partitions():
        if "cdrom" in p.opts:
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
            disks.append(f"{p.device} %{u.percent:.0f} ({u.free // (1024**3)} GB boş)")
        except OSError:
            continue

    lines = [
        f"CPU: %{cpu:.0f} | RAM: %{vm.percent:.0f} ({vm.used/(1024**3):.1f}/{vm.total/(1024**3):.1f} GB) | Çalışma süresi: {uptime}",
        "Diskler: " + (", ".join(disks) if disks else "okunamadı"),
    ]
    if swap and swap.total > 0:
        lines.append(f"Sanal Bellek (Swap): %{swap.percent:.0f} ({swap.used/(1024**3):.1f}/{swap.total/(1024**3):.1f} GB)")
    lines.append(_battery())
    gpu = _gpu_summary()
    if gpu:
        lines.append("GPU: " + gpu)
    if net1 and net2:
        dl_kbs = max(0.0, (net2.bytes_recv - net1.bytes_recv) / (dt_s * 1024))
        ul_kbs = max(0.0, (net2.bytes_sent - net1.bytes_sent) / (dt_s * 1024))
        lines.append(
            f"Ağ: ↓{dl_kbs:.1f} KB/s ↑{ul_kbs:.1f} KB/s (Toplam: {net2.bytes_recv / (1024**3):.2f} / {net2.bytes_sent / (1024**3):.2f} GB)"
        )
    if disk1 and disk2:
        r_mbs = max(0.0, (disk2.read_bytes - disk1.read_bytes) / (dt_s * 1024**2))
        w_mbs = max(0.0, (disk2.write_bytes - disk1.write_bytes) / (dt_s * 1024**2))
        lines.append(f"Disk G/Ç: Okuma {r_mbs:.1f} MB/s | Yazma {w_mbs:.1f} MB/s")

    cores = psutil.cpu_count(logical=True) or 1
    procs: list[tuple[float, float, str, int]] = []
    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            mem = proc.info["memory_info"]
            mb = (mem.rss / (1024 ** 2)) if mem else 0.0
            cp = float(proc.cpu_percent(None) or 0.0) / cores
            pname = proc.info["name"] or "?"
            if pname.lower() in ("system idle process", "idle"):
                continue
            if mb > 5 or cp > 1.0:
                procs.append((mb, cp, pname, proc.info["pid"]))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    by_ram = sorted(procs, key=lambda x: x[0], reverse=True)
    if by_ram:
        lines.append("En çok RAM kullananlar:")
        for mb, _, pname, pid in by_ram[:n]:
            lines.append(f"- {pname} (PID {pid}): {mb:.0f} MB")
    by_cpu = [p for p in sorted(procs, key=lambda x: x[1], reverse=True) if p[1] >= 1.0]
    if by_cpu:
        lines.append("En çok CPU kullananlar:")
        for _, cp, pname, pid in by_cpu[:n]:
            lines.append(f"- {pname} (PID {pid}): %{cp:.1f}")
    warns = _alerts()
    if warns:
        lines.append("Uyarılar: " + " | ".join(warns))
    return "\n".join(lines)

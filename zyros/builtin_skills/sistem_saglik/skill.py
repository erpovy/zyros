"""CPU, RAM, disk, pil, GPU sıcaklığı, ağ trafiği ve en çok kaynak kullanan süreçlerin özetini çıkarır."""
from __future__ import annotations

import datetime as dt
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
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
        if len(parts) >= 5:
            name, temp, used, total, util = parts[:5]
            return f"{name}: %{util} yük, {temp}°C, VRAM {float(used)/1024:.1f}/{float(total)/1024:.1f} GB"
    except Exception:
        return None
    return None


def run(top_n: int = 5) -> str:
    n = max(1, min(int(top_n or 5), 15))
    cpu = psutil.cpu_percent(interval=0.25)
    vm = psutil.virtual_memory()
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
    bat = psutil.sensors_battery()
    if bat is not None:
        lines.append(f"Pil: %{bat.percent:.0f} ({'şarjda' if bat.power_plugged else 'pilde'})")
    gpu = _gpu_summary()
    if gpu:
        lines.append("GPU: " + gpu)
    try:
        net = psutil.net_io_counters()
        if net:
            lines.append(f"Ağ (toplam): İndirilen {net.bytes_recv / (1024**3):.2f} GB | Gönderilen {net.bytes_sent / (1024**3):.2f} GB")
    except Exception:
        pass

    procs: list[tuple[float, float, str, int]] = []
    for proc in psutil.process_iter(["pid", "name", "memory_info", "cpu_percent"]):
        try:
            mem = proc.info["memory_info"]
            mb = (mem.rss / (1024 ** 2)) if mem else 0.0
            cp = float(proc.info.get("cpu_percent") or 0.0)
            if mb > 5 or cp > 1.0:
                procs.append((mb, cp, proc.info["name"] or "?", proc.info["pid"]))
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
    return "\n".join(lines)

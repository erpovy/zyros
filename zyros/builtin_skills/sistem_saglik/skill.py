"""CPU, RAM, disk, pil, GPU sıcaklığı ve en çok bellek kullanan süreçlerin özetini çıkarır."""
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

    procs: list[tuple[float, str, int]] = []
    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            mem = proc.info["memory_info"]
            mb = (mem.rss / (1024 ** 2)) if mem else 0.0
            if mb > 5:
                procs.append((mb, proc.info["name"] or "?", proc.info["pid"]))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    procs.sort(reverse=True)
    if procs:
        lines.append("En çok RAM kullananlar:")
        for mb, pname, pid in procs[:n]:
            lines.append(f"- {pname} (PID {pid}): {mb:.0f} MB")
    return "\n".join(lines)

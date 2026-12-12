"""HUD için sistem ölçümleri: CPU, RAM, GPU (varsa nvidia-smi) ve etkin pencere."""
from __future__ import annotations

import shutil
import subprocess
from typing import Any

import psutil

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
GB = 1024 ** 3


def gpu() -> dict[str, Any] | None:
    """İlk NVIDIA GPU'nun bellek ve sıcaklığı; nvidia-smi yoksa None."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.used,memory.total,temperature.gpu",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True,
                             timeout=3, creationflags=NO_WINDOW).stdout.splitlines()[0]
        name, used, total, temp = [p.strip() for p in out.split(",")]
        return {"name": name, "used_gb": float(used) / 1024, "total_gb": float(total) / 1024, "temp": float(temp)}
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None


def active_window() -> str:
    try:
        import pygetwindow
        return pygetwindow.getActiveWindowTitle() or ""
    except Exception:  # pencere sorgusu kritik değil
        return ""


def snapshot(include_gpu: bool) -> dict[str, Any]:
    mem = psutil.virtual_memory()
    data: dict[str, Any] = {
        "cpu": psutil.cpu_percent(None),
        "ram_used_gb": (mem.total - mem.available) / GB,
        "ram_total_gb": mem.total / GB,
        "window": active_window(),
    }
    if include_gpu:
        data["gpu"] = gpu()
    return data

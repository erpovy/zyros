"""Ağ durumu, yerel/genel IP, ping, port erişimi ve hızlı indirme hızı testi."""
from __future__ import annotations

import re
import socket
import subprocess
import time

import httpx

HOST_RE = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 80))
            return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "bilinmiyor"


def _tcp_ping(host: str, port: int, timeout: float = 2.0) -> float | None:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return (time.perf_counter() - t0) * 1000.0
    except OSError:
        return None


def run(action: str = "summary", host: str = "1.1.1.1", port: int = 443) -> str:
    act = (action or "summary").strip().lower()
    target_host = (host or "1.1.1.1").strip()
    if not HOST_RE.match(target_host):
        return "HATA: Geçersiz alan adı veya IP adresi."
    target_port = max(1, min(int(port or 443), 65535))

    if act == "port":
        ms = _tcp_ping(target_host, target_port, timeout=2.5)
        if ms is None:
            return f"{target_host}:{target_port} kapalı veya erişilemiyor."
        return f"{target_host}:{target_port} açık (yanıt: {ms:.0f} ms)."

    if act == "ping":
        proc = subprocess.run(
            ["ping", "-n", "3", target_host],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, creationflags=NO_WINDOW,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return out[-1000:] if out else "Ping yanıtı alınamadı."

    if act == "speed":
        try:
            t0 = time.perf_counter()
            resp = httpx.get("https://speed.cloudflare.com/__down?bytes=2000000", timeout=20, follow_redirects=True)
            resp.raise_for_status()
            elapsed = max(0.01, time.perf_counter() - t0)
            mbps = (len(resp.content) * 8.0) / (elapsed * 1_000_000.0)
            return f"İndirme hızı: ~{mbps:.1f} Mbps ({len(resp.content) / (1024 * 1024):.2f} MB / {elapsed:.2f} sn)"
        except Exception as exc:
            return f"HATA: Hız testi yapılamadı ({type(exc).__name__})."

    if act == "summary":
        lan_ip = _local_ip()
        lat = _tcp_ping("1.1.1.1", 443, timeout=2.0)
        pub_ip = "alınamadı"
        try:
            r = httpx.get("https://api.ipify.org", timeout=3)
            if r.status_code == 200 and r.text.strip():
                pub_ip = r.text.strip()[:45]
        except Exception:
            pass
        lat_txt = f"{lat:.0f} ms" if lat is not None else "bağlantı yok"
        return f"Yerel IP: {lan_ip} | Genel IP: {pub_ip} | İnternet gecikmesi (1.1.1.1:443): {lat_txt}"

    return "HATA: Geçersiz action. Kullanılabilir değerler: summary, ping, speed, port."

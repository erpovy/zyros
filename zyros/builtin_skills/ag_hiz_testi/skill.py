"""Ağ durumu, yerel/genel IP, ping/jitter, DNS, traceroute, port tarama ve indirme/yükleme hız testi."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import re
import socket
import subprocess
import time

import httpx
import psutil

HOST_RE = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
COMMON_PORTS = (21, 22, 25, 53, 80, 110, 143, 443, 465, 587, 993, 3000, 3306, 3389, 5000, 5432, 6379, 8000, 8080, 8443)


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


def _active_iface_name(lan_ip: str) -> str:
    try:
        stats = psutil.net_if_stats()
        for iface, addrs in psutil.net_if_addrs().items():
            st = stats.get(iface)
            if st and not st.isup:
                continue
            for a in addrs:
                if a.family == socket.AF_INET and a.address == lan_ip:
                    return iface
    except Exception:
        pass
    return ""


def _parse_ping(raw: str, host: str) -> str | None:
    loss_m = re.search(r"\((\d+)%\s*(?:loss|kayıp)\)", raw, re.I)
    times = [float(m.group(1)) for m in re.finditer(r"(?:time|süre)[=<]\s*(\d+(?:\.\d+)?)\s*ms", raw, re.I)]
    stat_m = re.search(
        r"(?:Minimum|En düşük)\s*=\s*(\d+)ms,\s*(?:Maximum|En yüksek)\s*=\s*(\d+)ms,\s*(?:Average|Ortalama)\s*=\s*(\d+)ms",
        raw,
        re.I,
    )
    if not times and not stat_m:
        return None
    loss = loss_m.group(1) if loss_m else "0"
    if stat_m:
        mn, mx, avg = int(stat_m.group(1)), int(stat_m.group(2)), int(stat_m.group(3))
    else:
        mn, mx, avg = int(min(times)), int(max(times)), int(sum(times) / len(times))
    jitter = 0.0
    if len(times) >= 2:
        diffs = [abs(times[i] - times[i - 1]) for i in range(1, len(times))]
        jitter = sum(diffs) / len(diffs)
    return f"Ping ({host}): ort {avg} ms (min {mn} / max {mx} ms), jitter {jitter:.1f} ms, kayıp %{loss}"


def _parse_ports(ports_str: str, fallback_port: int) -> list[int]:
    if not ports_str or not ports_str.strip():
        return [max(1, min(int(fallback_port or 443), 65535))]
    parsed: list[int] = []
    for part in ports_str.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo_s, _, hi_s = part.partition("-")
            if lo_s.isdigit() and hi_s.isdigit():
                lo, hi = int(lo_s), int(hi_s)
                if 1 <= lo <= hi <= 65535 and (hi - lo) <= 50:
                    parsed.extend(range(lo, hi + 1))
        elif part.isdigit():
            p = int(part)
            if 1 <= p <= 65535:
                parsed.append(p)
    return list(dict.fromkeys(parsed))[:60]


def _dns_lookup(target_host: str) -> str:
    t0 = time.perf_counter()
    try:
        infos = socket.getaddrinfo(target_host, None)
    except OSError as exc:
        return f"HATA: DNS çözümlenemedi ({target_host}): {exc}"
    ms = (time.perf_counter() - t0) * 1000.0
    v4 = sorted({info[4][0] for info in infos if info[0] == socket.AF_INET})
    v6 = sorted({info[4][0] for info in infos if info[0] == socket.AF_INET6})
    lines = [f"DNS ({target_host}, {ms:.0f} ms):"]
    if v4:
        lines.append("- IPv4: " + ", ".join(v4[:8]))
    if v6:
        lines.append("- IPv6: " + ", ".join(v6[:6]))
    try:
        rev_host, _, _ = socket.gethostbyaddr(v4[0] if v4 else target_host)
        lines.append(f"- Ters DNS: {rev_host}")
    except OSError:
        pass
    try:
        proc = subprocess.run(
            ["nslookup", "-type=MX", target_host],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=5, creationflags=NO_WINDOW,
        )
        mxs = re.findall(r"mail exchanger\s*=\s*(.+)", proc.stdout or "", re.I)
        if mxs:
            lines.append("- MX: " + ", ".join(m.strip() for m in mxs[:4]))
    except Exception:
        pass
    return "\n".join(lines)


def _interfaces_report() -> str:
    try:
        io1 = psutil.net_io_counters(pernic=True)
        time.sleep(0.3)
        io2 = psutil.net_io_counters(pernic=True)
    except Exception:
        io1, io2 = {}, {}
    stats = psutil.net_if_stats()
    addrs = psutil.net_if_addrs()
    lines: list[str] = []
    for name, st in stats.items():
        if not st.isup or "loopback" in name.lower():
            continue
        ips = [a.address for a in addrs.get(name, []) if a.family == socket.AF_INET and not a.address.startswith("127.")]
        if not ips:
            continue
        c1, c2 = io1.get(name), io2.get(name)
        rate_str = ""
        if c1 and c2:
            dl_kbs = max(0.0, (c2.bytes_recv - c1.bytes_recv) / (0.3 * 1024))
            ul_kbs = max(0.0, (c2.bytes_sent - c1.bytes_sent) / (0.3 * 1024))
            rate_str = f" | Anlık ↓{dl_kbs:.1f} ↑{ul_kbs:.1f} KB/s"
        spd = f" ({st.speed} Mbps)" if st.speed else ""
        lines.append(f"- {name}{spd}: {', '.join(ips)}{rate_str}")
    return "Etkin ağ arayüzleri:\n" + "\n".join(lines) if lines else "Etkin ağ arayüzü bulunamadı."


def run(action: str = "summary", host: str = "1.1.1.1", port: int = 443, ports: str = "", count: int = 4) -> str:
    act = (action or "summary").strip().lower()
    target_host = (host or "1.1.1.1").strip()
    if not HOST_RE.match(target_host):
        return "HATA: Geçersiz alan adı veya IP adresi."
    target_port = max(1, min(int(port or 443), 65535))
    pkt_count = max(1, min(int(count or 4), 10))

    if act == "port":
        if ports and ports.strip():
            plist = _parse_ports(ports, target_port)
            if not plist:
                return "HATA: Geçerli port belirtilmedi."
            with ThreadPoolExecutor(max_workers=min(16, len(plist))) as ex:
                res = list(ex.map(lambda p: (p, _tcp_ping(target_host, p, timeout=1.5)), plist))
            lines = [
                f"- {target_host}:{p} {'açık (' + f'{ms:.0f} ms)' if ms is not None else 'kapalı'}"
                for p, ms in res
            ]
            return "\n".join(lines)
        ms = _tcp_ping(target_host, target_port, timeout=2.5)
        if ms is None:
            return f"{target_host}:{target_port} kapalı veya erişilemiyor."
        return f"{target_host}:{target_port} açık (yanıt: {ms:.0f} ms)."

    if act == "scan_ports":
        plist = _parse_ports(ports, target_port) if (ports and ports.strip()) else list(COMMON_PORTS)
        with ThreadPoolExecutor(max_workers=min(20, len(plist))) as ex:
            res = list(ex.map(lambda p: (p, _tcp_ping(target_host, p, timeout=1.0)), plist))
        opened = [f"{p} ({ms:.0f} ms)" for p, ms in res if ms is not None]
        if not opened:
            return f"{target_host} üzerinde taranan {len(plist)} portun hiçbiri açık değil."
        return f"{target_host} açık portlar ({len(opened)}/{len(plist)}): " + ", ".join(opened)

    if act == "ping":
        proc = subprocess.run(
            ["ping", "-n", str(pkt_count), target_host],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=20, creationflags=NO_WINDOW,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        if not out:
            return "Ping yanıtı alınamadı."
        parsed = _parse_ping(out, target_host)
        return parsed if parsed else out[-1000:]

    if act == "dns":
        return _dns_lookup(target_host)

    if act == "trace":
        try:
            proc = subprocess.run(
                ["tracert", "-d", "-h", "12", "-w", "1000", target_host],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=35, creationflags=NO_WINDOW,
            )
            out = (proc.stdout or proc.stderr or "").strip()
            return out[-2000:] if out else "Traceroute çıktısı alınamadı."
        except subprocess.TimeoutExpired:
            return f"Traceroute zaman aşımına uğradı ({target_host})."

    if act == "interfaces":
        return _interfaces_report()

    if act == "speed":
        pings = [ms for ms in (_tcp_ping("1.1.1.1", 443, timeout=2.0) for _ in range(3)) if ms is not None]
        lat_part = ""
        if pings:
            avg_ms = sum(pings) / len(pings)
            jit = (sum(abs(pings[i] - pings[i - 1]) for i in range(1, len(pings))) / (len(pings) - 1)) if len(pings) > 1 else 0.0
            lat_part = f" | Gecikme: {avg_ms:.0f} ms (jitter {jit:.1f} ms)"
        try:
            t0 = time.perf_counter()
            resp = httpx.get("https://speed.cloudflare.com/__down?bytes=5000000", timeout=20, follow_redirects=True)
            resp.raise_for_status()
            elapsed = max(0.01, time.perf_counter() - t0)
            mbps = (len(resp.content) * 8.0) / (elapsed * 1_000_000.0)
            up_part = ""
            try:
                t1 = time.perf_counter()
                up = httpx.post("https://speed.cloudflare.com/__up", content=b"0" * 1_000_000, timeout=15)
                if up.status_code < 400:
                    up_el = max(0.01, time.perf_counter() - t1)
                    up_mbps = (1_000_000 * 8.0) / (up_el * 1_000_000.0)
                    up_part = f" | Yükleme: ~{up_mbps:.1f} Mbps"
            except Exception:
                pass
            return (
                f"İndirme hızı: ~{mbps:.1f} Mbps ({len(resp.content) / (1024 * 1024):.2f} MB / {elapsed:.2f} sn)"
                f"{up_part}{lat_part}"
            )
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
        iface = _active_iface_name(lan_ip)
        iface_part = f" | Arayüz: {iface}" if iface else ""
        lat_txt = f"{lat:.0f} ms" if lat is not None else "bağlantı yok"
        return f"Yerel IP: {lan_ip} | Genel IP: {pub_ip} | İnternet gecikmesi (1.1.1.1:443): {lat_txt}{iface_part}"

    return "HATA: Geçersiz action. Kullanılabilir değerler: summary, ping, speed, port, scan_ports, dns, trace, interfaces."

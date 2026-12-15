"""Yalnızca yerel ağ kartı bilgilerini ve sayaç farklarını okur."""
import socket
import time

import psutil


def run(action: str = "", interface: str = "", seconds: int = 2) -> str:
    if action not in ("status", "quality") or type(seconds) is not int or not 1 <= seconds <= 10:
        return "HATA: status veya quality seçin. Ölçüm süresi 1–10 saniye olmalı."
    adapters = psutil.net_if_stats()
    addresses = psutil.net_if_addrs()
    names = [name for name in adapters if not interface or name.casefold() == interface.casefold()]
    if not names:
        return "HATA: Ağ bağdaştırıcısı bulunamadı."
    if action == "quality":
        first = psutil.net_io_counters(pernic=True)
        start = time.monotonic()
        time.sleep(seconds)
        last = psutil.net_io_counters(pernic=True)
        elapsed = max(time.monotonic() - start, 0.001)
    lines = []
    for name in names:
        stats = adapters[name]
        ips = [a.address for a in addresses.get(name, []) if a.family == socket.AF_INET]
        speed = f", {stats.speed} Mbps" if stats.speed > 0 else ""
        status = "bağlı" if stats.isup else "bağlı değil"
        lines.append(f"{name} • {status}{speed} • {', '.join(ips) or 'IPv4 yok'}")
        if action == "quality" and stats.isup:
            if name not in first or name not in last:
                lines.append("  Sayaçlara erişilemedi.")
                continue
            a, b = first[name], last[name]
            rx = (b.bytes_recv - a.bytes_recv) * 8 / elapsed / 1e6
            tx = (b.bytes_sent - a.bytes_sent) * 8 / elapsed / 1e6
            errors = (b.errin - a.errin) + (b.errout - a.errout)
            drops = (b.dropin - a.dropin) + (b.dropout - a.dropout)
            lines.append(f"  {elapsed:.1f} sn • alınan {rx:.2f} Mbps, gönderilen {tx:.2f} Mbps, "
                         f"hata {errors}, düşen paket {drops}")
    if action == "quality":
        lines.append("Ölçüm arayüzdeki mevcut trafiği gösterir. İnternet kapasitesi ölçülmedi.")
    return "\n".join(lines)

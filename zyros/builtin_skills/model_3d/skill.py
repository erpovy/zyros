"""STL üçgen geometrisini inceler, OctoPrint iş durumunu salt okunur sorgular."""
import os
from pathlib import Path
import struct
from urllib.parse import urlsplit

import httpx
import numpy as np

MAX_TRIANGLES = 2_000_000
TRIANGLE = np.dtype([("normal", "<3f4"), ("vertices", "<f4", (3, 3)), ("attr", "<u2")])


def _triangles(file, size):
    header = file.read(84)
    if len(header) == 84:
        count = struct.unpack_from("<I", header, 80)[0]
        if size == 84 + count * 50:
            if count > MAX_TRIANGLES:
                raise ValueError("Üçgen sınırı aşıldı.")
            while count:
                n = min(count, 16384)
                block = np.frombuffer(file.read(n * 50), TRIANGLE, count=n)
                yield block["vertices"].astype(float)
                count -= n
            return
    if not header.lstrip().lower().startswith(b"solid"):
        raise ValueError("STL başlığı veya uzunluğu geçersiz.")
    file.seek(0)
    vertices = []
    for line in file:
        fields = line.split()
        if fields and fields[0].lower() == b"vertex":
            if len(fields) != 4:
                raise ValueError("STL köşe kaydı bozuk.")
            vertices.append([float(v) for v in fields[1:]])
            if len(vertices) == 3 * 16384:
                yield np.array(vertices).reshape(-1, 3, 3)
                vertices.clear()
    if len(vertices) % 3:
        raise ValueError("Eksik üçgen.")
    if vertices:
        yield np.array(vertices).reshape(-1, 3, 3)


def _analyze(path):
    if not path.is_file() or path.suffix.lower() != ".stl" or path.stat().st_size > 128 * 1024**2:
        return "HATA: En fazla 128 MB boyutunda yerel STL dosyası seçin."
    low, high = np.full(3, np.inf), np.full(3, -np.inf)
    count = 0
    area = volume = 0.0
    with path.open("rb") as file, np.errstate(over="raise", invalid="raise"):
        for block in _triangles(file, path.stat().st_size):
            count += len(block)
            if not np.isfinite(block).all() or count > MAX_TRIANGLES:
                raise ValueError("Üçgen sayısı veya koordinatlar geçersiz.")
            low = np.minimum(low, block.min(axis=(0, 1)))
            high = np.maximum(high, block.max(axis=(0, 1)))
            a, b, c = block.transpose(1, 0, 2)
            cross = np.cross(b - a, c - a)
            area += np.linalg.norm(cross, axis=1).sum() / 2
            volume += (a * cross).sum() / 6
    if not count or not area:
        return "HATA: Geçerli üçgen bulunamadı."
    size = " × ".join(f"{v:.3f}" for v in high - low)
    return (f"{count} üçgen • XYZ {size} • alan {area:.3f} birim²\n"
            f"Hacim {abs(volume):.3f} birim³ (yalnız kapalı ve tutarlı yönlendirilmiş ağda geçerli). "
            "STL birim belirtmez.")


def _status():
    base = os.getenv("ZYROS_OCTOPRINT_URL", "").rstrip("/")
    key = os.getenv("ZYROS_OCTOPRINT_KEY")
    url = urlsplit(base)
    if not key or not url.hostname or url.scheme not in ("http", "https") or url.username or url.query or url.fragment:
        return "HATA: ZYROS_OCTOPRINT_URL ve ZYROS_OCTOPRINT_KEY ayarları gerekli."
    info = httpx.get(f"{base}/api/job", headers={"X-Api-Key": key}, trust_env=False, timeout=8)
    job = info.raise_for_status().json()
    progress = job["progress"]
    remaining = progress.get("printTimeLeft")
    percent = progress.get("completion")
    return (f"OctoPrint • {job['state']} • {job['job']['file'].get('name') or 'iş yok'} • "
            f"tamamlanan %{percent if percent is not None else '—'} • kalan {remaining if remaining is not None else '—'} sn")


def run(action: str = "", path: str = "") -> str:
    if action == "analyze":
        try:
            return _analyze(Path(path).expanduser())
        except (OSError, ValueError, FloatingPointError) as exc:
            return f"HATA: STL okunamadı ({exc})."
    if action == "status":
        try:
            return _status()
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
            return f"HATA: OctoPrint yanıtı alınamadı ({type(exc).__name__})."
    return "HATA: analyze veya status seçin."

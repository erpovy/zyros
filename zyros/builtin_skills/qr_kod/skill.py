"""Metin, URL, Wi-Fi veya vCard için PNG ve ASCII QR kod oluşturucu."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

from PIL import Image, ImageDraw


def _qr_dir() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros") / "qr"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _matrix_from_qrcode(payload: str) -> list[list[bool]] | None:
    try:
        import qrcode  # type: ignore
        qr = qrcode.QRCode(border=2, box_size=1)
        qr.add_data(payload)
        qr.make(fit=True)
        return qr.get_matrix()
    except ImportError:
        return None


def _render_png(matrix: list[list[bool]], dest: Path, box: int) -> None:
    n = len(matrix)
    size = n * box
    im = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(im)
    for r, row in enumerate(matrix):
        for c, val in enumerate(row):
            if val:
                x0, y0 = c * box, r * box
                draw.rectangle([x0, y0, x0 + box - 1, y0 + box - 1], fill="black")
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.save(dest, format="PNG")


def _render_ascii(matrix: list[list[bool]]) -> str:
    lines: list[str] = []
    for r in range(0, len(matrix), 2):
        row_top = matrix[r]
        row_bot = matrix[r + 1] if r + 1 < len(matrix) else [False] * len(row_top)
        chars = []
        for t, b in zip(row_top, row_bot):
            if t and b:
                chars.append("█")
            elif t:
                chars.append("▀")
            elif b:
                chars.append("▄")
            else:
                chars.append(" ")
        lines.append("".join(chars))
    return "\n".join(lines)


def _escape_wifi(val: str) -> str:
    return val.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace(":", "\\:")


def run(
    action: str = "create",
    data: str = "",
    ssid: str = "",
    password: str = "",
    security: str = "WPA",
    name: str = "",
    phone: str = "",
    email: str = "",
    destination: str = "",
    open_file: bool = False,
    box_size: int = 10,
) -> str:
    act = (action or "create").strip().lower()
    if act == "wifi":
        if not ssid or not ssid.strip():
            return "HATA: Wi-Fi QR için ssid belirtilmelidir."
        sec = (security or "WPA").strip().upper()
        if sec not in ("WPA", "WEP", "NOPASS"):
            sec = "WPA"
        if sec == "NOPASS":
            sec = "nopass"
        payload = f"WIFI:T:{sec};S:{_escape_wifi(ssid.strip())};P:{_escape_wifi(password or '')};;"
    elif act == "vcard":
        if not name or not name.strip():
            return "HATA: vCard QR için name belirtilmelidir."
        parts = ["BEGIN:VCARD", "VERSION:3.0", f"FN:{name.strip()}"]
        if phone and phone.strip():
            parts.append(f"TEL:{phone.strip()}")
        if email and email.strip():
            parts.append(f"EMAIL:{email.strip()}")
        parts.append("END:VCARD")
        payload = "\n".join(parts)
    else:
        payload = (data or "").strip()
        if not payload:
            return "HATA: QR kod içeriği (data) boş olamaz."

    matrix = _matrix_from_qrcode(payload)
    if matrix is None:
        return "HATA: 'qrcode' Python paketi kurulu değil (install_package ile 'qrcode' kurulabilir)."

    if act == "ascii":
        return _render_ascii(matrix)

    box = max(4, min(int(box_size or 10), 20))
    dest = (
        Path(os.path.expandvars(os.path.expanduser(destination.strip())))
        if destination and destination.strip()
        else (_qr_dir() / f"qr_{dt.datetime.now():%Y%m%d_%H%M%S}.png")
    )
    _render_png(matrix, dest, box)
    if open_file:
        try:
            os.startfile(str(dest))
        except Exception:
            pass
    return f"QR kod oluşturuldu ({len(matrix)}x{len(matrix)}): {dest}"

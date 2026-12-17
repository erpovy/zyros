"""Pencere/bölge/monitör yakalama, görsel/pano Windows OCR, görsel işaretleme ve piksel rengi okuma."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import datetime as dt
from functools import wraps
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from PIL import Image, ImageDraw, ImageFont, ImageGrab, ImageOps
import pygetwindow

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_OCR_DIM = 2400

_PS_OCR = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    foreach ($lang in [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
        if ($null -ne $engine) { break }
    }
}
if ($null -eq $engine) {
    Write-Output '{"error":"no_language","lines":[]}'
    exit 0
}
$fs = $null; $stream = $null
try {
    $fs = [System.IO.File]::OpenRead($env:ZYROS_OCR_IMG)
    $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
} finally {
    if ($null -ne $stream) { $stream.Dispose() }
    if ($null -ne $fs) { $fs.Dispose() }
}
$lines = @(foreach ($line in $res.Lines) { $line.Text })
@{ lines = $lines } | ConvertTo-Json -Depth 3 -Compress
"""


class _MON_INFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _screens_dir() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros") / "screens"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _resolve(raw: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser((raw or "").strip())))


def _run_ocr_on_image(im: Image.Image) -> str:
    if "A" in im.getbands() or "transparency" in im.info:
        rgba = im.convert("RGBA")
        im = Image.new("RGB", rgba.size, "white")
        im.paste(rgba, mask=rgba.getchannel("A"))
    elif im.mode != "RGB":
        im = im.convert("RGB")
    w, h = im.size
    if max(w, h) > MAX_OCR_DIM:
        scale = MAX_OCR_DIM / max(w, h)
        im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        deadline = time.monotonic() + 25
        for attempt in range(2):
            if attempt:
                gray = ImageOps.autocontrast(im.convert("L"))
                if gray.resize((1, 1)).getpixel((0, 0)) < 115:
                    gray = ImageOps.invert(gray)
                im = gray.convert("RGB")
                if max(im.size) <= MAX_OCR_DIM // 2:
                    im = im.resize((im.width * 2, im.height * 2))
            im.save(tmp_path, format="PNG")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return "HATA: OCR zaman aşımına uğradı."
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_OCR],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=min(remaining, 25 * 0.6), creationflags=NO_WINDOW,
                    env={**os.environ, "ZYROS_OCR_IMG": str(tmp_path)},
                )
            except subprocess.TimeoutExpired:
                if attempt:
                    return "HATA: OCR zaman aşımına uğradı."
                continue
            try:
                data = json.loads((proc.stdout or "").strip().lstrip("\ufeff"))
            except ValueError:
                data = None
            if proc.returncode or not isinstance(data, dict):
                if attempt:
                    return "HATA: Windows OCR yanıtı alınamadı."
                continue
            if data.get("error"):
                return "HATA: Windows OCR dili bulunamadı."
            lines = data.get("lines")
            if isinstance(lines, str):
                lines = [lines]
            if not isinstance(lines, list):
                return "HATA: Geçersiz OCR sonucu."
            result = "\n".join(line.strip() for line in lines if isinstance(line, str) and line.strip())
            if result:
                return result
        return "Görselde okunabilir metin bulunamadı."
    finally:
        tmp_path.unlink(missing_ok=True)


def _monitors() -> list[tuple[int, int, int, int]]:
    rects: list[tuple[int, int, int, int]] = []
    try:
        user32 = ctypes.windll.user32

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
        def cb(hmon, _hdc, _rect, _lparam):
            info = _MON_INFO()
            info.cbSize = ctypes.sizeof(_MON_INFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.rcMonitor
                rects.append((r.left, r.top, r.right, r.bottom))
            return True

        user32.EnumDisplayMonitors(0, 0, cb, 0)
    except Exception:
        pass
    return rects


def _save(image, out):
    fmt = Image.registered_extensions().get(out.suffix.lower())
    if fmt not in {"PNG", "JPEG", "WEBP", "BMP", "TIFF"}:
        raise ValueError("Geçerli bir görsel uzantısı gerekli.")
    out.parent.mkdir(parents=True, exist_ok=True)
    stream = out.open("xb")
    try:
        with stream:
            image.save(stream, format=fmt)
    except BaseException:
        out.unlink(missing_ok=True)
        raise


def _screen_errors(fn):
    @wraps(fn)
    def checked(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except FileExistsError:
            return "HATA: Hedef dosya zaten var. Yeni bir ad seçin."
        except subprocess.TimeoutExpired:
            return "HATA: OCR zaman aşımına uğradı."
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            return f"HATA: Ekran işlemi tamamlanamadı ({exc})."
    return checked


@_screen_errors
def run(
    action: str,
    title: str = "",
    path: str = "",
    destination: str = "",
    x: int | None = None,
    y: int | None = None,
    width: int = 0,
    height: int = 0,
    monitor: int = 1,
    label: str = "",
) -> str:
    act = (action or "").strip().lower()

    if act == "ocr_image":
        if not path or not path.strip():
            return "HATA: OCR için görsel yolu (path) verilmelidir."
        p = _resolve(path)
        if not p.is_file():
            return f"HATA: Görsel bulunamadı: {p}"
        with Image.open(p) as im:
            return _run_ocr_on_image(im.convert("RGB"))

    if act == "ocr_clipboard":
        clip = ImageGrab.grabclipboard()
        if isinstance(clip, Image.Image):
            return _run_ocr_on_image(clip.convert("RGB"))
        if isinstance(clip, list) and clip and Path(clip[0]).is_file():
            with Image.open(clip[0]) as im:
                return _run_ocr_on_image(im.convert("RGB"))
        return "Panoda okunacak görsel bulunamadı."

    if act == "capture_window":
        q = (title or "").strip().lower()
        win = None
        if q:
            matches = [w for w in pygetwindow.getAllWindows()
                       if w.title and q in w.title.lower() and "zyros" not in w.title.lower()]
            matches = [w for w in matches if w.title.lower() == q] or matches
            if len(matches) > 1:
                return "HATA: Birden çok pencere eşleşti. Tam başlığı belirtin."
            win = matches[0] if matches else None
        else:
            win = pygetwindow.getActiveWindow()
        if not win:
            return f"HATA: '{title}' içeren pencere bulunamadı."
        if win.isMinimized or win.width <= 0 or win.height <= 0:
            return "HATA: Pencere görünür değil."
        bbox = (
            int(win.left),
            int(win.top),
            int(win.left + max(1, win.width)),
            int(win.top + max(1, win.height)),
        )
        shot = ImageGrab.grab(bbox=bbox, all_screens=True)
        out = _resolve(destination) if destination.strip() else (_screens_dir() / f"pencere-{dt.datetime.now():%Y%m%d-%H%M%S-%f}.png")
        _save(shot, out)
        return f"Pencere yakalandı ('{win.title}'): {out}"

    if act == "capture_region":
        if x is None or y is None or width <= 0 or height <= 0:
            return "HATA: capture_region için x, y, width ve height verilmelidir."
        shot = ImageGrab.grab(bbox=(int(x), int(y), int(x) + int(width), int(y) + int(height)), all_screens=True)
        out = _resolve(destination) if destination.strip() else (_screens_dir() / f"bolge-{dt.datetime.now():%Y%m%d-%H%M%S-%f}.png")
        _save(shot, out)
        return f"Bölge yakalandı ({width}x{height}): {out}"

    if act == "capture_monitor":
        mons = _monitors()
        idx = int(monitor) - 1
        if not 0 <= idx < len(mons):
            return f"HATA: Geçersiz monitör. Algılanan ekran sayısı: {len(mons)}"
        shot = ImageGrab.grab(bbox=mons[idx], all_screens=True)
        out = _resolve(destination) if destination.strip() else (_screens_dir() / f"ekran{idx + 1}-{dt.datetime.now():%Y%m%d-%H%M%S-%f}.png")
        _save(shot, out)
        return f"Monitör {idx + 1} yakalandı: {out}"

    if act == "annotate":
        if not path or not path.strip():
            return "HATA: İşaretlenecek görsel yolu (path) verilmelidir."
        p = _resolve(path)
        if not p.is_file():
            return f"HATA: Görsel bulunamadı: {p}"
        if x is None or y is None or width <= 0 or height <= 0:
            return "HATA: annotate için x, y, width, height verilmelidir."
        with Image.open(p) as opened:
            im = opened.convert("RGB")
            draw = ImageDraw.Draw(im)
            if x < 0 or y < 0 or x + width > im.width or y + height > im.height:
                return "HATA: İşaretleme alanı görsel sınırlarını aşıyor."
            box = [x, y, x + width - 1, y + height - 1]
            draw.rectangle(box, outline=(255, 59, 48), width=3)
            if label and label.strip():
                font = ImageFont.load_default()
                ty = max(4, int(y) - 16)
                draw.rectangle([int(x), ty, int(x) + len(label) * 7 + 8, ty + 14], fill=(255, 59, 48))
                draw.text((int(x) + 4, ty + 2), label.strip(), fill=(255, 255, 255), font=font)
            out = _resolve(destination) if destination.strip() else p.with_name(f"{p.stem}_isaretli.png")
            _save(im, out)
        return f"Görsel işaretlendi: {out}"

    if act == "pixel_color":
        if (x is None) != (y is None):
            return "HATA: x ve y birlikte belirtilmeli."
        if x is None:
            pt = wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            px, py = int(pt.x), int(pt.y)
        else:
            px, py = int(x), int(y)
        shot = ImageGrab.grab(bbox=(px, py, px + 1, py + 1), all_screens=True)
        r, g, b = shot.getpixel((0, 0))[:3]
        return f"Konum ({px}, {py}): #{r:02X}{g:02X}{b:02X} (RGB {r}, {g}, {b})"

    return "HATA: Geçersiz action."

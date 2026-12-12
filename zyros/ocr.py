"""Windows yerleşik çevrimdışı OCR (Windows.Media.Ocr) ve ekran metni konumlandırma."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_OCR_DIM = 2400  # Windows OcrEngine.MaxImageDimension (2600) sınırının altında
MAX_OCR_LINES = 80
FILLER = re.compile(r"\b(düğmesi|düğme|butonu|buton|bağlantısı|bağlantı|linki|simgesi|ikonu|alanı|kutusu|sekmesi|menüsü)\b")


@dataclass(frozen=True)
class OcrWord:
    text: str
    rect: tuple[int, int, int, int]


@dataclass(frozen=True)
class OcrLine:
    text: str
    rect: tuple[int, int, int, int]
    words: tuple[OcrWord, ...] = ()

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.rect
        return (l + r) // 2, (t + b) // 2


_PS_OCR = r"""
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
$fs = $null
$stream = $null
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
$lines = @(foreach ($line in $res.Lines) {
    $words = @(foreach ($wd in $line.Words) {
        $r = $wd.BoundingRect
        @{
            t = $wd.Text
            x = [int][Math]::Round($r.X)
            y = [int][Math]::Round($r.Y)
            w = [int][Math]::Round($r.Width)
            h = [int][Math]::Round($r.Height)
        }
    })
    @{ t = $line.Text; w = $words }
})
@{ lines = $lines } | ConvertTo-Json -Depth 5 -Compress
"""


def _clean(text: str) -> str:
    return " ".join(FILLER.sub(" ", text.casefold().replace("'", " ").replace('"', " ")).split())


def _as_list(val: Any) -> list[Any]:
    if val is None:
        return []
    return [val] if isinstance(val, dict) else list(val)


def parse_ocr_payload(
    raw_json: str,
    origin: tuple[int, int] = (0, 0),
    scale: tuple[float, float] = (1.0, 1.0),
) -> list[OcrLine]:
    """PowerShell OCR JSON çıktısını ekran koordinatlı OcrLine listesine dönüştürür."""
    try:
        data = json.loads(raw_json)
    except ValueError:
        return []
    ox, oy = origin
    sx, sy = scale
    parsed: list[OcrLine] = []
    for item in _as_list(data.get("lines")):
        if not isinstance(item, dict):
            continue
        words: list[OcrWord] = []
        for wd in _as_list(item.get("w")):
            if not isinstance(wd, dict):
                continue
            wtext = str(wd.get("t") or "").strip()
            x, y, w, h = int(wd.get("x", 0)), int(wd.get("y", 0)), int(wd.get("w", 0)), int(wd.get("h", 0))
            if not wtext or w <= 0 or h <= 0:
                continue
            l = ox + round(x * sx)
            t = oy + round(y * sy)
            r = ox + round((x + w) * sx)
            b = oy + round((y + h) * sy)
            if r > l and b > t:
                words.append(OcrWord(wtext, (l, t, r, b)))
        if not words:
            continue
        ltext = str(item.get("t") or "").strip() or " ".join(w.text for w in words)
        rect = (
            min(w.rect[0] for w in words),
            min(w.rect[1] for w in words),
            max(w.rect[2] for w in words),
            max(w.rect[3] for w in words),
        )
        parsed.append(OcrLine(ltext, rect, tuple(words)))
    parsed.sort(key=lambda line: (line.rect[1] // 14, line.rect[0]))
    return parsed


def recognize_image(
    image,
    origin: tuple[int, int] = (0, 0),
    screen_size: tuple[int, int] | None = None,
    timeout: int = 15,
) -> list[OcrLine]:
    """PIL görüntüsünde Windows yerleşik OCR çalıştırır ve ekran koordinatlı satırları döndürür."""
    orig_w, orig_h = image.size
    sw, sh = screen_size or (orig_w, orig_h)
    if max(orig_w, orig_h) > MAX_OCR_DIM:
        work = image.copy()
        work.thumbnail((MAX_OCR_DIM, MAX_OCR_DIM))
    else:
        work = image
    ocr_w, ocr_h = work.size
    scale = (sw / max(ocr_w, 1), sh / max(ocr_h, 1))
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tmp_path = tf.name
        work.save(tmp_path, format="PNG")
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_OCR],
            env={**os.environ, "ZYROS_OCR_IMG": tmp_path},
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=NO_WINDOW,
        )
        if proc.returncode != 0:
            log.debug("OCR PowerShell hatası (%s): %s", proc.returncode, (proc.stderr or "")[:300])
            return []
        for line in reversed((proc.stdout or "").splitlines()):
            s = line.strip()
            if s.startswith("{"):
                return parse_ocr_payload(s, origin=origin, scale=scale)
        return []
    except Exception:  # noqa: BLE001
        log.debug("OCR çalıştırılamadı", exc_info=True)
        return []
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def find_text(lines: list[OcrLine], target: str) -> tuple[str, tuple[int, int, int, int]] | None:
    """OCR satır ve kelime gruplarında hedef metni arar; (metin, ekran_kutusu) döndürür."""
    goal = _clean(target)
    if not goal:
        return None
    best: tuple[str, tuple[int, int, int, int]] | None = None
    best_score = (0, -10**9, -10**9)
    for line in lines:
        candidates: list[tuple[str, tuple[int, int, int, int]]] = []
        if line.words:
            n = len(line.words)
            max_span = min(n, 8)
            for i in range(n):
                for span in range(1, max_span + 1):
                    j = i + span
                    if j > n:
                        break
                    chunk = line.words[i:j]
                    txt = " ".join(w.text for w in chunk)
                    rect = (
                        min(w.rect[0] for w in chunk),
                        min(w.rect[1] for w in chunk),
                        max(w.rect[2] for w in chunk),
                        max(w.rect[3] for w in chunk),
                    )
                    candidates.append((txt, rect))
        else:
            candidates.append((line.text, line.rect))

        for txt, rect in candidates:
            clean = _clean(txt)
            area = (rect[2] - rect[0]) * (rect[3] - rect[1])
            if len(clean) < 2 or area <= 0:
                continue
            if clean == goal:
                tier = 3
            elif re.search(rf"\b{re.escape(goal)}\b", clean) or clean.startswith(goal):
                tier = 2
            elif goal in clean or clean in goal:
                tier = 1
            else:
                continue
            score = (tier, -abs(len(clean) - len(goal)), -area)
            if score > best_score:
                best = (txt, rect)
                best_score = score
    return best


def format_lines(lines: list[OcrLine], title: str, filter_text: str = "") -> str:
    """OCR satırlarını okunabilir metin + merkez koordinat listesi olarak biçimlendirir."""
    needle = _clean(filter_text)
    filtered = [l for l in lines if needle in _clean(l.text)] if needle else lines
    if not filtered:
        if needle:
            return f"[{title}] '{filter_text}' ile eşleşen OCR metni bulunamadı."
        return f"[{title}] Ekranda okunabilir metin bulunamadı."
    total = len(filtered)
    shown = filtered[:MAX_OCR_LINES]
    header = f"[{title}] OCR metni ({len(shown)}" + (f"/{total}" if total > len(shown) else "") + " satır):"
    rows = [header]
    for l in shown:
        cx, cy = l.center
        rows.append(f'- "{l.text}" @({cx}, {cy})')
    return "\n".join(rows)

"""Pillow tabanlı görsel dönüştürme, boyutlandırma, hedef KB sıkıştırma, kırpma, filtre, filigran, renk paleti ve PDF."""
from __future__ import annotations

from contextlib import contextmanager
from functools import wraps
import io
import math
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".ico"}


def _resolve(raw: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser((raw or "").strip())))


def _default_dest(src: Path, suffix: str = "", ext: str = "") -> Path:
    out_ext = (ext if ext.startswith(".") else "." + ext) if ext else src.suffix
    cand = src.with_name(f"{src.stem}{suffix}{out_ext}")
    if cand.resolve() != src.resolve():
        return cand
    return src.with_name(f"{src.stem}_islenmis{out_ext}")


@contextmanager
def _new_file(dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    stream = dest.open("xb")
    try:
        with stream:
            yield stream
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def _image_errors(fn):
    @wraps(fn)
    def checked(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except FileExistsError as exc:
            return f"HATA: Dosya zaten var, üzerine yazılmadı: {exc.filename}"
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            return f"HATA: Görsel işlenemedi: {exc}"
    return checked


def _save_image(im: Image.Image, dest: Path, quality: int = 85) -> None:
    ext = dest.suffix.lower()
    if ext not in IMG_EXTS:
        raise ValueError(f"Desteklenmeyen uzantı: {ext}")
    with _new_file(dest) as stream:
        if ext in (".jpg", ".jpeg"):
            im.convert("RGB").save(stream, format="JPEG", quality=quality, optimize=True)
        elif ext == ".webp":
            im.save(stream, format="WEBP", quality=quality)
        elif ext == ".ico":
            im.save(stream, format="ICO", sizes=[(n, n) for n in (256, 128, 64, 32, 16)])
        else:
            im.save(stream, format=Image.registered_extensions()[ext], optimize=True)


def _compress_to_kb(im: Image.Image, dest: Path, max_kb: int) -> tuple[int, int]:
    work = im.convert("RGB") if dest.suffix.lower() in (".jpg", ".jpeg") and im.mode != "RGB" else im
    fmt = "WEBP" if dest.suffix.lower() == ".webp" else "JPEG"
    lo, hi, best_q, best_bytes = 15, 95, 70, b""
    while lo <= hi:
        mid = (lo + hi) // 2
        buf = io.BytesIO()
        work.save(buf, format=fmt, quality=mid, optimize=True)
        raw = buf.getvalue()
        if len(raw) <= max_kb * 1024:
            best_q, best_bytes = mid, raw
            lo = mid + 1
        else:
            hi = mid - 1
    if not best_bytes:
        raise ValueError(f"{max_kb} KB sınırına ulaşılamadı. Boyutları küçültün veya sınırı artırın.")
    with _new_file(dest) as stream:
        stream.write(best_bytes)
    return (len(best_bytes) + 1023) // 1024, best_q


def _color_palette(im: Image.Image, n: int) -> str:
    small = im.convert("RGB").resize((120, 120))
    quant = small.quantize(colors=max(2, min(n, 12)))
    pal = quant.getpalette() or []
    counts = sorted(quant.getcolors() or [], reverse=True)
    total = sum(c for c, _ in counts) or 1
    lines = ["Baskın renk paleti:"]
    for cnt, idx in counts[:n]:
        r, g, b = pal[idx * 3: idx * 3 + 3]
        pct = cnt * 100.0 / total
        lines.append(f"- #{r:02X}{g:02X}{b:02X} (RGB {r},{g},{b}) — %{pct:.1f}")
    return "\n".join(lines)


def _apply_watermark(im: Image.Image, text: str) -> Image.Image:
    base = im.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad = max(12, base.width // 40)
    x = max(8, base.width - tw - pad)
    y = max(8, base.height - th - pad)
    draw.rectangle([x - 8, y - 4, x + tw + 8, y + th + 4], fill=(0, 0, 0, 110))
    draw.text((x, y), text, fill=(255, 255, 255, 220), font=font)
    return Image.alpha_composite(base, overlay)


@_image_errors
def run(
    action: str,
    source: str,
    destination: str = "",
    format: str = "",
    width: int = 0,
    height: int = 0,
    percent: float = 0,
    quality: int = 85,
    max_kb: int = 0,
    angle: float = 0,
    effect: str = "",
    text: str = "",
    ratio: str = "",
    colors: int = 5,
) -> str:
    act = (action or "").strip().lower()
    if not source.strip():
        return "HATA: Kaynak yolu boş olamaz."
    src = _resolve(source)
    if not src.exists():
        return f"HATA: Kaynak bulunamadı: {src}"
    qual = max(1, min(int(quality or 85), 95))

    if act == "to_pdf":
        imgs: list[Image.Image] = []
        if src.is_dir():
            files = sorted(p for p in src.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXTS)
            if not files:
                return f"HATA: {src} içinde görsel bulunamadı."
            if len(files) > 100:
                return "HATA: PDF için en fazla 100 görsel seçin. Dosya oluşturulmadı."
            for p in files:
                with Image.open(p) as im:
                    imgs.append(ImageOps.exif_transpose(im).convert("RGB"))
            dest = _resolve(destination) if destination.strip() else src / f"{src.name}.pdf"
        else:
            with Image.open(src) as im:
                imgs.append(ImageOps.exif_transpose(im).convert("RGB"))
            dest = _resolve(destination) if destination.strip() else src.with_suffix(".pdf")
        if dest.suffix.lower() != ".pdf":
            return "HATA: PDF çıktısı için .pdf uzantısı gerekli."
        with _new_file(dest) as stream:
            imgs[0].save(stream, format="PDF", save_all=True, append_images=imgs[1:])
        return f"PDF oluşturuldu ({len(imgs)} sayfa): {dest}"

    if act == "batch":
        if not src.is_dir():
            return "HATA: batch için source bir klasör olmalıdır."
        target_fmt = (format or "webp").strip().lower().lstrip(".")
        out_dir = _resolve(destination) if destination.strip() else (src / "cikti")
        if "." + target_fmt not in IMG_EXTS:
            return "HATA: Geçersiz çıktı biçimi."
        out_dir.mkdir(parents=True, exist_ok=True)
        failures = []
        cnt = 0
        for p in sorted(src.iterdir()):
            if not p.is_file() or p.suffix.lower() not in IMG_EXTS:
                continue
            try:
                with Image.open(p) as im:
                    work = ImageOps.exif_transpose(im)
                    if width or height:
                        w = width or int(work.width * (height / work.height))
                        h = height or int(work.height * (width / work.width))
                        work = work.resize((max(1, w), max(1, h)), Image.Resampling.LANCZOS)
                    dest = out_dir / f"{p.stem}.{target_fmt}"
                    number = 1
                    while os.path.lexists(dest):
                        dest = out_dir / f"{p.stem}_{number}.{target_fmt}"
                        number += 1
                    _save_image(work, dest, quality=qual)
                    cnt += 1
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                failures.append(f"{p.name}: {exc}")
        if failures:
            return f"HATA: {cnt} görsel kaydedildi, {len(failures)} başarısız. {out_dir} — " + " | ".join(failures[:5])
        if not cnt:
            return "HATA: İşlenecek görsel bulunamadı."
        return f"Toplu işleme tamamlandı ({cnt} görsel): {out_dir}"

    if not src.is_file():
        return f"HATA: Görsel dosyası bulunamadı: {src}"

    with Image.open(src) as opened:
        im = ImageOps.exif_transpose(opened)
        if act == "info":
            kb = max(1, src.stat().st_size // 1024)
            return f"Görsel: {src.name} | {im.width}x{im.height} px | Biçim: {opened.format} | Mod: {im.mode} | Boyut: {kb} KB"

        if act == "color_palette":
            return _color_palette(im, int(colors or 5))

        if act == "convert":
            fmt = (format or "png").strip().lower().lstrip(".")
            dest = _resolve(destination) if destination.strip() else _default_dest(src, ext=fmt)
            _save_image(im, dest, quality=qual)
            return f"Dönüştürüldü ({im.width}x{im.height}): {dest}"

        if act == "resize":
            if percent and percent > 0:
                nw = max(1, int(round(im.width * float(percent) / 100.0)))
                nh = max(1, int(round(im.height * float(percent) / 100.0)))
            elif width and height:
                nw, nh = int(width), int(height)
            elif width:
                nw = int(width)
                nh = max(1, int(round(im.height * (nw / im.width))))
            elif height:
                nh = int(height)
                nw = max(1, int(round(im.width * (nh / im.height))))
            else:
                return "HATA: width, height veya percent belirtilmelidir."
            out = im.resize((nw, nh), Image.Resampling.LANCZOS)
            dest = _resolve(destination) if destination.strip() else _default_dest(src, f"_{nw}x{nh}", format)
            _save_image(out, dest, quality=qual)
            return f"Yeniden boyutlandırıldı ({nw}x{nh}): {dest}"

        if act == "compress":
            ext = (format or (".jpg" if src.suffix.lower() not in (".jpg", ".jpeg", ".webp") else src.suffix)).strip()
            if not ext.startswith("."):
                ext = "." + ext
            dest = _resolve(destination) if destination.strip() else _default_dest(src, "_sikistirilmis", ext)
            if max_kb and max_kb > 0:
                if dest.suffix.lower() not in (".jpg", ".jpeg", ".webp"):
                    return "HATA: KB hedefi için JPEG veya WebP seçin."
                out_kb, used_q = _compress_to_kb(im, dest, int(max_kb))
                return f"Sıkıştırıldı ({out_kb} KB, kalite {used_q}): {dest}"
            _save_image(im, dest, quality=qual)
            out_kb = max(1, dest.stat().st_size // 1024)
            return f"Sıkıştırıldı ({out_kb} KB, kalite {qual}): {dest}"

        if act == "crop":
            if not ratio or ":" not in ratio:
                return "HATA: Geçerli ratio belirtin (ör. '1:1', '16:9', '9:16')."
            rw_s, _, rh_s = ratio.partition(":")
            rw, rh = float(rw_s), float(rh_s)
            if not (rw > 0 and rh > 0 and math.isfinite(rw) and math.isfinite(rh)):
                return "HATA: Kırpma oranı pozitif ve sonlu olmalıdır."
            target_r = rw / rh
            if not 1 / im.height <= target_r <= im.width:
                return "HATA: Kırpma oranı bir pikselden küçük sonuç verir."
            cur_r = im.width / im.height
            if cur_r > target_r:
                nw = int(im.height * target_r)
                left = (im.width - nw) // 2
                box = (left, 0, left + nw, im.height)
            else:
                nh = int(im.width / target_r)
                top = (im.height - nh) // 2
                box = (0, top, im.width, top + nh)
            out = im.crop(box)
            dest = _resolve(destination) if destination.strip() else _default_dest(src, "_kirpildi", format)
            _save_image(out, dest, quality=qual)
            return f"Kırpıldı ({out.width}x{out.height}): {dest}"

        if act == "rotate":
            ang = float(angle or 90)
            out = im.rotate(-ang, expand=True)
            dest = _resolve(destination) if destination.strip() else _default_dest(src, f"_rot{int(ang)}", format)
            _save_image(out, dest, quality=qual)
            return f"{ang:g}° döndürüldü ({out.width}x{out.height}): {dest}"

        if act == "filter":
            eff = (effect or "autocontrast").strip().lower()
            if eff == "grayscale":
                out = ImageOps.grayscale(im)
            elif eff == "blur":
                out = im.filter(ImageFilter.GaussianBlur(radius=2.5))
            elif eff == "sharpen":
                out = ImageEnhance.Sharpness(im).enhance(1.8)
            elif eff == "autocontrast":
                out = ImageOps.autocontrast(im.convert("RGB"))
            elif eff == "flip_h":
                out = ImageOps.mirror(im)
            elif eff == "flip_v":
                out = ImageOps.flip(im)
            elif eff == "strip_exif":
                out = Image.frombytes(im.mode, im.size, im.tobytes())
            else:
                return "HATA: Geçersiz effect."
            dest = _resolve(destination) if destination.strip() else _default_dest(src, f"_{eff}", format)
            _save_image(out, dest, quality=qual)
            return f"Efekt uygulandı ({eff}): {dest}"

        if act == "watermark":
            if not text or not text.strip():
                return "HATA: Filigran metni (text) belirtilmelidir."
            out = _apply_watermark(im, text.strip())
            dest = _resolve(destination) if destination.strip() else _default_dest(src, "_filigran", format or "png")
            _save_image(out, dest, quality=qual)
            return f"Filigran eklendi: {dest}"

    return "HATA: Geçersiz action."

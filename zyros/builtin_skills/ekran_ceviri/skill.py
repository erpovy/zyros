"""Windows OCR ve tek bir dış çeviri hizmeti ile anlık ekran çevirisi."""
import importlib.util
from pathlib import Path
import re

from PIL import Image, ImageGrab


def _builtin(name):
    # Yetenekler ayrı süreçlerde çalışır. Yalnız paketle gelen modülleri yükle.
    path = Path(__file__).resolve().parents[1] / name / "skill.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read(image):
    return _builtin("ekran_kayit_ocr")._run_ocr_on_image(image.convert("RGB"))


def run(action: str = "", path: str = "", x: int | None = None, y: int | None = None,
        width: int | None = None, height: int | None = None, target: str = "tr") -> str:
    if action not in ("read", "translate"):
        return "HATA: read veya translate seçin."
    if action == "translate" and not re.fullmatch(r"[a-zA-Z]{2,3}(-[a-zA-Z]{2,4})?", target):
        return "HATA: Hedef dil kodunu kontrol edin."
    region = (x, y, width, height)
    box = None
    if any(v is not None for v in region):
        if (path or not all(type(v) is int for v in region)
                or not 0 < width <= 8192 or not 0 < height <= 8192 or width * height > 25_000_000):
            return "HATA: Görsel yolu veya geçerli bir x, y, width, height bölgesi seçin."
        box = (x, y, x + width, y + height)
    try:
        if path:
            with Image.open(Path(path).expanduser()) as image:
                text = _read(image)
        else:
            with ImageGrab.grab(bbox=box, all_screens=box is not None) as image:
                text = _read(image)
        if action == "read" or text.startswith("HATA:") or not text or text == "Görselde okunabilir metin bulunamadı.":
            return text
        if len(text) > 5000:
            return "HATA: Çeviri için daha küçük bir bölge seçin (en fazla 5.000 karakter)."
        translated, source = _builtin("cevirmen_sozluk")._google_translate(text, "auto", target)
        return f"{source} → {target} • Google Çeviri\n{translated}"
    except Exception as exc:
        return f"HATA: Ekran okuma veya çeviri tamamlanamadı ({type(exc).__name__})."

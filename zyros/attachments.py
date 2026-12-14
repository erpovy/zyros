"""HUD üzerinden sürükle-bırak, yapıştırma veya dosya seçiciyle eklenen görsel ve belgeleri işler."""
from __future__ import annotations

import base64
import io
import logging
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

MAX_ATTACHMENTS = 6
MAX_IMAGE_SIDE = 1568
MAX_DOC_CHARS = 12000
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
TEXT_EXTS = {
    ".txt", ".md", ".py", ".js", ".ts", ".jsx", ".tsx", ".json", ".csv",
    ".yaml", ".yml", ".html", ".htm", ".css", ".log", ".xml", ".ini",
    ".cfg", ".toml", ".ps1", ".bat", ".sh", ".sql", ".env",
}


@dataclass(frozen=True)
class PreparedAttachments:
    text_block: str
    images_b64: list[str]
    summary_labels: list[str]


def brain_supports_vision(brain: Any) -> bool:
    """Aktif beynin doğrudan görsel girdi destekleyip desteklemediğini döndürür."""
    if brain is None:
        return False
    cls_name = type(brain).__name__
    if cls_name in ("ClaudeBrain", "GeminiBrain"):
        return True
    if getattr(brain, "mmproj", None) is not None:
        return True
    return False


def _strip_data_uri(raw_b64: str) -> bytes:
    s = str(raw_b64 or "").strip()
    if s.startswith("data:") and "," in s:
        s = s.split(",", 1)[1]
    return base64.b64decode(s, validate=False)


def _normalize_image_bytes(raw_bytes: bytes) -> tuple[Any, str]:
    from PIL import Image

    with Image.open(io.BytesIO(raw_bytes)) as img:
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        elif img.mode == "L":
            img = img.convert("RGB")
        copy = img.copy()
    copy.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    buf = io.BytesIO()
    copy.save(buf, format="JPEG", quality=86, optimize=True)
    return copy, base64.b64encode(buf.getvalue()).decode("ascii")


def _ocr_fallback(pil_img: Any) -> str:
    try:
        from zyros import ocr
        lines = ocr.recognize_image(pil_img, origin=(0, 0), screen_size=pil_img.size)
        return "\n".join(ln.text for ln in lines if ln.text).strip()
    except Exception as exc:
        log.debug("Ek görsel OCR başarısız: %s", exc)
        return ""


def _read_text_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1254", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_xml_text(raw_xml: bytes) -> str:
    root = ET.fromstring(raw_xml)
    parts = [t.strip() for t in root.itertext() if t and t.strip()]
    return " ".join(parts)


def _extract_document_text(name: str, raw_bytes: bytes) -> str:
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages: list[str] = []
        for idx, page in enumerate(reader.pages[:25], 1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"[Sayfa {idx}]\n{txt}")
        return "\n\n".join(pages)

    if ext in (".docx", ".odt", ".pptx", ".xlsx", ".epub"):
        chunks: list[str] = []
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            names = zf.namelist()
            if ext == ".docx" and "word/document.xml" in names:
                root = ET.fromstring(zf.read("word/document.xml"))
                paras: list[str] = []
                for p in root.iter():
                    if p.tag.endswith("}p"):
                        line = "".join(t for t in p.itertext() if t)
                        if line.strip():
                            paras.append(line.strip())
                chunks.append("\n".join(paras))
            elif ext == ".odt" and "content.xml" in names:
                chunks.append(_extract_xml_text(zf.read("content.xml")))
            elif ext == ".pptx":
                slides = sorted(n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n))
                for idx, sname in enumerate(slides[:40], 1):
                    txt = _extract_xml_text(zf.read(sname))
                    if txt:
                        chunks.append(f"[Slayt {idx}] {txt}")
            elif ext == ".xlsx":
                shared: list[str] = []
                if "xl/sharedStrings.xml" in names:
                    sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                    for si in sroot:
                        shared.append("".join(si.itertext()))
                sheets = sorted(n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
                for idx, sh in enumerate(sheets[:8], 1):
                    sroot = ET.fromstring(zf.read(sh))
                    rows_txt: list[str] = []
                    for row in sroot.iter():
                        if not row.tag.endswith("}row"):
                            continue
                        vals: list[str] = []
                        for c in row:
                            if not c.tag.endswith("}c"):
                                continue
                            ctype = c.attrib.get("t", "")
                            if ctype == "inlineStr":
                                vals.append("".join(t.text or "" for t in c.iter() if t.tag.endswith("}t")))
                                continue
                            v_el = next((ch for ch in c if ch.tag.endswith("}v")), None)
                            if v_el is None or v_el.text is None:
                                continue
                            if ctype == "s":
                                try:
                                    vals.append(shared[int(v_el.text)])
                                except Exception:
                                    vals.append(v_el.text)
                            else:
                                vals.append(v_el.text)
                        if vals:
                            rows_txt.append(" | ".join(vals))
                    if rows_txt:
                        chunks.append(f"[Sayfa {idx}]\n" + "\n".join(rows_txt[:150]))
            elif ext == ".epub":
                htmls = sorted(n for n in names if n.lower().endswith((".xhtml", ".html", ".htm")))
                for h in htmls[:20]:
                    txt = re.sub(r"<[^>]+>", " ", _read_text_bytes(zf.read(h)))
                    txt = " ".join(txt.split())
                    if txt:
                        chunks.append(txt)
        return "\n\n".join(chunks)

    if ext == ".rtf":
        raw_txt = _read_text_bytes(raw_bytes)
        clean = re.sub(r"\{\*?\\[^{}]+\}", " ", raw_txt)
        clean = re.sub(r"\\[a-zA-Z]+\d*\s?", " ", clean)
        clean = clean.replace("{", "").replace("}", "")
        return "\n".join(ln.strip() for ln in clean.splitlines() if ln.strip())

    if ext in TEXT_EXTS or not ext:
        return _read_text_bytes(raw_bytes)

    # Bilinmeyen uzantı: UTF-8 metin olup olmadığını güvenli dene
    sample = raw_bytes[:2048]
    if b"\x00" in sample:
        return f"(İkili dosya: {len(raw_bytes)} bayt, metin olarak okunamadı)"
    return _read_text_bytes(raw_bytes)


def prepare_attachments(items: list[dict[str, Any]] | None, supports_vision: bool) -> PreparedAttachments:
    """Ek listesini beyne iletilecek görsel base64 ve metin bloklarına dönüştürür."""
    if not items:
        return PreparedAttachments("", [], [])

    text_blocks: list[str] = []
    images_b64: list[str] = []
    labels: list[str] = []

    for item in list(items)[:MAX_ATTACHMENTS]:
        if not isinstance(item, dict):
            continue
        raw_path = str(item.get("path") or "").strip()
        name = str(item.get("name") or (Path(raw_path).name if raw_path else "ek")).strip()
        mime = str(item.get("mime") or "").strip().lower()
        ext = Path(name).suffix.lower()

        try:
            if item.get("data_b64"):
                raw_bytes = _strip_data_uri(str(item["data_b64"]))
            elif raw_path and Path(raw_path).is_file():
                raw_bytes = Path(raw_path).read_bytes()
            else:
                raise FileNotFoundError(name)
        except Exception as exc:
            text_blocks.append(f"[Eklenen Dosya Okunamadı: {name}] ({exc})")
            labels.append(name)
            continue

        is_img = mime.startswith("image/") or ext in IMAGE_EXTS
        if is_img:
            try:
                pil_img, b64 = _normalize_image_bytes(raw_bytes)
                labels.append(f"🖼 {name}")
                if supports_vision:
                    images_b64.append(b64)
                else:
                    ocr_txt = _ocr_fallback(pil_img)
                    if ocr_txt:
                        text_blocks.append(f"[Eklenen Görsel (OCR): {name}]\n{ocr_txt[:MAX_DOC_CHARS]}")
                    else:
                        text_blocks.append(f"[Eklenen Görsel: {name}] (Aktif model görsel desteklemiyor ve OCR metin bulamadı.)")
            except Exception as exc:
                text_blocks.append(f"[Eklenen Görsel Hatalı: {name}] ({exc})")
                labels.append(name)
            continue

        try:
            doc_txt = _extract_document_text(name, raw_bytes).strip()
        except Exception as exc:
            doc_txt = f"(Dosya içeriği çözümlenemedi: {exc})"
        if len(doc_txt) > MAX_DOC_CHARS:
            doc_txt = doc_txt[:MAX_DOC_CHARS] + "\n...[kısaltıldı]"
        labels.append(f"📄 {name}")
        text_blocks.append(f"[Eklenen Dosya: {name}]\n{doc_txt or '(Boş içerik)'}")

    return PreparedAttachments("\n\n".join(text_blocks), images_b64, labels)

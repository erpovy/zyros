"""PDF, DOCX ve metin dosyalarından temiz metin çıkarır."""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

TEXT_EXTS = {".txt", ".md", ".csv", ".json", ".log", ".xml", ".html", ".htm", ".py", ".ini", ".yaml", ".yml"}
STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
STRING_RE = re.compile(rb"\((?:\\.|[^\\()])*\)")


def _read_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        if "word/document.xml" not in zf.namelist():
            return "HATA: Geçerli DOCX belgesi değil."
        raw = zf.read("word/document.xml")
    root = ET.fromstring(raw)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paras: list[str] = []
    for p in root.findall(".//w:p", ns):
        chunks = [t.text for t in p.findall(".//w:t", ns) if t.text]
        line = "".join(chunks).strip()
        if line:
            paras.append(line)
    return "\n".join(paras)


def _read_xlsx(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        sheets = sorted(n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n))
        if not sheets:
            return "HATA: Geçerli XLSX çalışma kitabı değil."
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sroot:
                txt = "".join(el.text for el in si.iter() if el.tag.endswith("}t") and el.text)
                shared.append(txt)
        out: list[str] = []
        for idx, sname in enumerate(sheets, 1):
            root = ET.fromstring(zf.read(sname))
            rows_txt: list[str] = []
            for row in root.iter():
                if not row.tag.endswith("}row"):
                    continue
                vals: list[str] = []
                for cell in row:
                    if not cell.tag.endswith("}c"):
                        continue
                    ctype = cell.attrib.get("t", "")
                    val = ""
                    if ctype == "inlineStr":
                        val = "".join(el.text for el in cell.iter() if el.tag.endswith("}t") and el.text)
                    else:
                        v_el = next((ch for ch in cell if ch.tag.endswith("}v")), None)
                        raw_v = (v_el.text or "").strip() if v_el is not None else ""
                        if ctype == "s" and raw_v.isdigit() and int(raw_v) < len(shared):
                            val = shared[int(raw_v)]
                        else:
                            val = raw_v
                    if val:
                        vals.append(val)
                if vals:
                    rows_txt.append(" | ".join(vals))
            if rows_txt:
                out.append(f"[Sayfa {idx}]\n" + "\n".join(rows_txt))
        return "\n\n".join(out) if out else "XLSX dosyası boş."


def _read_pptx(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        slides = [n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)]
        if not slides:
            return "HATA: Geçerli PPTX sunumu değil."
        slides.sort(key=lambda n: int(re.search(r"slide(\d+)\.xml$", n).group(1)))
        out: list[str] = []
        for idx, sname in enumerate(slides, 1):
            root = ET.fromstring(zf.read(sname))
            texts = [el.text.strip() for el in root.iter() if el.tag.endswith("}t") and el.text and el.text.strip()]
            if texts:
                out.append(f"[Slayt {idx}]\n" + "\n".join(texts))
        return "\n\n".join(out) if out else "PPTX sunumunda metin bulunamadı."


def _unescape_pdf_literal(raw: bytes) -> str:
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == 92 and i + 1 < n:  # '\\'
            nxt = raw[i + 1]
            escapes = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12,
                       ord("("): 40, ord(")"): 41, ord("\\"): 92}
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
                continue
            if 48 <= nxt <= 55:
                oct_digits = raw[i + 1:i + 4]
                m = re.match(rb"[0-7]{1,3}", oct_digits)
                if m:
                    out.append(int(m.group(0), 8) & 0xFF)
                    i += 1 + len(m.group(0))
                    continue
        out.append(ch)
        i += 1
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        return out.decode("latin-1", errors="replace")


def _extract_pdf_ops(data: bytes) -> list[str]:
    parts: list[str] = []
    for block in re.findall(rb"BT(.*?)ET", data, re.S):
        line_chunks: list[str] = []
        for m in STRING_RE.finditer(block):
            s = _unescape_pdf_literal(m.group(0)[1:-1]).strip()
            if s:
                line_chunks.append(s)
        if line_chunks:
            parts.append(" ".join(line_chunks))
    return parts


def _read_pdf_fallback(path: Path) -> str:
    raw = path.read_bytes()
    chunks: list[str] = []
    for m in STREAM_RE.finditer(raw):
        stream_data = m.group(1)
        decoded = None
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                decoded = zlib.decompress(stream_data, wbits)
                break
            except zlib.error:
                continue
        target = decoded if decoded is not None else stream_data
        chunks.extend(_extract_pdf_ops(target))
    if not chunks:
        chunks.extend(_extract_pdf_ops(raw))
    return "\n".join(c for c in chunks if c)


def _read_pdf(path: Path, page_start: int = 0, page_end: int = 0) -> str:
    try:
        import pypdf  # type: ignore
        reader = pypdf.PdfReader(str(path))
        total = len(reader.pages)
        start = max(1, int(page_start or 0)) - 1 if page_start and page_start > 0 else 0
        end = min(total, int(page_end or 0)) if page_end and page_end > 0 else total
        pages = [(reader.pages[i].extract_text() or "").strip() for i in range(start, max(start, end))]
        text = "\n\n".join(p for p in pages if p)
        if text:
            return text
    except ImportError:
        pass
    except Exception:
        pass
    return _read_pdf_fallback(path)


def run(path: str, max_chars: int = 8000, page_start: int = 0, page_end: int = 0) -> str:
    p = Path(os.path.expandvars(os.path.expanduser((path or "").strip())))
    if not p.is_file():
        return f"HATA: Dosya bulunamadı: {p}"

    limit = max(1000, min(int(max_chars or 8000), 25000))
    ext = p.suffix.lower()
    if ext == ".docx":
        text = _read_docx(p)
    elif ext == ".xlsx":
        text = _read_xlsx(p)
    elif ext == ".pptx":
        text = _read_pptx(p)
    elif ext == ".pdf":
        text = _read_pdf(p, page_start=page_start, page_end=page_end)
        if not text.strip():
            return (f"PDF dosyasından metin çıkarılamadı ({p.name}). "
                    "Belge taranmış görüntü (OCR gerektiren) veya özel sıkıştırmalı olabilir.")
    elif ext in TEXT_EXTS or ext == "":
        text = p.read_text(encoding="utf-8", errors="replace")
    else:
        return f"HATA: Desteklenmeyen dosya türü ({ext}). PDF, DOCX, XLSX, PPTX veya metin dosyası verin."

    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > limit:
        return text[:limit] + f"\n\n... [Toplam {len(text)} karakterden ilk {limit} karakter gösterildi]"
    return text or "Dosya içeriği boş."

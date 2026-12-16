"""PDF, DOCX, XLSX, PPTX, EPUB, ODT/ODS/ODP, RTF, HTML ve metin belgelerinden temiz metin çıkarır, arar ve özetler."""
from __future__ import annotations

import html as html_lib
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib

TEXT_EXTS = {".txt", ".md", ".csv", ".json", ".log", ".xml", ".py", ".ini", ".yaml", ".yml", ".toml", ".sql", ".js", ".ts"}
STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
STRING_RE = re.compile(rb"\((?:\\.|[^\\()])*\)")


def _read_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        if "word/document.xml" not in names:
            return "HATA: Geçerli DOCX belgesi değil."
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        blocks: list[str] = []
        root = ET.fromstring(zf.read("word/document.xml"))
        body = root.find("w:body", ns) or root
        for child in body:
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "p":
                line = "".join(t.text for t in child.findall(".//w:t", ns) if t.text).strip()
                if line:
                    blocks.append(line)
            elif tag == "tbl":
                for tr in child.findall(".//w:tr", ns):
                    cells = [
                        "".join(t.text for t in tc.findall(".//w:t", ns) if t.text).strip()
                        for tc in tr.findall("./w:tc", ns)
                    ]
                    row_txt = " | ".join(c for c in cells if c)
                    if row_txt:
                        blocks.append(row_txt)
        for extra in sorted(n for n in names if re.match(r"^word/(header|footer)\d*\.xml$", n)):
            eroot = ET.fromstring(zf.read(extra))
            txt = " ".join("".join(t.text for t in p.findall(".//w:t", ns) if t.text).strip() for p in eroot.findall(".//w:p", ns)).strip()
            if txt:
                blocks.append(f"[Üst/Alt Bilgi] {txt}")
    return "\n".join(blocks)


def _read_xlsx(path: Path, sheet_filter: str = "") -> str:
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        sheets = sorted(n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n))
        if not sheets:
            return "HATA: Geçerli XLSX çalışma kitabı değil."
        sheet_names: list[str] = []
        if "xl/workbook.xml" in names:
            try:
                wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
                sheet_names = [el.attrib.get("name", "") for el in wb_root.iter() if el.tag.endswith("}sheet")]
            except Exception:
                sheet_names = []
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sroot:
                shared.append("".join(el.text for el in si.iter() if el.tag.endswith("}t") and el.text))

        sf = (sheet_filter or "").strip().lower()
        out: list[str] = []
        for idx, sname in enumerate(sheets, 1):
            label = sheet_names[idx - 1] if idx - 1 < len(sheet_names) and sheet_names[idx - 1] else f"Sayfa {idx}"
            if sf and sf not in label.lower() and sf != str(idx):
                continue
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
                out.append(f"[{label}]\n" + "\n".join(rows_txt))
        return "\n\n".join(out) if out else "XLSX dosyası boş."


def _read_pptx(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        slides = [n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n)]
        if not slides:
            return "HATA: Geçerli PPTX sunumu değil."
        slides.sort(key=lambda n: int(re.search(r"slide(\d+)\.xml$", n).group(1)))
        out: list[str] = []
        for idx, sname in enumerate(slides, 1):
            root = ET.fromstring(zf.read(sname))
            texts = [el.text.strip() for el in root.iter() if el.tag.endswith("}t") and el.text and el.text.strip()]
            note_name = f"ppt/notesSlides/notesSlide{idx}.xml"
            notes: list[str] = []
            if note_name in names:
                nroot = ET.fromstring(zf.read(note_name))
                notes = [el.text.strip() for el in nroot.iter() if el.tag.endswith("}t") and el.text and el.text.strip() and not el.text.strip().isdigit()]
            if texts or notes:
                sec = f"[Slayt {idx}]\n" + "\n".join(texts)
                if notes:
                    sec += "\n[Notlar] " + " ".join(notes)
                out.append(sec)
        return "\n\n".join(out) if out else "PPTX sunumunda metin bulunamadı."


def _strip_html(raw: str) -> str:
    txt = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", raw)
    txt = re.sub(r"(?i)</?(p|div|br|li|tr|h[1-6])[^>]*>", "\n", txt)
    txt = re.sub(r"(?s)<[^>]+>", " ", txt)
    txt = html_lib.unescape(txt)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in txt.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _read_epub(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        htmls = sorted(n for n in zf.namelist() if n.lower().endswith((".xhtml", ".html", ".htm")))
        if not htmls:
            return "HATA: EPUB içinde metin bölümü bulunamadı."
        chunks = [_strip_html(zf.read(n).decode("utf-8", errors="replace")) for n in htmls[:60]]
        return "\n\n".join(c for c in chunks if c)


def _read_odf(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        if "content.xml" not in zf.namelist():
            return "HATA: Geçerli OpenDocument belgesi değil."
        root = ET.fromstring(zf.read("content.xml"))
    paras: list[str] = []
    for el in root.iter():
        if el.tag.endswith(("}p", "}h")):
            txt = "".join(el.itertext()).strip()
            if txt:
                paras.append(txt)
    return "\n".join(paras)


def _read_rtf(path: Path) -> str:
    raw = path.read_text(encoding="latin-1", errors="replace")
    raw = re.sub(r"\\par[d]?", "\n", raw)
    raw = re.sub(r"\\'[0-9a-fA-F]{2}", lambda m: bytes.fromhex(m.group(0)[2:]).decode("cp1254", errors="replace"), raw)
    raw = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", raw)
    raw = raw.replace("{", "").replace("}", "")
    return "\n".join(ln.strip() for ln in raw.splitlines() if ln.strip())


def _unescape_pdf_literal(raw: bytes) -> str:
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == 92 and i + 1 < n:
            nxt = raw[i + 1]
            escapes = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12,
                       ord("("): 40, ord(")"): 41, ord("\\"): 92}
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
                continue
            if 48 <= nxt <= 55:
                m = re.match(rb"[0-7]{1,3}", raw[i + 1:i + 4])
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


def _read_pdf(path: Path, page_start: int = 0, page_end: int = 0) -> tuple[str, dict[str, str]]:
    meta: dict[str, str] = {}
    try:
        import pypdf  # type: ignore
        reader = pypdf.PdfReader(str(path))
        total = len(reader.pages)
        meta["pages"] = str(total)
        if reader.metadata:
            if reader.metadata.title:
                meta["title"] = str(reader.metadata.title)
            if reader.metadata.author:
                meta["author"] = str(reader.metadata.author)
        start = max(1, int(page_start or 0)) - 1 if page_start and page_start > 0 else 0
        end = min(total, int(page_end or 0)) if page_end and page_end > 0 else total
        pages = [(reader.pages[i].extract_text() or "").strip() for i in range(start, max(start, end))]
        text = "\n\n".join(p for p in pages if p)
        if text:
            return text, meta
    except ImportError:
        pass
    except Exception:
        pass
    return _read_pdf_fallback(path), meta


def _extract_document(p: Path, page_start: int, page_end: int, sheet: str) -> tuple[str, dict[str, str]]:
    ext = p.suffix.lower()
    meta: dict[str, str] = {}
    if ext == ".docx":
        return _read_docx(p), meta
    if ext == ".xlsx":
        return _read_xlsx(p, sheet), meta
    if ext == ".pptx":
        return _read_pptx(p), meta
    if ext == ".epub":
        return _read_epub(p), meta
    if ext in (".odt", ".ods", ".odp"):
        return _read_odf(p), meta
    if ext == ".rtf":
        return _read_rtf(p), meta
    if ext in (".html", ".htm"):
        return _strip_html(p.read_text(encoding="utf-8", errors="replace")), meta
    if ext == ".pdf":
        return _read_pdf(p, page_start=page_start, page_end=page_end)
    if ext in TEXT_EXTS or ext == "":
        return p.read_text(encoding="utf-8", errors="replace"), meta
    raise ValueError(f"Desteklenmeyen dosya türü ({ext}).")


def run(
    path: str,
    max_chars: int = 8000,
    page_start: int = 0,
    page_end: int = 0,
    action: str = "read",
    query: str = "",
    sheet: str = "",
) -> str:
    p = Path(os.path.expandvars(os.path.expanduser((path or "").strip())))
    if not p.is_file():
        return f"HATA: Dosya bulunamadı: {p}"

    act = (action or "read").strip().lower()
    limit = max(1000, min(int(max_chars or 8000), 25000))
    if act == "pages":
        import pypdf
        needle = " ".join(query.split())
        if p.suffix.lower() != ".pdf" or not needle:
            return "HATA: PDF dosyası ve arama metni gerekli."
        try:
            reader = pypdf.PdfReader(str(p))
            start = max(1, int(page_start or 1))
            end = min(len(reader.pages), int(page_end or len(reader.pages)))
            if end < start or end - start >= 500:
                return "HATA: En fazla 500 sayfalık geçerli bir aralık seçin."
            pattern = re.compile(re.escape(needle), re.IGNORECASE)
            hits = []
            for number in range(start, end + 1):
                line = " ".join((reader.pages[number - 1].extract_text() or "").split())
                match = pattern.search(line)
                if match:
                    hits.append(f"Sayfa {number} · " + line[max(0, match.start()-55):match.start()+125])
            return (f"{len(hits)} sayfada eşleşme bulundu.\n" + "\n".join(hits))[:limit]
        except (OSError, ValueError, pypdf.errors.PyPdfError) as exc:
            return f"HATA: PDF okunamadı ({exc})."
    try:
        text, meta = _extract_document(p, page_start, page_end, sheet)
    except ValueError as exc:
        return f"HATA: {exc} PDF, DOCX, XLSX, PPTX, EPUB, ODT, RTF veya metin dosyası verin."

    if p.suffix.lower() == ".pdf" and not text.strip():
        return (f"PDF dosyasından metin çıkarılamadı ({p.name}). "
                "Belge taranmış görüntü (OCR gerektiren) veya özel sıkıştırmalı olabilir.")

    clean = re.sub(r"\n{3,}", "\n\n", text).strip()

    if act == "info":
        lines_cnt = len(clean.splitlines()) if clean else 0
        words_cnt = len(clean.split()) if clean else 0
        kb = max(1, p.stat().st_size // 1024)
        info = [f"Belge: {p.name} ({kb} KB) | {words_cnt} kelime | {lines_cnt} satır | {len(clean)} karakter"]
        if meta.get("pages"):
            info.append(f"Sayfa sayısı: {meta['pages']}")
        if meta.get("title"):
            info.append(f"Başlık: {meta['title']}")
        if meta.get("author"):
            info.append(f"Yazar: {meta['author']}")
        head = [ln.strip()[:100] for ln in clean.splitlines()[:5] if ln.strip()]
        if head:
            info.append("İlk satırlar:\n- " + "\n- ".join(head))
        return "\n".join(info)

    if act == "search":
        q = (query or "").strip().lower()
        if not q:
            return "HATA: Aranacak kelime (query) belirtilmelidir."
        hits: list[str] = []
        for idx, ln in enumerate(clean.splitlines(), 1):
            if q in ln.lower():
                hits.append(f"Satır {idx}: {ln.strip()[:160]}")
                if len(hits) >= 25:
                    break
        return "\n".join(hits) if hits else f"Belgede '{query}' bulunamadı."

    if len(clean) > limit:
        return clean[:limit] + f"\n\n... [Toplam {len(clean)} karakterden ilk {limit} karakter gösterildi]"
    return clean or "Dosya içeriği boş."

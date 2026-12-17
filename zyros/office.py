"""Dosya üretimi ve doğrulanmış klasörler üzerinden devam eden toplu işler."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
from collections import defaultdict
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, is_zipfile

from zyros.tools.registry import Tool, schema


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe_name(value):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value)).strip()[:75].strip(". ") or "Adsız"
    return "_" + name if Path(name).is_reserved() else name


def check(cancel):
    if cancel.is_set():
        raise InterruptedError("İş durduruldu. Toplu iş için aynı girdilerle tekrar çalıştırın.")


def verify_zip(path):
    with ZipFile(path) as z:
        if sum(item.file_size for item in z.infolist()) > 2_000_000_000:
            raise ValueError("Arşiv doğrulama sınırı aşıldı.")
        if z.testzip() is not None:
            raise ValueError(f"Bozuk arşiv: {path.name}")


def batch(root, key, units, cancel):
    """Her birimi kardeş geçici klasörde üret. Yalnızca sağlam ve aynı işe ait çıktıyı atla."""
    if not units:
        raise ValueError("İşlenecek kayıt yok.")
    root.mkdir(parents=True, exist_ok=True)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Geçersiz hedef klasör.")
    created = skipped = 0
    used = set()
    for label, produce in units:
        check(cancel)
        base = name = safe_name(label)
        i = 1
        while name.casefold() in used:
            i += 1
            name = f"{base} ({i})"
        used.add(name.casefold())
        target = root / name
        marker = "zyros-manifest.json"
        if os.path.lexists(target):
            if target.is_symlink() or (target / marker).is_symlink() or not (target / marker).is_file():
                raise ValueError(f"Hedef dolu: {name}")
            manifest = json.loads((target / marker).read_text("utf8"))
            files = manifest["files"]
            if (manifest["key"] != key or not isinstance(files, dict) or not files
                    or set(files) != {p.name for p in target.iterdir() if p.name != marker}
                    or any((target / f).is_symlink() or digest(target / f) != h for f, h in files.items())):
                raise ValueError(f"Kaynak veya çıktı değişmiş: {name}")
            skipped += 1
            continue
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            folder = Path(tmp) / "output"
            folder.mkdir()
            produce(folder)
            files = {p.name: digest(p) for p in folder.iterdir()}
            if not files:
                raise ValueError("Boş çıktı.")
            (folder / marker).write_text(json.dumps(dict(key=key, files=files), ensure_ascii=False, indent=2), "utf8")
            check(cancel)
            folder.rename(target)
            created += 1
    return f"{created} klasör hazır, {skipped} klasör doğrulandı: {root}"


def append_values(ws, values):
    from openpyxl.cell.cell import Cell
    cells = []
    for v in values:
        if isinstance(v, str) and len(v) > 32767:
            raise ValueError("Excel hücre sınırı aşıldı.")
        cell = Cell(ws, value=v)
        if isinstance(v, str):
            cell.data_type = "s"
        cells.append(cell)
    ws.append(cells)


def products(source, dest, column, cancel):
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Font, PatternFill
    from PIL import Image

    def norm(s):
        return " ".join(str(s or "").casefold().replace("i\u0307", "i").split())

    key = digest(source) + ":" + norm(column)
    names = {norm(column)} if column else {"ürün", "ürün adı", "ürün ismi", "product", "product name", "item name"}
    book = load_workbook(source)
    cached = load_workbook(source, data_only=True)
    groups = defaultdict(lambda: [[], []])
    headers = {}
    issues = []
    count = 0
    for ws in book.worksheets:
        check(cancel)
        if ws.max_row * ws.max_column > 2000000:
            raise ValueError(f"{ws.title} sayfası çok büyük.")
        header = next(((c.row, c.column) for row in ws.iter_rows(max_row=min(30, ws.max_row))
                       for c in row if norm(c.value) in names), None)
        if column and not header:
            raise ValueError(f"{ws.title}: {column} sütunu bulunamadı.")
        if header:
            headers[ws.title] = [cell.value for cell in ws[header[0]]]
        else:
            issues.append(f"{ws.title}: Ürün sütunu yok, sayfa adına göre gruplandı.")
        positions = {}
        merged = {}
        if header:
            for region in ws.merged_cells.ranges:
                if region.min_col == header[1] and region.max_col == header[1]:
                    for r in range(region.min_row, region.max_row + 1):
                        merged[r] = region.min_row
        for r, row in enumerate(ws.iter_rows(), 1):
            if r % 100 == 0:
                check(cancel)
            if not any(c.value is not None for c in row):
                continue
            label = ws.title
            if header:
                if r <= header[0]:
                    continue
                raw = cached[ws.title].cell(merged.get(r, r), header[1]).value
                label = str(raw).strip() if raw is not None else ""
                if not label:
                    label = "_Eşleşmeyen"
                    issues.append(f"{ws.title}!{r} ürün adı yok")
            positions[r] = label
            values = []
            for c in row:
                value = c.value
                if c.data_type == "f":
                    value = cached[ws.title][c.coordinate].value
                    if value is None:
                        value = c.value
                        issues.append(f"{ws.title}!{c.coordinate} hesaplanmamış formül metin olarak korundu")
                if c.data_type == "e":
                    issues.append(f"{ws.title}!{c.coordinate} {value}")
                values.append(value)
            groups[label][0].append((ws.title, r, values))
        for img in ws._images:
            anchor = getattr(img.anchor, "_from", None)
            r = anchor.row + 1 if anchor else None
            label = positions.get(merged.get(r, r), "_Eşleşmeyen") if header else ws.title
            if label == "_Eşleşmeyen":
                issues.append(f"{ws.title}!{r} fotoğraf eşleşmedi")
            groups[label][1].append((ws.title, r, img))
            count += 1

    def export(folder, label):
        rows, photos = groups[label]
        out = Workbook()
        tab = out.active
        tab.title = "Ürün"
        tab.freeze_panes = "C2"
        previous = None
        for title, r, values in rows:
            check(cancel)
            if title != previous:
                columns = headers.get(title) or [f"Sütun {i+1}" for i in range(len(values))]
                append_values(tab, ["Sayfa", "Satır"] + columns)
                for c in tab[tab.max_row]:
                    c.font = Font(bold=True, color="FFFFFF")
                    c.fill = PatternFill("solid", fgColor="16576A")
                previous = title
            append_values(tab, [title, r] + values)
        for key in ("A", "B", "C", "D", "E", "F"):
            tab.column_dimensions[key].width = 24 if key != "B" else 10
        index = out.create_sheet("Fotoğraflar")
        index.append(["Sayfa", "Satır", "Dosya"])
        for i, (title, r, img) in enumerate(photos, 1):
            check(cancel)
            data = img._data()
            with Image.open(BytesIO(data)) as image:
                ext = image.format.lower()
                image.verify()
            filename = f"foto-{i:03d}.{ext}"
            (folder / filename).write_bytes(data)
            append_values(index, [title, r, filename])
        out.save(folder / "tablo.xlsx")
        verify_zip(folder / "tablo.xlsx")

    def summary(folder):
        from openpyxl.chart import BarChart, Reference
        out = Workbook()
        tab = out.active
        tab.title = "Ürün özeti"
        tab.append(["Ürün", "Satır", "Fotoğraf"])
        for label, (rows, photos) in groups.items():
            append_values(tab, [label, len(rows), len(photos)])
        tab.auto_filter.ref = tab.dimensions
        tab.freeze_panes = "A2"
        tab.column_dimensions["A"].width = 42
        if groups:
            end = min(21, tab.max_row)
            chart = BarChart()
            chart.type = "bar"
            chart.title = "Fotoğraf sayısı (ilk 20 grup)"
            chart.add_data(Reference(tab, min_col=3, min_row=1, max_row=end), titles_from_data=True)
            chart.set_categories(Reference(tab, min_col=1, min_row=2, max_row=end))
            tab.add_chart(chart, "E2")
        out.save(folder / "ozet.xlsx")
        verify_zip(folder / "ozet.xlsx")

    if not groups:
        raise ValueError("Ürün satırı veya görsel bulunamadı.")
    units = [(label, lambda folder, k=label: export(folder, k)) for label in groups]
    units.append(("_Özet", summary))
    if issues:
        units.append(("_Kontrol", lambda folder: (folder / "bulgular.txt").write_text("\n".join(issues), "utf8")))
    return batch(dest, key, units, cancel) + f" · {count} fotoğraf, {len(issues)} bulgu"


def word(source, out, fields, rows, image):
    from docx import Document
    from docx.shared import Inches
    doc = Document(source) if source else Document()
    if not source:
        if not any((fields.get("title"), fields.get("text"), rows, image)):
            raise ValueError("Belge içeriği gerekli.")
        if fields.get("title"):
            doc.add_heading(str(fields["title"]), 0)
        if fields.get("text"):
            doc.add_paragraph(str(fields["text"]))

    def paragraphs(container):
        yield from container.paragraphs
        for table in container.tables:
            for row in table.rows:
                for cell in row.cells:
                    yield from paragraphs(cell)

    for paragraph in paragraphs(doc):
        runs = paragraph.runs
        text = "".join(run.text for run in runs)
        offsets = []
        for i, run in enumerate(runs):
            offsets.extend((i, j) for j in range(len(run.text)))
        for match in reversed(list(re.finditer(r"\{\{([^{}]+)\}\}", text))):
            key = match[1].strip()
            if key not in fields:
                continue
            a, start = offsets[match.start()]
            b, end = offsets[match.end()-1]
            if any(run._r.xpath(".//w:drawing | .//w:object | .//w:fldChar") for run in runs[a:b+1]):
                raise ValueError("Şablon alanı görsel veya nesneyle çakışıyor.")
            replacement = runs[a].text[:start] + str(fields[key]) + runs[b].text[end+1:]
            runs[a].text = replacement
            for run in runs[a+1:b+1]:
                run.text = ""
    if rows:
        if not rows[0] or any(not isinstance(r, list) or len(r) != len(rows[0]) for r in rows):
            raise ValueError("Tablo satırlarının sütun sayısı eşit olmalı.")
        table = doc.add_table(rows=0, cols=len(rows[0]))
        if "Table Grid" in doc.styles:
            table.style = "Table Grid"
        for i, row in enumerate(rows):
            for cell, value in zip(table.add_row().cells, row):
                cell.paragraphs[0].add_run(str(value)).bold = i == 0
    if image:
        doc.add_picture(image, width=Inches(4))
    doc.save(out)
    Document(out)
    verify_zip(out)


_pdf_lock = threading.Lock()


def pdf_text(source, out, pages, table, cancel):
    import pypdfium2 as pdf
    from openpyxl import Workbook
    from zyros.ocr import recognize_image

    book = Workbook()
    book.remove(book.active)
    texts = []
    with _pdf_lock, pdf.PdfDocument(source) as doc:
        selection = pages or range(1, len(doc)+1)
        if not selection or len(selection) > 250:
            raise ValueError("1–250 sayfa seçin.")
        for number in selection:
            check(cancel)
            if type(number) is not int or not 1 <= number <= len(doc):
                raise ValueError("Geçersiz sayfa numarası.")
            page = doc[number-1]
            try:
                text_page = page.get_textpage()
                try:
                    text = text_page.get_text_bounded().strip()
                finally:
                    text_page.close()
                if not text:
                    scale = min(3, 2300 / max(page.get_size()))
                    bitmap = page.render(scale=scale)
                    try:
                        lines = recognize_image(bitmap.to_pil().convert("RGB"))
                    finally:
                        bitmap.close()
                    bands = []
                    for line in sorted(lines, key=lambda x: x.center[1]):
                        if not bands or abs(bands[-1][0].center[1]-line.center[1]) > (line.rect[3]-line.rect[1])*0.5:
                            bands.append([])
                        bands[-1].append(line)
                    text = "\n".join("\t".join(l.text for l in sorted(band, key=lambda x: x.rect[0])) for band in bands)
                if not text:
                    raise ValueError(f"{number}. sayfada metin okunamadı.")
                if table:
                    tab = book.create_sheet(f"Sayfa {number}")
                    for line in text.splitlines():
                        append_values(tab, re.split(r"\t+|\s{2,}|\s*[|;]\s*", line.strip()))
                    if tab.max_column < 2:
                        raise ValueError(f"{number}. sayfada sütunlar ayrıştırılamadı.")
                else:
                    texts.append(f"[Sayfa {number}]\n{text}")
            finally:
                page.close()
    if table:
        book.save(out)
        verify_zip(out)
    else:
        out.write_text("\n\n".join(texts), "utf8")


def pdf_pages(sources, pages, out, cancel):
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter()
    for path in sources:
        check(cancel)
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise ValueError("Şifreli PDF açılamadı.")
        for n in pages or range(1, len(reader.pages)+1):
            check(cancel)
            if type(n) is not int or not 1 <= n <= len(reader.pages):
                raise ValueError("Geçersiz PDF sayfa numarası.")
            writer.add_page(reader.pages[n-1])
    if not writer.pages:
        raise ValueError("Boş PDF.")
    writer.write(out)
    if len(PdfReader(out).pages) != len(writer.pages):
        raise ValueError("PDF sayfa doğrulaması başarısız.")


def organize(source, dest, cancel):
    if not source.is_dir() or dest.resolve().is_relative_to(source.resolve()):
        raise ValueError("Hedefi kaynak klasörün dışında seçin.")
    entries = []
    seen = {}
    for path in sorted(source.iterdir()):
        check(cancel)
        if path.is_symlink() or not path.is_file():
            continue
        h = digest(path)
        category = "Diğer"
        if path.suffix.lower() == ".zip" and not is_zipfile(path):
            raise ValueError(f"Geçersiz ZIP: {path.name}")
        if is_zipfile(path):
            verify_zip(path)
            with ZipFile(path) as z:
                category = ("Excel" if "xl/workbook.xml" in z.namelist() else
                            "Word" if "word/document.xml" in z.namelist() else "ZIP")
        else:
            with path.open("rb") as f:
                sig = f.read(8)
            if sig.startswith(b"%PDF-"):
                category = "PDF"
            elif sig.startswith((b"\xff\xd8\xff", b"\x89PNG", b"GIF8")):
                category = "Görsel"
        entries.append((path, h, category, seen.get(h)))
        seen.setdefault(h, path.name)
    if not entries:
        raise ValueError("Kaynakta dosya yok.")
    key = hashlib.sha256(json.dumps([(p.name, h) for p,h,_,_ in entries]).encode()).hexdigest()
    groups = defaultdict(list)
    report = []
    for p, h, category, duplicate in entries:
        name = f"{len(groups[category])+1:04d}-{safe_name(p.stem)}{p.suffix}"
        if not duplicate:
            groups[category].append((p, h, name))
        report.append(dict(source=p.name, sha256=h, duplicate_of=duplicate,
                           output=None if duplicate else f"{category}/{name}"))

    def copy_group(folder, files):
        for p, h, name in files:
            check(cancel)
            shutil.copyfile(p, folder / name)
            if digest(folder / name) != h:
                raise ValueError("Kopya doğrulanamadı.")

    units = [(k, lambda folder, files=v: copy_group(folder, files)) for k,v in groups.items()]
    units.append(("Rapor", lambda folder: (folder / "dosyalar.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf8")))
    return batch(dest, key, units, cancel) + f" · {len(entries)-len(seen)} tekrar"


def run(action, destination, path="", paths=None, pages=None, column="", fields=None,
        rows=None, image="", *, cancel=None):
    cancel = cancel or threading.Event()
    check(cancel)
    if not destination.strip():
        raise ValueError("Hedef gerekli.")
    dest = Path(destination).expanduser().absolute()
    source = Path(path).expanduser() if path else None
    if action in ("products", "organize"):
        if not source:
            raise ValueError("Kaynak gerekli.")
        if action == "products":
            return products(source, dest, column, cancel)
        return organize(source, dest, cancel)
    ext = {"word": ".docx", "pdf_pages": ".pdf", "pdf_text": ".txt", "pdf_table": ".xlsx"}[action]
    if dest.suffix.lower() != ext or os.path.lexists(dest):
        raise ValueError(f"Yeni bir {ext} hedefi seçin.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        out = Path(tmp) / ("output" + ext)
        if action == "word":
            word(source, out, fields or {}, rows, image)
        elif action == "pdf_pages":
            sources = ([source] if source else []) + [Path(p).expanduser() for p in paths or []]
            pdf_pages(sources, pages, out, cancel)
        else:
            if not source:
                raise ValueError("Kaynak PDF gerekli.")
            pdf_text(source, out, pages, action == "pdf_table", cancel)
        check(cancel)
        if not out.stat().st_size:
            raise ValueError("Boş çıktı.")
        if os.name == "nt":
            out.rename(dest)
        else:
            os.link(out, dest)
    return f"Kaydedildi: {dest}"


def register(registry, cancel):
    string = {"type": "string"}
    spec = schema({
        "action": {"type": "string", "enum": ["products", "word", "pdf_pages", "pdf_text", "pdf_table", "organize"]},
        "path": string, "destination": string,
        "column": {"type": "string", "description": "Ürün sütunu başlığı. Otomatik bulunamazsa sayfa adına göre ayırır."},
        "fields": {"type": "object", "description": "Word şablonunda {{alan}} değerleri veya yeni belge için title ve text"},
        "rows": {"type": "array", "items": {"type": "array", "items": string}},
        "image": string,
        "paths": {"type": "array", "items": string, "description": "Sırayla birleştirilecek PDF dosyaları"},
        "pages": {"type": "array", "items": {"type": "integer"}, "description": "Her PDF için 1 tabanlı sayfa sırası"},
    }, ["action", "destination"])
    registry.add(Tool("office_batch",
        "products: XLSX ürün klasörleri, tablolar ve satıra bağlı fotoğraflar. word: DOCX şablon, tablo, resim. "
        "pdf_pages: böl/birleştir/sırala. pdf_text: metin veya OCR. pdf_table: ayrılmış sütunları XLSX'e aktar. "
        "organize: klasördeki dosyaları türüne göre numaralı kopyala, ZIP doğrula ve tekrarları raporla. "
        "products ve organize aynı hedefte doğrulanmış klasörlerden devam eder.",
        spec, lambda **kwargs: run(**kwargs, cancel=cancel), scan_args=True, mutating=True))

"""XLSX üzerinde güvenli metin, sınırlı formül, grafik ve sayısal özet."""
from io import BytesIO
from pathlib import Path
import math
import re
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.formula.tokenizer import Tokenizer
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter, range_boundaries

FUNCTIONS = {"SUM", "AVERAGE", "MIN", "MAX", "IF", "COUNT", "COUNTA", "ROUND", "SUMIF", "COUNTIF", "ABS"}
CELL = r"\$?[A-Z]{1,3}\$?[1-9][0-9]{0,6}"


def _literal(cell, value):
    if isinstance(value, str) and len(value) > 32767:
        raise ValueError(f"{cell.coordinate}: metin 32767 karakteri aşıyor.")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{cell.coordinate}: geçersiz sayı.")
    if isinstance(value, int) and abs(value) >= 10**15:
        raise ValueError(f"{cell.coordinate}: 15 basamaktan uzun tam sayıyı metin olarak girin.")
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"


def _formula(value):
    if not isinstance(value, str) or not value.startswith("=") or not 1 < len(value) <= 1024:
        raise ValueError("Formül = ile başlamalı.")
    for token in Tokenizer(value).items:
        if token.type == "FUNC" and token.subtype == "OPEN" and token.value[:-1].upper() not in FUNCTIONS:
            raise ValueError("Desteklenmeyen işlev. " + ", ".join(sorted(FUNCTIONS)))
        if token.subtype == "RANGE" and not re.fullmatch(f"{CELL}(:{CELL})?", token.value.upper()):
            raise ValueError("Yalnızca aynı sayfadaki hücreler ve aralıklar kullanılabilir.")
        if token.subtype == "RANGE":
            left, first, right, last = range_boundaries(token.value.upper())
            if max(left, right) > 16384 or max(first, last) > 1048576:
                raise ValueError("Formül Excel sınırları dışında hücre içeriyor.")
    return value


def _summary(ws):
    if ws.max_column * ws.max_row > 1_000_000:
        return "HATA: Analiz sınırı bir milyon hücre."
    lines = [f"{ws.title} • {ws.max_row} satır × {ws.max_column} sütun"]
    for index, col in enumerate(ws.iter_cols(max_col=min(40, ws.max_column)), 1):
        nums = [c.value for c in col if type(c.value) in (int, float)]
        formulas = sum(c.data_type == "f" for c in col)
        text = f"{get_column_letter(index)} • {str(col[0].value or '')[:55]} • {len(nums)} sayı"
        if nums:
            text += f", toplam {sum(nums):g}, ortalama {sum(nums)/len(nums):g}, aralık {min(nums):g}–{max(nums):g}"
        lines.append(text + f", {formulas} formül")
    return "\n".join(lines) + "\nİlk 40 sütun incelendi. Formüller hesaba katılmadı."


def _audit(book):
    if sum(ws.max_row * ws.max_column for ws in book.worksheets) > 1_000_000:
        return "HATA: Denetim sınırı bir milyon hücre."
    issues = []
    count = 0
    for ws in book.worksheets:
        headers = set()
        for row in ws.iter_rows():
            for cell in row:
                value = str(cell.value or "").strip().casefold()
                reason = ""
                if cell.data_type == "e":
                    reason = "Excel hatası " + value.upper()
                elif cell.data_type == "f" and "#ref!" in value:
                    reason = "Olası bozuk başvuru"
                elif cell.row == 1 and value:
                    if value in headers:
                        reason = "Yinelenen başlık"
                    headers.add(value)
                if reason:
                    count += 1
                    if count <= 50:
                        issues.append(f"{ws.title}!{cell.coordinate} · {reason}")
    return "\n".join([f"{len(book.worksheets)} sayfa · {count} bulgu (en fazla 50 gösterilir).",
                      "İlk satır başlık kabul edildi. Formüller hesaplanmadı.", *issues])


def _chart(ws, cells, kind):
    left, first, right, last = range_boundaries(cells)
    if not all((left, first, right, last)) or not (left < right <= ws.max_column and first < last <= ws.max_row):
        raise ValueError("Grafik için başlık satırı, kategori ve değer sütunları gerekli.")
    if right - left > 20 or last - first > 10000:
        raise ValueError("Grafik en fazla 20 seri ve 10.000 kategori içerebilir.")
    chart = {"bar": BarChart, "line": LineChart}[kind]()
    chart.add_data(Reference(ws, min_col=left + 1, max_col=right, min_row=first, max_row=last),
                   titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=left, min_row=first + 1, max_row=last))
    ws.add_chart(chart, get_column_letter(right + 2) + str(first))


def run(action: str = "", path: str = "", destination: str = "", sheet: str = "",
        rows: list | None = None, cells: dict | None = None, area: str = "", chart: str = "bar") -> str:
    if action not in ("analyze", "audit", "create", "append", "edit", "formula", "chart"):
        return "HATA: Geçersiz işlem."
    src, out = Path(path).expanduser(), Path(destination).expanduser()
    if action not in ("analyze", "audit") and (out.suffix.lower() != ".xlsx" or out.exists()):
        return "HATA: destination için yeni bir .xlsx yolu verin."
    try:
        if action == "create":
            if len(sheet) > 31:
                return "HATA: Sayfa adı en fazla 31 karakter olabilir."
            wb = Workbook()
            ws = wb.active
            ws.title = sheet or "Veriler"
            ws.freeze_panes = "A2"
        else:
            if src.suffix.lower() != ".xlsx" or not src.is_file():
                return "HATA: Kaynak .xlsx dosyası bulunamadı."
            with ZipFile(src) as zf:
                if sum(f.file_size for f in zf.infolist()) > 96 * 1024**2:
                    return "HATA: Çalışma kitabı çok büyük."
            wb = load_workbook(src, rich_text=True)
            if action == "audit":
                return _audit(wb)
            if sheet and sheet not in wb.sheetnames:
                return "HATA: Sayfa bulunamadı. Mevcut sayfalar: " + ", ".join(wb.sheetnames[:20])
            ws = wb[sheet] if sheet else wb.active
            if action == "analyze":
                return _summary(ws)
        if action in ("create", "append"):
            if not isinstance(rows, list) or not rows or not all(isinstance(row, list) and row for row in rows):
                return "HATA: rows boş olmayan satırlardan oluşmalı."
            offset = 0 if action == "create" else ws.max_row
            if offset == 1 and ws.max_column == 1 and ws["A1"].value is None:
                offset = 0
            if offset + len(rows) > 1048576 or any(len(row) > 16384 for row in rows):
                return "HATA: Excel satır veya sütun sınırı aşıldı."
            for i, row in enumerate(rows, offset + 1):
                for j, value in enumerate(row, 1):
                    dest = ws.cell(i, j)
                    _literal(dest, value)
                    if i == 1 and action == "create":
                        dest.font = Font(bold=True, color="FFFFFF")
                        dest.fill = PatternFill("solid", fgColor="155E75")
        else:
            if action == "chart":
                _chart(ws, area or ws.dimensions, chart)
            else:
                if not isinstance(cells, dict) or not cells:
                    return "HATA: cells içinde hücre ve değer belirtin."
                for address, value in cells.items():
                    if not re.fullmatch(CELL, address.upper()):
                        return "HATA: Geçersiz hücre adresi."
                    target = ws[address]
                    if target.column > 16384:
                        return "HATA: Excel sütun sınırı aşıldı."
                    if action == "formula":
                        target.value = _formula(value)
                    else:
                        _literal(target, value)
        buf = BytesIO()
        wb.save(buf)
        with ZipFile(buf) as package:
            if package.testzip() is not None:
                raise ValueError("Çıktı paketi doğrulanamadı.")
        stream = out.open("xb")
        try:
            with stream:
                if stream.write(buf.getbuffer()) != buf.getbuffer().nbytes:
                    raise OSError("Eksik yazma")
        except BaseException:
            out.unlink(missing_ok=True)
            raise
        return f"Excel dosyası kaydedildi • {out}" + (" • Formül Excel'de hesaplanır." if action == "formula" else "")
    except Exception as exc:
        return f"HATA: Excel işlemi başarısız ({exc})."

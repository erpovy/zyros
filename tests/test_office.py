import json
import threading
from zipfile import ZipFile

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image as Photo
from PIL import Image
from pypdf import PdfReader, PdfWriter

from zyros import office
from zyros.tools.registry import Registry


def test_products_resume_and_verify(tmp_path):
    src, dest = tmp_path / "src.xlsx", tmp_path / "products"
    image = tmp_path / "pic.png"
    Image.new("RGB", (30, 20), "red").save(image)
    book = Workbook()
    ws = book.active
    ws.append(["Ürün Adı", "Fiyat"])
    ws.append(["A/B", 20])
    ws.append([None, 30])
    ws.merge_cells("A2:A3")
    ws.append(["A:B", "=2+2"])
    ws.add_image(Photo(image), "D3")
    ws.add_image(Photo(image), "D8")
    other = book.create_sheet("Diğer")
    other.append(["Product", "Price"])
    other.append(["A/B", 99])
    book.save(src)
    before = src.read_bytes()
    result = office.run("products", str(dest), str(src))
    assert src.read_bytes() == before
    assert "2 fotoğraf" in result
    summary = load_workbook(dest / "_Özet" / "ozet.xlsx").active
    assert summary["C2"].value == 1 and len(summary._charts) == 1
    table = dest / "A_B" / "tablo.xlsx"
    assert (table.parent / "foto-001.png").read_bytes() == image.read_bytes()
    assert (dest / "_Eşleşmeyen" / "foto-001.png").exists()
    assert load_workbook(table).active["D5"].value == 99
    assert load_workbook(dest / "A_B (2)" / "tablo.xlsx").active["D2"].data_type == "s"
    assert "0 klasör hazır" in office.run("products", str(dest), str(src))
    table.write_bytes(b"changed")
    with pytest.raises(ValueError):
        office.run("products", str(dest), str(src))
    assert table.read_bytes() == b"changed"


def test_cancel_and_resume(tmp_path):
    src = tmp_path / "test.xlsx"
    b = Workbook()
    b.active.append(["first"])
    b.create_sheet("B").append(["second"])
    b.save(src)
    dest = tmp_path / "batch"
    class Stop:
        def is_set(self):
            return (dest / "Sheet").exists()
    with pytest.raises(InterruptedError):
        office.run("products", str(dest), str(src), cancel=Stop())
    assert not (dest / "B").exists()
    assert "3 klasör hazır, 1 klasör doğrulandı" in office.run("products", str(dest), str(src))
    assert (dest / "B" / "tablo.xlsx").exists()
    assert (dest / "_Özet" / "ozet.xlsx").exists()
    assert (dest / "_Kontrol" / "bulgular.txt").exists()


def test_word_split_runs_table_and_photo(tmp_path):
    template = tmp_path / "template.docx"
    doc = Document()
    p = doc.add_paragraph()
    p.add_run("Sayın {{ad").bold = True
    p.add_run("}}!")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "{{ad}}"
    doc.save(template)
    image = tmp_path / "pic.png"
    Image.new("RGB", (20, 30)).save(image)
    out = tmp_path / "out.docx"
    office.run("word", str(out), str(template), fields={"ad": "Çağrı"},
               rows=[["Ad", "Fiyat"], ["Kazan", "52"]], image=str(image))
    result = Document(out)
    assert result.paragraphs[0].text == "Sayın Çağrı!"
    assert result.paragraphs[0].runs[0].bold
    assert result.tables[0].cell(0, 0).text == "Çağrı"
    assert result.tables[1].cell(1, 1).text == "52"
    assert len(result.inline_shapes) == 1
    assert Document(template).paragraphs[0].text.endswith("{{ad}}!")


def test_pdf_order(tmp_path):
    paths = []
    for i in range(2):
        writer = PdfWriter()
        for width in [100, 200]:
            writer.add_blank_page(width+i, 400)
        path = tmp_path / f"{i}.pdf"
        writer.write(path)
        paths.append(str(path))
    out = tmp_path / "out.pdf"
    office.run("pdf_pages", str(out), paths=paths, pages=[2, 1])
    assert [p.mediabox.width for p in PdfReader(out).pages] == [200, 100, 201, 101]
    with pytest.raises(ValueError):
        office.run("pdf_pages", str(tmp_path/"bad.pdf"), paths=paths, pages=[0])
    assert not (tmp_path/"bad.pdf").exists()


def test_pdf_text_and_table(tmp_path):
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    src = tmp_path / "table.pdf"
    w = PdfWriter()
    p = w.add_blank_page(400, 400)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    p["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): w._add_object(font)})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 16 Tf 20 310 Td (Product|Price) Tj 0 -30 Td (Tea|=2+2) Tj ET")
    p[NameObject("/Contents")] = w._add_object(stream)
    w.write(src)
    text, table = tmp_path / "a.txt", tmp_path / "a.xlsx"
    office.run("pdf_text", str(text), str(src))
    assert "Tea" in text.read_text("utf8")
    office.run("pdf_table", str(table), str(src))
    cell = load_workbook(table).active["B2"]
    assert cell.value == "=2+2" and cell.data_type == "s"


def test_scan_ocr(tmp_path, monkeypatch):
    from zyros import ocr
    src = tmp_path / "scan.pdf"
    Image.new("RGB", (400, 200), "white").save(src)
    monkeypatch.setattr(ocr, "recognize_image", lambda image: [ocr.OcrLine("Çay", (2, 2, 30, 20))])
    out = tmp_path / "scan.txt"
    office.run("pdf_text", str(out), str(src))
    assert "Çay" in out.read_text("utf8")
    with pytest.raises(ValueError):
        office.run("pdf_table", str(tmp_path / "bad.xlsx"), str(src))


def test_copy_duplicates_and_zip(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    for name in ["b", "a"]:
        (src/name).write_bytes(b"same")
    with ZipFile(src/"fake.bin", "w") as z:
        z.writestr("test", "ok")
    dest = tmp_path/"out"
    assert "1 tekrar" in office.run("organize", str(dest), str(src))
    assert (dest/"ZIP"/"0001-fake.bin").exists()
    assert len(list(src.iterdir())) == 3
    report = json.loads((dest/"Rapor"/"dosyalar.json").read_text("utf8"))
    assert report[1]["duplicate_of"] == "a"


@pytest.mark.parametrize("name", ["../x", "CON", "NUL.txt", "..", "a:b", "a?b"])
def test_safe_names(name):
    from pathlib import PureWindowsPath
    path = PureWindowsPath(office.safe_name(name))
    assert len(path.parts) == 1 and not path.is_reserved() and path.name != ".."


def test_registry_and_overwrite(tmp_path):
    reg = Registry()
    office.register(reg, threading.Event())
    assert reg.get("office_batch").mutating
    out = tmp_path / "report.docx"
    args = dict(action="word", destination=str(out), fields={"title":"Test"})
    assert "Kaydedildi" in reg.execute("office_batch", args, lambda _: True)
    before = out.read_bytes()
    assert reg.execute("office_batch", args, lambda _: True).startswith("HATA")
    assert before == out.read_bytes()


def test_broken_archive_aborts_before_copy(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "file.zip").write_bytes(b"invalid")
    with pytest.raises(ValueError):
        office.run("organize", str(tmp_path/"dest"), str(src))
    assert not (tmp_path/"dest").exists()


def test_invalid_column(tmp_path):
    path = tmp_path / "book.xlsx"
    Workbook().save(path)
    with pytest.raises(ValueError):
        office.run("products", str(tmp_path/"dest"), str(path), column="missing")
    assert not (tmp_path/"dest").exists()


def test_workflow_office_undo(tmp_path):
    from zyros.tasks import TaskCenter, validate_steps
    reg = Registry()
    cancel = threading.Event()
    office.register(reg, cancel)
    center = TaskCenter(tmp_path)
    reg.before_tool = center.before_tool
    reg.after_tool = lambda name, args, result, token: center.after_tool(name, result, token)
    out = tmp_path / "test.docx"
    steps = validate_steps([dict(tool="office_batch", args=dict(
        action="word", destination=str(out), fields={"text":"Hello"}))], reg)
    job = center.create("Belge", 1, steps=steps)
    plan, cursor = center.start(job)
    center.finish(*center.run_steps(plan, cursor, reg, lambda _: True, cancel, lambda *args: None))
    row = center.history(1)[0]
    assert row["status"] == "done" and out.exists()
    center.undo(row["events"][0]["id"], 1)
    assert not out.exists() and next(tmp_path.glob(".zyros-undo-*.docx"))

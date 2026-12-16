from pathlib import Path
from zipfile import ZipFile

import pytest
from lxml import etree
from openpyxl import Workbook, load_workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from zyros.builtin_skills.arsiv_islem import skill as archive
from zyros.builtin_skills.excel_islem import skill as excel
from zyros.builtin_skills.pdf_oku_ozetle import skill as pdf
from zyros.builtin_skills.word_belge import skill as word


def test_append_to_named_sheet(tmp_path):
    src, out = tmp_path / "src.xlsx", tmp_path / "out.xlsx"
    book = Workbook()
    book.active["A1"] = "=1+2"
    book.create_sheet("Ürünler").append(["Ad", "Fiyat"])
    book.save(src)
    before = src.read_bytes()
    rows = [["=1+1", 15], ["Çay", 22]]
    assert "kaydedildi" in excel.run("append", str(src), str(out), "Ürünler", rows)
    assert src.read_bytes() == before
    result = load_workbook(out)
    assert result.active["A1"].value == "=1+2"
    assert result["Ürünler"]["A2"].data_type == "s"
    assert result["Ürünler"]["B3"].value == 22


@pytest.mark.parametrize("value", ["a" * 32768, float("nan"), float("inf"), 1234567890123456])
def test_no_silent_cell_loss(tmp_path, value):
    out = tmp_path / "data.xlsx"
    assert "A1" in excel.run("create", destination=str(out), rows=[[value]])
    assert not out.exists()


@pytest.mark.parametrize("skill,ext,values", [
    (excel, ".xlsx", {"rows": [["a"]]}),
    (word, ".docx", {"text": "Belge"}),
])
def test_disk_full_cleanup(tmp_path, monkeypatch, skill, ext, values):
    out = tmp_path / ("out" + ext)
    original = Path.open

    class BrokenWriter:
        def __enter__(self):
            self.file = original(out, "xb")
            return self

        def write(self, data):
            self.file.write(data[:20])
            raise OSError("disk full")

        def __exit__(self, *args):
            self.file.close()

    def open_file(path, mode="r", *args, **kwargs):
        if path == out and mode == "xb":
            return BrokenWriter()
        return original(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_file)
    assert skill.run("create", destination=str(out), **values).startswith("HATA")
    assert not out.exists()


def test_word_append_preserves_section_and_media(tmp_path):
    src, out = tmp_path / "src.docx", tmp_path / "out.docx"
    doc = word._new("", "Özgün")
    etree.SubElement(doc.find(word.W + "body"), word.W + "sectPr")
    with ZipFile(src, "w") as z:
        z.writestr("[Content_Types].xml", word.CONTENT_TYPES)
        z.writestr("_rels/.rels", word.RELS)
        z.writestr("word/document.xml", etree.tostring(doc))
        z.writestr("word/media/logo.png", b"same")
    before = src.read_bytes()
    assert "kaydedildi" in word.run("append", str(out), str(src), "Ad\tFiyat\nÇay\t22", bold=True)
    assert src.read_bytes() == before
    with ZipFile(out) as z:
        body = etree.fromstring(z.read("word/document.xml")).find(word.W + "body")
        assert body[-1].tag == word.W + "sectPr"
        assert body[0].find(".//" + word.W + "b") is None
        assert z.read("word/media/logo.png") == b"same"
    assert pdf.run(str(out)) == "Özgün\nAd\tFiyat\nÇay\t22"


@pytest.mark.parametrize("ext", ["docx", "xlsx", "pdf"])
def test_invalid_package(tmp_path, ext):
    path = tmp_path / ("bad." + ext)
    path.write_bytes(b"not a document")
    assert pdf.run(str(path)).startswith("HATA")


@pytest.fixture
def document(tmp_path):
    path = tmp_path / "pages.pdf"
    writer = PdfWriter()
    page = writer.add_blank_page(300, 300)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 50 100 Td (FIRST) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer.add_blank_page(300, 300)
    writer.write(str(path))
    return str(path)


def test_empty_selection_never_falls_back(document):
    assert "FIRST" in pdf.run(document, page_end=1)
    assert "OCR" in pdf.run(document, page_start=2)
    assert "FIRST" not in pdf.run(document, page_start=2)
    assert "Sayfa 1" in pdf.run(document, action="pages", query="first")
    assert "Sayfa sayısı: 2" in pdf.run(document, action="info", page_start=2)


@pytest.mark.parametrize("action", ["read", "search", "pages"])
@pytest.mark.parametrize("start,end", [(2, 1), (1, 3), (-1, 1)])
def test_invalid_pdf_selection(document, action, start, end):
    result = pdf.run(document, action=action, page_start=start, page_end=end, query="FIRST")
    assert result.startswith("HATA") and "FIRST" not in result


def test_password_pdf(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.encrypt("test")
    path = tmp_path / "locked.pdf"
    writer.write(str(path))
    assert "Parola" in pdf.run(str(path))


@pytest.mark.parametrize("ext", ["zip", "tar.gz", "tar.xz"])
def test_archive_preserves_destinations(tmp_path, ext):
    src, out = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    (src / "a.txt").write_bytes(b"one")
    (src / "b.txt").write_bytes(b"two")
    dest = str(tmp_path / ("archive." + ext))
    assert "oluşturuldu" in archive.run("zip", str(src), dest)
    assert archive.run("zip", str(src), dest).startswith("HATA")
    (out / "src").mkdir(parents=True)
    (out / "src/b.txt").write_bytes(b"old")
    assert archive.run("unzip", dest, str(out)).startswith("HATA")
    assert (out / "src/b.txt").read_bytes() == b"old"
    assert not (out / "src/a.txt").exists()
    assert archive.run("unzip", dest, str(out), member="*.xls").startswith("HATA")
    assert "1 dosya" in archive.run("unzip", dest, str(out), member="a.txt")
    assert (out / "src/a.txt").read_bytes() == b"one"


def test_add_is_transactional(tmp_path, monkeypatch):
    src, dest = tmp_path / "a.txt", tmp_path / "backup.zip"
    src.write_bytes(b"new")
    with ZipFile(dest, "w") as z:
        z.writestr("old.txt", b"old")
    before = dest.read_bytes()
    with monkeypatch.context() as m:
        def fail(*args, **kwargs):
            raise OSError("disk full")
        m.setattr(ZipFile, "write", fail)
        assert archive.run("add", str(src), str(dest)).startswith("HATA")
        assert dest.read_bytes() == before
    assert "eklendi" in archive.run("add", str(src), str(dest))
    assert archive.run("add", str(src), str(dest)).startswith("HATA")
    with ZipFile(dest) as z:
        assert z.read("old.txt") == b"old" and z.read("a.txt") == b"new"


def test_partial_extraction_rolls_back(tmp_path, monkeypatch):
    src, out = tmp_path / "a.zip", tmp_path / "out"
    with ZipFile(src, "w") as z:
        z.writestr("a", b"a")
        z.writestr("b", b"second")
    def fail(source, target, length):
        target.write(source.read(1))
        if target.name.endswith("b"):
            raise OSError("disk full")
    monkeypatch.setattr(archive.shutil, "copyfileobj", fail)
    assert archive.run("unzip", str(src), str(out)).startswith("HATA")
    assert not out.exists()


def test_sheet_selection_and_sparse_cells(tmp_path):
    path = tmp_path / "many.xlsx"
    book = Workbook()
    book.active.title = "Veri1"
    for index in range(2, 12):
        ws = book.create_sheet(f"Veri{index}")
        ws["A1"] = f"code-{index}"
        ws["C1"] = index
    book.save(path)
    assert pdf.run(str(path), sheet="10") == "[Veri10]\ncode-10 |  | 10"
    assert "code-10" not in pdf.run(str(path), sheet="Veri1")
    assert pdf.run(str(path), sheet="missing").startswith("HATA")


@pytest.mark.parametrize("formula", ["=XFE1", "=SUM(A1:A1048577)"])
def test_formula_bounds(tmp_path, formula):
    src, out = tmp_path / "in.xlsx", tmp_path / "out.xlsx"
    Workbook().save(src)
    assert excel.run("formula", str(src), str(out), cells={"B1": formula}).startswith("HATA")
    assert not out.exists()

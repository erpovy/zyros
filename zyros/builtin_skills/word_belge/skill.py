"""DOCX üretir veya gövde metnini mevcut paketi koruyarak biçimlendirir."""
from io import BytesIO
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree as xml

NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = "{" + NS + "}"
CONTENT_TYPES = """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
RELS = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""


def _new(title, text):
    document = xml.Element(W + "document", nsmap={"w": NS})
    body = xml.SubElement(document, W + "body")
    for line in ([title] if title else []) + text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        p = xml.SubElement(body, W + "p")
        r = xml.SubElement(p, W + "r")
        for index, part in enumerate(line.split("\t")):
            if index:
                xml.SubElement(r, W + "tab")
            node = xml.SubElement(r, W + "t")
            node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            node.text = part
    return document


def _set(parent, name, **attrs):
    elem = parent.find(W + name)
    if elem is None:
        elem = xml.SubElement(parent, W + name)
    for key, value in attrs.items():
        elem.set(W + key, str(value))


def _style(document, has_title, size, color, bold):
    for i, r in enumerate(document.iter(W + "r")):
        props = r.find(W + "rPr")
        if props is None:
            props = xml.Element(W + "rPr")
            r.insert(0, props)
        title = has_title and i == 0
        if title or bold is not None:
            _set(props, "b", val=int(title or bold))
        if title or color:
            _set(props, "color", val="155E75" if title else color)
        if title or size:
            _set(props, "sz", val=(size + 8 if title else size) * 2)


def run(action: str = "", destination: str = "", path: str = "", text: str = "", title: str = "",
        size: int = 0, color: str = "", bold: bool | None = None) -> str:
    out = Path(destination).expanduser()
    if out.suffix.lower() != ".docx" or out.exists():
        return "HATA: Yeni bir .docx hedefi seçin."
    if (size and not 6 <= size <= 72) or (color and not re.fullmatch("[0-9a-fA-F]{6}", color)):
        return "HATA: Boyut 6–72 punto ve renk 6 basamaklı onaltılık kod olmalı."
    try:
        buf = BytesIO()
        with ZipFile(buf, "w", compression=ZIP_DEFLATED) as new:
            if action == "create" and text.strip():
                doc = _new(title, text)
                size = size or 11
                new.writestr("[Content_Types].xml", CONTENT_TYPES)
                new.writestr("_rels/.rels", RELS)
            elif (action == "format" and (size or color or bold is not None)) or (action == "append" and text.strip()):
                source = Path(path).expanduser()
                if source.suffix.lower() != ".docx" or not source.is_file():
                    return "HATA: Kaynak .docx bulunamadı."
                with ZipFile(source) as old:
                    if sum(f.file_size for f in old.infolist()) > 96 * 1024**2:
                        return "HATA: Belge çok büyük."
                    parser = xml.XMLParser(resolve_entities=False, no_network=True)
                    doc = xml.fromstring(old.read("word/document.xml"), parser)
                    body = doc.find(W + "body")
                    if doc.tag != W + "document" or body is None or doc.getroottree().docinfo.doctype:
                        return "HATA: Geçersiz DOCX gövdesi."
                    if len(set(old.namelist())) != len(old.namelist()):
                        return "HATA: DOCX paketinde yinelenen dosyalar var."
                    if action == "append":
                        extra = _new(title, text)
                        _style(extra, bool(title), size, color, bold)
                        section = body.find(W + "sectPr")
                        index = body.index(section) if section is not None else len(body)
                        body[index:index] = list(extra.find(W + "body"))
                    for f in old.infolist():
                        if f.filename != "word/document.xml":
                            new.writestr(f.filename, old.read(f))
            else:
                return "HATA: create/append için metin, format için boyut, renk veya kalınlık gerekli."
            if action != "append":
                _style(doc, action == "create" and bool(title), size, color, bold)
            new.writestr("word/document.xml", xml.tostring(doc, encoding="UTF-8", xml_declaration=True))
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
        return f"Word belgesi kaydedildi • {out}"
    except Exception as exc:
        return f"HATA: Belge kaydedilemedi ({exc})."

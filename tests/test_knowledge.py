"""Bilgi tabanı testleri yalnızca geçici, yerel dosyaları kullanır."""
from __future__ import annotations

import json
import os
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from zyros import knowledge
from zyros.knowledge import KnowledgeBase
from zyros.tools.registry import Registry


@pytest.fixture
def kb(tmp_path):
    kb = KnowledgeBase(tmp_path / "data")
    yield kb
    kb.close()


@pytest.fixture
def docs(tmp_path):
    root = tmp_path / "Belgelerim"
    root.mkdir()
    return root


def test_no_boot_scan_and_read_only_tool(kb, docs, tmp_path):
    (docs / "özet.md").write_text("Yeni bütçe açıklandı", encoding="utf-8")
    reg = Registry()
    kb.register(reg)
    assert [t.name for t in reg.all()] == ["search_knowledge"]
    assert not reg.get("search_knowledge").mutating
    assert not kb.status()["folders"]
    assert not kb.reindex()["files"]
    assert reg.execute("search_knowledge", {"query": "bütçe"}, lambda _: False) == "[]"
    assert not (tmp_path / "data").exists()
    assert kb.add_folder(docs)["files"] == 1
    result = json.loads(reg.execute("search_knowledge", {"query": "butce"}, lambda _: False))
    assert "özet.md · bölüm 1" in result[0]["source"]
    assert result[0]["text"] == "Yeni bütçe açıklandı"


@pytest.mark.parametrize("fallback", [False, True])
def test_turkish_code_and_bounded_search(kb, docs, monkeypatch, fallback):
    if fallback:
        monkeypatch.setattr(knowledge, "_enable_fts", lambda db: False)
    (docs / "olay.txt").write_text("Işıklar ve trafik.", encoding="cp1254")
    (docs / "özet.md").write_text("İSTANBUL IŞIKLARI ÇĞÖŞÜ", encoding="utf-8")
    (docs / "hesap.py").write_text("def toplam_ucret(): return 1570", encoding="utf-8")
    state = kb.add_folder(docs)
    assert state["files"] == state["chunks"] == 3
    if fallback:
        assert not state["fts"]
    assert kb.search("isik istanbul", limit=1)[0]["name"] == "özet.md"
    assert len(kb.search("IŞIK")) == 2
    assert kb.search("cgOsu")[0]["text"].endswith("ÇĞÖŞÜ")
    assert kb.search("toplam_ücret")[0]["name"] == "hesap.py"
    assert kb.search("trafik")[0]["text"] == "Işıklar ve trafik."
    assert not kb.search('"%_*?!()')
    assert not kb.search(" ")
    assert kb.search('"İstanbul" OR %') and kb.search("hesap.py")


def test_update_remove_and_persist(kb, docs, tmp_path, monkeypatch):
    source = docs / "bir.txt"
    source.write_text("erkenci", encoding="utf-8")
    other = tmp_path / "Diğer"
    other.mkdir()
    kept = other / "iki.md"
    kept.write_text("akşam", encoding="utf-8")
    kb.add_folder(docs)
    assert kb.add_folder(other)["files"] == 2
    assert kb.add_folder(docs)["unchanged"] == 1
    kb.close()
    kb = KnowledgeBase(tmp_path / "data")
    try:
        assert kb.search("erken")[0]["path"] == str(source)
        read = knowledge._read_chunks
        calls = []

        def counted(path, scan):
            calls.append(path)
            return read(path, scan)

        monkeypatch.setattr(knowledge, "_read_chunks", counted)
        assert kb.reindex()["unchanged"] == 2
        assert not calls
        source.write_text("Güncelleme", encoding="utf-8")
        assert kb.reindex()["indexed"] == 1
        assert calls == [source]
        assert not kb.search("erkenci") and kb.search("guncel")
        source.unlink()
        assert kb.reindex()["removed"] == 1
        assert not kb.search("güncel")
        assert kb.remove_folder(other)["removed"] == 1
        assert kept.read_text(encoding="utf-8") == "akşam"
        assert not kb.remove_folder(other)["ok"]
        kb.close()
        assert not kb.search("aksam") and kb.status()["files"] == 0
        assert len(kb.status()["folders"]) == 1
    finally:
        kb.close()


def test_docx_and_real_pdf_page_numbers(kb, docs):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    with zipfile.ZipFile(docs / "örnek.docx", "w") as doc:
        doc.writestr("word/document.xml", '<d xmlns:w="urn:w"><w:p>Toplantı kararları</w:p></d>')
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    page = writer.add_blank_page(width=200, height=200)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 12 100 Td (Cappadocia report) Tj ET")
    page[NameObject("/Contents")] = stream
    writer.write(docs / "rapor.pdf")
    assert kb.add_folder(docs)["files"] == 2
    assert kb.search("toplanti")[0]["name"] == "örnek.docx"
    hit = kb.search("cappadocia")[0]
    assert hit["page"] == 2 and hit["source"].endswith("rapor.pdf · sayfa 2")
    assert hit["text"] == "Cappadocia report"


def test_boundaries_errors_and_stale_content(kb, docs, monkeypatch):
    monkeypatch.setattr(knowledge, "_MAX_CHUNKS", 2)
    text = "x" * 945 + " eşiği geçen cümle " + "a" * 5000
    (docs / "uzun.txt").write_text(text, encoding="utf-8")
    (docs / "bozuk.docx").write_bytes(b"not a zip")
    source = docs / "kısa.txt"
    source.write_text("Eskiden", encoding="utf-8")
    with (docs / "buyuk.md").open("wb") as file:
        file.truncate(knowledge._MAX_BYTES + 1)
    state = kb.add_folder(docs)
    assert state["files"] == 2 and state["chunks"] == 3 and len(state["errors"]) == 3
    hits = kb.search("geçen")
    assert any("eşiği geçen cümle" in hit["text"] for hit in hits)
    assert all(len(hit["text"]) <= knowledge._CHUNK_LEN for hit in hits)
    source.write_bytes(b"\0binary content")
    assert kb.reindex()["removed"] == 1
    assert not kb.search("eskiden")


def test_folder_privacy_and_missing_source(kb, docs, tmp_path):
    for name in [".env", ".env.local", "client_secret.json", "passwords.txt", "id_rsa.txt",
                 ".cache/not.txt", "node_modules/run.js", "private-key.json", "gizli.log"]:
        path = docs / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("paylaşılmasın", encoding="utf-8")
    nested = docs / "notlar"
    nested.mkdir()
    (nested / "notlar.txt").write_text("paylaşılabilir", encoding="utf-8")
    assert not kb.add_folder(tmp_path / "yok")["ok"]
    assert not kb.add_folder("")["ok"]
    assert not kb.add_folder(docs / ".cache")["ok"]
    assert kb.add_folder(docs)["files"] == 1
    assert not kb.add_folder(nested)["ok"] and not kb.add_folder(tmp_path)["ok"]
    assert not kb.search("paylasilmasin") and kb.search("paylasilabilir")
    docs.rename(tmp_path / "moved")
    result = kb.reindex()
    assert result["errors"] and result["removed"] == 1 and not kb.search("paylasilabilir")
    assert kb.remove_folder(docs)["ok"]


def test_data_directory_and_link_exclusion(tmp_path, docs):
    data = docs / "Zyros"
    data.mkdir()
    (data / "prefs.json").write_text("paylaşılmasın", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("paylaşılmasın", encoding="utf-8")
    os.link(outside, docs / "link.txt")
    kb = KnowledgeBase(data)
    try:
        assert not kb.add_folder(data)["ok"]
        assert kb.add_folder(docs)["files"] == 0
        assert not kb.search("paylasilmasin")
    finally:
        kb.close()


def test_concurrent_reads_and_scans(kb, docs):
    (docs / "kaynak.txt").write_text("ortak içerik", encoding="utf-8")
    kb.add_folder(docs)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(kb.search, "ortak") if i % 2 else pool.submit(kb.reindex) for i in range(18)]
    for i, job in enumerate(jobs):
        result = job.result()
        assert len(result) == 1 if i % 2 else result["unchanged"] == 1

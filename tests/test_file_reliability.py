import json
from pathlib import Path

import pytest
from PIL import Image

from zyros.builtin_skills.gorsel_islem import skill as images
from zyros.builtin_skills.indirilenler_duzenle import skill as folders


@pytest.mark.parametrize("ratio", ["1:0", "0:1", "nan:1", "1:9999"])
def test_invalid_crop_does_not_write(tmp_path, ratio):
    src = tmp_path / "input.png"
    Image.new("RGB", (16, 16)).save(src)
    assert images.run("crop", str(src), ratio=ratio).startswith("HATA")
    assert list(tmp_path.iterdir()) == [src]


def test_batch_collisions_and_corrupt_input(tmp_path):
    (tmp_path / "broken.png").write_bytes(b"bad")
    for name in ("a.jpg", "a.png"):
        Image.new("RGB", (10, 5)).save(tmp_path / name)
    out = tmp_path / "cikti"
    out.mkdir()
    (out / "a.png").write_bytes(b"old")
    result = images.run("batch", str(tmp_path), format="png", width=20)
    assert result.startswith("HATA") and "broken.png" in result
    assert (out / "a.png").read_bytes() == b"old"
    for name in ("a_1.png", "a_2.png"):
        with Image.open(out / name) as image:
            assert image.size == (20, 10)


@pytest.mark.parametrize("action", ["to_pdf", "convert", "compress", "resize"])
def test_existing_output_is_preserved(tmp_path, action):
    src = tmp_path / "a.png"
    Image.new("RGB", (16, 16)).save(src)
    out = tmp_path / ("a.pdf" if action == "to_pdf" else "a.jpg")
    out.write_bytes(b"original")
    assert images.run(action, str(src), str(out), width=8, max_kb=4).startswith("HATA")
    assert out.read_bytes() == b"original"


def test_write_failure_removes_partial_output(tmp_path, monkeypatch):
    src = tmp_path / "a.png"
    Image.new("RGB", (8, 8)).save(src)
    def fail(self, stream, **kwargs):
        stream.write(b"incomplete")
        raise OSError("disk full")
    monkeypatch.setattr(Image.Image, "save", fail)
    dest = tmp_path / "b.jpg"
    assert images.run("convert", str(src), str(dest)).startswith("HATA")
    assert not dest.exists()


def test_size_bound_and_encoding(tmp_path):
    src = tmp_path / "noise.png"
    Image.effect_noise((400, 400), 80).save(src)
    for name in ("out.jpg", "out.png"):
        out = tmp_path / name
        assert images.run("compress", str(src), str(out), max_kb=1).startswith("HATA")
        assert not out.exists()
    out = tmp_path / "compressed.jpg"
    assert not images.run("compress", str(src), str(out), max_kb=64).startswith("HATA")
    assert out.stat().st_size <= 65536
    with Image.open(out) as im:
        assert im.format == "JPEG"


def test_no_silent_pdf_truncation(tmp_path):
    for n in range(101):
        (tmp_path / f"{n}.png").touch()
    assert "100" in images.run("to_pdf", str(tmp_path))
    assert not list(tmp_path.glob("*.pdf"))


def test_partial_move_is_reversible(tmp_path, monkeypatch):
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text(name)
    original = Path.rename
    def locked(path, dst):
        if path.name == "b.txt":
            raise PermissionError("locked")
        return original(path, dst)
    monkeypatch.setattr(Path, "rename", locked)
    assert folders.run(str(tmp_path)).startswith("HATA")
    assert (tmp_path / "b.txt").exists()
    assert (tmp_path / "Belgeler/a.txt").exists()
    assert "Geri alındı" in folders.run(str(tmp_path), undo=True)
    assert (tmp_path / "a.txt").read_text() == "a.txt"


def test_retry_undo_and_keep_existing_folder(tmp_path):
    (tmp_path / "PDF").mkdir()
    src = tmp_path / "a.pdf"
    src.write_bytes(b"old")
    folders.run(str(tmp_path))
    dst = tmp_path / "PDF/a.pdf"
    folders.run(str(tmp_path), undo=True, dry_run=True)
    assert dst.exists()
    dst.unlink()
    assert folders.run(str(tmp_path), undo=True).startswith("HATA")
    dst.write_bytes(b"old")
    src.write_bytes(b"new")
    assert "Geri alındı" in folders.run(str(tmp_path), undo=True)
    assert (tmp_path / "PDF").is_dir()
    assert src.read_bytes() == b"new"
    assert (tmp_path / "a_1.pdf").read_bytes() == b"old"


@pytest.mark.parametrize("record", ["{", "{}", "[[null]]", "[[{}]]"])
def test_bad_history_blocks_moves(tmp_path, record):
    (tmp_path / folders.LOG_NAME).write_text(record)
    (tmp_path / "a.pdf").touch()
    assert folders.run(str(tmp_path)).startswith("HATA")
    assert (tmp_path / "a.pdf").exists()


def test_external_history_rejected(tmp_path):
    base = tmp_path / "downloads"
    base.mkdir()
    outside = tmp_path / "other.pdf"
    outside.touch()
    (base / folders.LOG_NAME).write_text(json.dumps([{"from": str(base / "a.pdf"), "to": str(outside)}]))
    assert folders.run(str(base), undo=True).startswith("HATA")
    assert outside.exists()


def test_failed_journal_write_blocks_moves(tmp_path, monkeypatch):
    def fail(*args):
        raise PermissionError("locked")
    monkeypatch.setattr(Path, "replace", fail)
    (tmp_path / "a.pdf").touch()
    assert folders.run(str(tmp_path)).startswith("HATA")
    assert [p.name for p in tmp_path.iterdir()] == ["a.pdf"]

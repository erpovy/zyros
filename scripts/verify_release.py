"""Derlenen uygulamanın çalışma ağacıyla, arşivin de derlemeyle eşleştiğini doğrula."""
import hashlib
import marshal
import sys
from pathlib import Path
from zipfile import ZipFile

from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parents[1]


def verify_code(exe: Path) -> None:
    archive = CArchiveReader(str(exe))
    modules = archive.open_embedded_archive("PYZ.pyz")
    checks = [(ROOT / "zyros/__main__.py", marshal.loads(archive.extract("__main__")))]
    for name in modules.toc:
        if name != "zyros" and not name.startswith("zyros."):
            continue
        source = ROOT.joinpath(*name.split("."))
        path = source / "__init__.py" if source.is_dir() else source.with_suffix(".py")
        if path.exists():
            checks.append((path, modules.extract(name)))
    if not {"app.py", "tasks.py", "permissions.py", "updater.py"}.issubset(p.name for p, _ in checks):
        raise ValueError("EXE içindeki temel modüller eksik.")
    changed = [str(p.relative_to(ROOT)) for p, obj in checks
               if compile(p.read_bytes(), obj.co_filename, "exec", dont_inherit=True, optimize=0) != obj]
    if changed:
        raise ValueError("Derlemeden farklı kaynak kodu: " + ", ".join(changed))
    print(f"EXE ve kaynak kodu eşleşti ({len(checks)} modül).")


def digest(stream):
    result = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        result.update(block)
    return result.digest()


def verify_files(dist: Path, package: Path) -> None:
    for name in ("hud", "builtin_skills"):
        for source in (ROOT / "zyros" / name).rglob("*"):
            if not source.is_file() or "__pycache__" in source.parts:
                continue
            bundled = dist / "_internal" / source.relative_to(ROOT)
            if bundled.read_bytes() != source.read_bytes():
                raise ValueError(f"Paket içeriği kaynaktan farklı: {source}")
    files = {p.relative_to(dist).as_posix(): p for p in dist.rglob("*") if p.is_file()}
    with ZipFile(package) as archive:
        items = [i.filename for i in archive.infolist() if not i.is_dir()]
        if sorted(items) != sorted([*files, ".portable"]):
            raise ValueError("Taşınabilir ZIP dosya listesi derlemeyle eşleşmiyor.")
        if archive.read(".portable") != b"":
            raise ValueError("Taşınabilir sürüm işareti geçersiz.")
        for name, path in files.items():
            with archive.open(name) as packed, path.open("rb") as built:
                if digest(packed) != digest(built):
                    raise ValueError(f"ZIP içeriği derlemeden farklı: {name}")
    print(f"Taşınabilir ZIP içeriği doğrulandı ({len(files)} dosya).")


if __name__ == "__main__":
    app_dir, zip_path = map(Path, sys.argv[1:])
    verify_code(app_dir / "Zyros.exe")
    verify_files(app_dir, zip_path)

"""Klasör anlık görüntüleri. Aynı içerik için ikinci ZIP oluşturmaz."""
from datetime import datetime
import hashlib
import os
from pathlib import Path, PureWindowsPath
import shutil
import stat
import tempfile
import zlib
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

MAX_BYTES = 8 * 1024**3
MAX_FILES = 50000


def _files(root):
    def fail(error):
        raise error

    size = 0
    paths = []
    for current, dirs, files in os.walk(root, onerror=fail):
        folder = Path(current)
        for name in dirs + files:
            entry = folder / name
            info = entry.lstat()
            if entry.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"Bağlantı içeren klasör desteklenmiyor ({entry}).")
            size += info.st_size
            paths.append(entry)
            if size > MAX_BYTES or len(paths) > MAX_FILES:
                raise ValueError("Yedekleme sınırı 8 GiB veya 50.000 öğe.")
    return sorted(paths), size


def _verify(archive):
    members = archive.infolist()
    if len(members) > MAX_FILES or sum(m.file_size for m in members) > MAX_BYTES:
        raise ValueError("Arşiv boyutu veya öğe sayısı sınırı aşıldı.")
    digest = hashlib.sha256()
    seen = set()
    for entry in members:
        name = entry.filename
        key = name.rstrip("/").casefold()
        if key in seen:
            raise ValueError(f"Yinelenen yedek öğesi: {name}")
        seen.add(key)
        digest.update((name + "\0").encode())
        if not entry.is_dir():
            content = hashlib.sha256()
            with archive.open(entry) as source:
                while chunk := source.read(1024 * 1024):
                    content.update(chunk)
            digest.update(content.digest())
    signature = b"zyros-v1:" + digest.hexdigest().encode()
    if archive.comment.startswith(b"zyros-v1:") and signature != archive.comment:
        raise ValueError("Yedek SHA-256 içerik özeti eşleşmedi.")
    return signature


def _restore(source, out):
    if source.suffix.lower() != ".zip" or not source.is_file() or out.exists():
        return "HATA: ZIP dosyası ve henüz bulunmayan bir hedef klasör gerekli."
    with ZipFile(source) as archive:
        members = archive.infolist()
        if len(members) > MAX_FILES or sum(m.file_size for m in members) > MAX_BYTES:
            return "HATA: Arşiv boyutu veya öğe sayısı sınırı aşıldı."
        for entry in members:
            parts = entry.filename.rstrip("/").split("/")
            if any(p in ("", ".", "..") or ":" in p or "\\" in p or p.endswith((" ", "."))
                   or PureWindowsPath(p).is_reserved() for p in parts):
                return "HATA: Arşivde güvenli olmayan yol."
        _verify(archive)
        out.parent.mkdir(parents=True, exist_ok=True)
        if sum(m.file_size for m in members) > shutil.disk_usage(out.parent).free:
            return "HATA: Geri yükleme için yeterli disk alanı yok."
        with tempfile.TemporaryDirectory(dir=out.parent) as temp:
            staging = Path(temp) / "files"
            staging.mkdir()
            for entry in members:
                target = staging / entry.filename
                if entry.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(entry) as src, target.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
            staging.rename(out)
    return f"Geri yüklendi • {out} • {len(members)} öğe."


def _backup(root, out, paths):
    out.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(str(root).encode()).hexdigest()[:12]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = out / f"zyros-{key}-{stamp}.zip"
    previous = max(out.glob(f"zyros-{key}-*.zip"), default=None)
    digest = hashlib.sha256()
    with tempfile.TemporaryDirectory(dir=out) as temp:
        partial = Path(temp) / "backup.zip"
        with ZipFile(partial, "x", compression=ZIP_DEFLATED, compresslevel=3) as archive:
            for file in paths:
                name = file.relative_to(root).as_posix()
                if file.is_dir():
                    archive.writestr(name + "/", b"")
                    digest.update((name + "/\0").encode())
                    continue
                digest.update((name + "\0").encode())
                content = hashlib.sha256()
                before = file.stat()
                with file.open("rb") as src, archive.open(name, "w", force_zip64=True) as dst:
                    while chunk := src.read(1024 * 1024):
                        dst.write(chunk)
                        content.update(chunk)
                after = file.stat()
                if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
                    raise ValueError(f"Yedekleme sırasında dosya değişti: {name}")
                digest.update(content.digest())
            signature = b"zyros-v1:" + digest.hexdigest().encode()
            archive.comment = signature
        with ZipFile(partial) as written:
            if _verify(written) != signature:
                raise ValueError("Yeni yedek doğrulanamadı.")
        if previous and previous.is_file() and not previous.is_symlink():
            try:
                with ZipFile(previous) as old:
                    if (old.comment == signature and len(old.infolist()) == len(paths)
                            and sum(item.file_size for item in old.infolist()) <= MAX_BYTES
                            and _verify(old) == signature):
                        return f"İçerik değişmedi • {previous}"
            except (BadZipFile, ValueError, OSError, RuntimeError, EOFError, zlib.error):
                pass  # Bozuk sürümü koru, yenisini oluştur.
        # Keep same-tick versions ordered after the original .zip.
        sequence = 0
        while True:
            if not os.path.lexists(target):
                try:
                    partial.rename(target)
                    break
                except FileExistsError:
                    pass
            sequence += 1
            target = out / f"zyros-{key}-{stamp}_{sequence:08d}.zip"
    return f"Yeni yedek • {target} • {len(paths)} öğe."


def run(action: str = "", path: str = "", destination: str = "") -> str:
    try:
        if action == "verify":
            source = Path(path).expanduser()
            if not source.is_file() or source.suffix.lower() != ".zip":
                return "HATA: Doğrulanacak ZIP dosyasını belirtin."
            with ZipFile(source) as archive:
                _verify(archive)
                if not archive.comment.startswith(b"zyros-v1:"):
                    return "HATA: ZIP okundu. Zyros içerik özeti bulunmadığı için SHA-256 doğrulanamadı."
                return f"Yedek doğrulandı • SHA-256 • {len(archive.infolist())} öğe."
        if not destination.strip():
            return "HATA: Hedef klasör gerekli."
        target = Path(destination).expanduser()
        if target.is_symlink():
            return "HATA: Hedef klasör bağlantı olamaz."
        out = target.resolve()
        if action == "list":
            return "\n".join(str(p) for p in sorted(out.glob("zyros-*.zip"), reverse=True)[:50]) or "Yedek yok."
        if not path.strip():
            return "HATA: Kaynak gerekli."
        root = Path(path).expanduser().resolve()
        if action == "restore":
            return _restore(root, out)
        if not root.is_dir() or out.is_relative_to(root):
            return "HATA: Kaynak klasör ve dışındaki bir hedef klasörü seçin."
        if action not in ("preview", "backup"):
            return "HATA: Geçersiz işlem."
        paths, size = _files(root)
        if action == "preview":
            return f"Önizleme • {len(paths)} öğe • {size} bayt • {root} → {out}"
        return _backup(root, out, paths)
    except Exception as exc:
        return f"HATA: Yedekleme işlemi tamamlanamadı ({exc})."

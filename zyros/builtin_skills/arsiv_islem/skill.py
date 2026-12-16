"""ZIP ve TAR (tar.gz/tgz/tar.bz2/tar.xz) arşivi oluşturma, doğrulama, ekleme, okuma ve Zip-Slip/Tar-Slip korumalı çıkartma."""
from __future__ import annotations

import fnmatch
from functools import wraps
import tempfile
import os
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
import tarfile
import zipfile
import zlib
import lzma

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TAR_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")


def _resolve_path(raw: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser((raw or "").strip())))


def _is_tar_path(path: Path) -> bool:
    low = path.name.lower()
    return any(low.endswith(s) for s in TAR_SUFFIXES)


def _tar_mode_for(path: Path, write: bool = False) -> str:
    low = path.name.lower()
    if low.endswith((".tar.gz", ".tgz")):
        return "w:gz" if write else "r:gz"
    if low.endswith((".tar.bz2", ".tbz2")):
        return "w:bz2" if write else "r:bz2"
    if low.endswith((".tar.xz", ".txz")):
        return "w:xz" if write else "r:xz"
    return "w" if write else "r:*"


def _is_excluded(rel: str, name: str, patterns: list[str]) -> bool:
    for pat in patterns:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel, pat) or any(fnmatch.fnmatch(part, pat) for part in Path(rel).parts):
            return True
    return False


def _safe_target(dest_resolved: Path, member_name: str) -> Path | None:
    win = PureWindowsPath(member_name)
    if win.anchor or ".." in win.parts or any(
        ":" in part or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
        for part in win.parts
    ):
        return None
    target = dest_resolved.joinpath(*win.parts)
    if target.resolve() != target or not target.is_relative_to(dest_resolved):
        return None
    return target


def _list_zip(src: Path) -> str:
    with zipfile.ZipFile(src, "r") as zf:
        infos = zf.infolist()
    if not infos:
        return f"{src.name} arşivi boş."
    total_raw = sum(i.file_size for i in infos)
    total_cmp = sum(i.compress_size for i in infos)
    ratio = f", sıkıştırma %{100 - int(round(total_cmp * 100 / total_raw))}" if total_raw > 0 else ""
    lines = [f"{src.name} içeriği ({len(infos)} öğe{ratio}):"]
    for info in infos[:50]:
        kb = max(1, info.file_size // 1024) if not info.is_dir() else 0
        tag = " [klasör]" if info.is_dir() else f" ({kb} KB)"
        lines.append(f"- {info.filename}{tag}")
    if len(infos) > 50:
        lines.append(f"... ve {len(infos) - 50} öğe daha")
    return "\n".join(lines)


def _list_tar(src: Path) -> str:
    with tarfile.open(src, _tar_mode_for(src, write=False)) as tf:
        members = tf.getmembers()
    if not members:
        return f"{src.name} arşivi boş."
    lines = [f"{src.name} içeriği ({len(members)} öğe):"]
    for m in members[:50]:
        kb = max(1, m.size // 1024) if not m.isdir() else 0
        tag = " [klasör]" if m.isdir() else f" ({kb} KB)"
        lines.append(f"- {m.name}{tag}")
    if len(members) > 50:
        lines.append(f"... ve {len(members) - 50} öğe daha")
    return "\n".join(lines)


def _ext_tool_list(src: Path) -> str | None:
    tool = shutil.which("7z") or shutil.which("tar")
    if not tool:
        return None
    args = [tool, "l", str(src)] if Path(tool).stem.lower() == "7z" else [tool, "-tf", str(src)]
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=NO_WINDOW)
    return proc.stdout.strip()[:3000] if proc.returncode == 0 and proc.stdout.strip() else None


def _archive_errors(fn):
    @wraps(fn)
    def checked(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (OSError, EOFError, ValueError, RuntimeError, tarfile.TarError,
                zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, lzma.LZMAError, subprocess.TimeoutExpired) as exc:
            return f"HATA: Arşiv işlemi tamamlanamadı ({exc})."
    return checked


def _extract(archive, dest, pattern, is_zip):
    root = dest.resolve()
    plan = {}
    total = 0
    members = archive.infolist() if is_zip else archive.getmembers()
    for item in members:
        name = item.filename if is_zip else item.name
        if pattern and not (fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(Path(name).name, pattern)):
            continue
        directory = item.is_dir() if is_zip else item.isdir()
        if not is_zip and not (directory or item.isfile()):
            return f"HATA: Güvensiz bağlantı veya özel dosya (Tar-Slip): {name}"
        target = _safe_target(root, name)
        if target is None or (target == root and not directory):
            kind = "Zip-Slip" if is_zip else "Tar-Slip"
            return f"HATA: Güvensiz arşiv yolu ({kind}): {name}"
        if target == root:
            continue
        if target in plan or (os.path.lexists(target) and not (directory and target.is_dir())):
            return f"HATA: Çakışan hedef, dosyalar değiştirilmedi: {name}"
        plan[target] = None if directory else item
        total += item.file_size if is_zip else item.size
    if not plan:
        return "HATA: Çıkartılacak eşleşen öğe yok."
    parents = {parent for path in plan for parent in path.parents}
    if any(plan.get(parent) is not None or parent.is_file() for parent in parents):
        return "HATA: Dosya ve klasör yolları çakışıyor."
    created, folders = [], []
    try:
        for target, item in plan.items():
            parent = target if item is None else target.parent
            missing = []
            while not parent.exists():
                missing.append(parent)
                parent = parent.parent
            if not folders and not created and total > shutil.disk_usage(parent).free:
                raise OSError("Yetersiz disk alanı")
            for folder in reversed(missing):
                folder.mkdir()
                folders.append(folder)
            if item is not None:
                with (archive.open(item) if is_zip else archive.extractfile(item)) as source:
                    with target.open("xb") as output:
                        created.append(target)
                        shutil.copyfileobj(source, output, 1024 * 1024)
                        if output.tell() != (item.file_size if is_zip else item.size):
                            raise OSError("Eksik arşiv öğesi")
    except BaseException:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        for folder in reversed(folders):
            try:
                folder.rmdir()
            except OSError:
                pass
        raise
    return f"Arşiv çıkartıldı ({len(created)} dosya): {dest}"


def _raise_walk_error(exc):
    raise exc


def _inputs(src, dest, exclude):
    if src.is_file():
        if src.resolve() == dest.resolve() or (dest.exists() and src.samefile(dest)):
            raise ValueError("Arşiv kendi içine eklenemez.")
        yield src, src.name
        return
    for root, dirs, files in os.walk(src, onerror=_raise_walk_error):
        folder = Path(root)
        dirs[:] = [d for d in dirs if not _is_excluded((folder / d).relative_to(src.parent).as_posix(), d, exclude)]
        for name in files:
            path = folder / name
            rel = path.relative_to(src.parent).as_posix()
            if path.resolve() == dest.resolve() or _is_excluded(rel, name, exclude):
                continue
            if path.is_symlink():
                raise ValueError(f"Bağlantı arşivlenemedi: {rel}")
            yield path, rel


def _pack(src, dest, exclude, level, append):
    tar = _is_tar_path(dest) and not append
    if not append and os.path.lexists(dest):
        return f"HATA: Hedef zaten var: {dest}"
    files = list(_inputs(src, dest, exclude))
    if not files:
        return "HATA: Arşivlenecek dosya bulunamadı."
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".zyros-") as staging:
        tmp = Path(staging) / dest.name
        if tar:
            with tarfile.open(tmp, _tar_mode_for(dest, write=True)) as archive:
                for path, name in files:
                    archive.add(path, arcname=name, recursive=False)
        else:
            if append:
                before = dest.stat()
                shutil.copyfile(dest, tmp)
            with zipfile.ZipFile(tmp, "a" if append else "w", compression=zipfile.ZIP_DEFLATED,
                                 compresslevel=max(0, min(int(level), 9))) as archive:
                names = {name.casefold() for name in archive.namelist()}
                for path, name in files:
                    if name.casefold() in names:
                        raise ValueError(f"Arşivde aynı isim var: {name}")
                    archive.write(path, arcname=name)
                    names.add(name.casefold())
            with zipfile.ZipFile(tmp) as archive:
                if archive.testzip() is not None:
                    raise ValueError("ZIP doğrulaması başarısız.")
        if append:
            current = dest.stat()
            if (before.st_mtime_ns, before.st_size, before.st_ino) != (current.st_mtime_ns, current.st_size, current.st_ino):
                raise ValueError("Hedef işlem sırasında değişti.")
            tmp.replace(dest)
            return f"{dest.name} arşivine {len(files)} dosya eklendi."
        if os.name == "nt":
            tmp.rename(dest)
        else:
            os.link(tmp, dest)
    label = "TAR arşivi" if tar else "ZIP"
    return f"{label} oluşturuldu: {dest} ({len(files)} dosya, {max(1, dest.stat().st_size // 1024)} KB)"


@_archive_errors
def run(
    action: str,
    source: str,
    destination: str = "",
    exclude: str = "",
    member: str = "",
    level: int = 6,
) -> str:
    act = (action or "").strip().lower()
    if not (source or "").strip():
        return "HATA: Kaynak yolu gerekli."
    src = _resolve_path(source)
    if not src.exists():
        return f"HATA: Kaynak bulunamadı: {src}"
    excl = [p.strip() for p in (exclude or "").split(",") if p.strip()]
    mem_pat = (member or "").strip()

    if act == "list":
        if src.is_file() and zipfile.is_zipfile(src):
            return _list_zip(src)
        if src.is_file() and _is_tar_path(src):
            return _list_tar(src)
        if src.is_file() and src.suffix.lower() in (".7z", ".rar"):
            ext = _ext_tool_list(src)
            if ext:
                return ext
        return f"HATA: Geçerli bir arşiv değil: {src}"

    if act == "verify":
        if not src.is_file():
            return f"HATA: Arşiv dosyası bulunamadı: {src}"
        if zipfile.is_zipfile(src):
            with zipfile.ZipFile(src, "r") as zf:
                bad = zf.testzip()
                count = len(zf.infolist())
            return f"HATA: Bozuk arşiv öğesi: {bad}" if bad else f"{src.name} doğrulandı ({count} öğe sağlam)."
        if _is_tar_path(src):
            with tarfile.open(src, _tar_mode_for(src, write=False)) as tf:
                members = tf.getmembers()
                for m in members:
                    if m.isfile():
                        f = tf.extractfile(m)
                        if f:
                            with f:
                                while f.read(1024 * 1024):
                                    pass
            return f"{src.name} TAR arşivi doğrulandı ({len(members)} öğe sağlam)."
        return f"HATA: Doğrulanamayan arşiv biçimi: {src}"

    if act == "read":
        if not mem_pat:
            return "HATA: Okunacak dosya adı (member) belirtilmelidir."
        if zipfile.is_zipfile(src):
            with zipfile.ZipFile(src, "r") as zf:
                hit = next((i for i in zf.infolist() if not i.is_dir() and (i.filename == mem_pat or fnmatch.fnmatch(i.filename, mem_pat) or fnmatch.fnmatch(Path(i.filename).name, mem_pat))), None)
                if not hit:
                    return f"HATA: Arşiv içinde '{mem_pat}' bulunamadı."
                with zf.open(hit) as stream:
                    raw = stream.read(32000)
                return f"[{hit.filename}]\n" + raw.decode("utf-8", errors="replace")
        if _is_tar_path(src):
            with tarfile.open(src, _tar_mode_for(src, write=False)) as tf:
                hit = next((m for m in tf.getmembers() if m.isfile() and (m.name == mem_pat or fnmatch.fnmatch(m.name, mem_pat) or fnmatch.fnmatch(Path(m.name).name, mem_pat))), None)
                if not hit:
                    return f"HATA: Arşiv içinde '{mem_pat}' bulunamadı."
                f = tf.extractfile(hit)
                raw = f.read(32000) if f else b""
                return f"[{hit.name}]\n" + raw.decode("utf-8", errors="replace")
        return f"HATA: Geçerli ZIP/TAR arşivi değil: {src}"

    if act == "add":
        if not destination or not destination.strip():
            return "HATA: Eklenecek hedef .zip dosyası (destination) belirtilmelidir."
        dest = _resolve_path(destination)
        if not dest.is_file() or not zipfile.is_zipfile(dest):
            return f"HATA: Hedef geçerli bir ZIP dosyası değil: {dest}"
        return _pack(src, dest, excl, level, True)

    if act == "zip":
        dest = _resolve_path(destination) if destination.strip() else src.with_suffix(".zip")
        if dest.is_dir():
            dest = dest / f"{src.name}.zip"
        return _pack(src, dest, excl, level, False)

    if act == "unzip":
        if not src.is_file():
            return f"HATA: Arşiv dosyası bulunamadı: {src}"
        dest = _resolve_path(destination) if destination.strip() else src.with_suffix("")
        if zipfile.is_zipfile(src):
            with zipfile.ZipFile(src) as archive:
                return _extract(archive, dest, mem_pat, True)
        if _is_tar_path(src):
            with tarfile.open(src, _tar_mode_for(src)) as archive:
                return _extract(archive, dest, mem_pat, False)
        return f"HATA: Geçerli bir ZIP/TAR arşivi değil: {src}"

    return "HATA: Geçersiz action. Kullanılabilir değerler: zip, unzip, list, verify, add, read."

"""ZIP ve TAR (tar.gz/tgz/tar.bz2/tar.xz) arşivi oluşturma, doğrulama, ekleme, okuma ve Zip-Slip/Tar-Slip korumalı çıkartma."""
from __future__ import annotations

import fnmatch
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import zipfile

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
    target = (dest_resolved / member_name).resolve()
    if target != dest_resolved and not target.is_relative_to(dest_resolved):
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


def run(
    action: str,
    source: str,
    destination: str = "",
    exclude: str = "",
    member: str = "",
    level: int = 6,
) -> str:
    act = (action or "").strip().lower()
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
                            f.read(4096)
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
                raw = zf.read(hit)[:32000]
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
        added = 0
        comp_level = max(0, min(int(level or 6), 9))
        with zipfile.ZipFile(dest, "a", compression=zipfile.ZIP_DEFLATED, compresslevel=comp_level) as zf:
            if src.is_file():
                zf.write(src, arcname=src.name)
                added = 1
            else:
                for root, _, files in os.walk(src):
                    rp = Path(root)
                    for fname in files:
                        fpath = rp / fname
                        rel = str(fpath.relative_to(src.parent)).replace("\\", "/")
                        if excl and _is_excluded(rel, fname, excl):
                            continue
                        zf.write(fpath, arcname=rel)
                        added += 1
        return f"{dest.name} arşivine {added} dosya eklendi."

    if act == "zip":
        dest = _resolve_path(destination) if destination and destination.strip() else src.with_suffix(".zip")
        if dest.is_dir():
            dest = dest / f"{src.name}.zip"
        dest.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        raw_bytes = 0
        if _is_tar_path(dest):
            with tarfile.open(dest, _tar_mode_for(dest, write=True)) as tf:
                if src.is_file():
                    tf.add(src, arcname=src.name)
                    count = 1
                    raw_bytes = src.stat().st_size
                else:
                    for root, dirs, files in os.walk(src):
                        rp = Path(root)
                        if excl:
                            dirs[:] = [d for d in dirs if not _is_excluded(str((rp / d).relative_to(src.parent)), d, excl)]
                        for fname in files:
                            fpath = rp / fname
                            if fpath.resolve() == dest.resolve():
                                continue
                            rel = str(fpath.relative_to(src.parent)).replace("\\", "/")
                            if excl and _is_excluded(rel, fname, excl):
                                continue
                            tf.add(fpath, arcname=rel)
                            count += 1
                            raw_bytes += fpath.stat().st_size
            kb = max(1, dest.stat().st_size // 1024)
            return f"TAR arşivi oluşturuldu: {dest} ({count} dosya, {kb} KB)"

        comp_level = max(0, min(int(level or 6), 9))
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=comp_level) as zf:
            if src.is_file():
                zf.write(src, arcname=src.name)
                count = 1
                raw_bytes = src.stat().st_size
            else:
                for root, dirs, files in os.walk(src):
                    root_p = Path(root)
                    if excl:
                        dirs[:] = [d for d in dirs if not _is_excluded(str((root_p / d).relative_to(src.parent)), d, excl)]
                    for fname in files:
                        fpath = root_p / fname
                        if fpath.resolve() == dest.resolve():
                            continue
                        rel = str(fpath.relative_to(src.parent)).replace("\\", "/")
                        if excl and _is_excluded(rel, fname, excl):
                            continue
                        zf.write(fpath, arcname=rel)
                        count += 1
                        raw_bytes += fpath.stat().st_size
        out_bytes = dest.stat().st_size
        kb = max(1, out_bytes // 1024)
        ratio = f", %{max(0, 100 - int(round(out_bytes * 100 / raw_bytes)))} küçültme" if raw_bytes > 0 else ""
        return f"ZIP oluşturuldu: {dest} ({count} dosya, {kb} KB{ratio})"

    if act == "unzip":
        if not src.is_file():
            return f"HATA: Arşiv dosyası bulunamadı: {src}"
        dest = _resolve_path(destination) if destination and destination.strip() else src.with_suffix("")
        if zipfile.is_zipfile(src):
            dest.mkdir(parents=True, exist_ok=True)
            dest_resolved = dest.resolve()
            extracted = 0
            with zipfile.ZipFile(src, "r") as zf:
                members = zf.infolist()
                selected = [
                    i for i in members
                    if not mem_pat or fnmatch.fnmatch(i.filename, mem_pat) or fnmatch.fnmatch(Path(i.filename).name, mem_pat)
                ]
                for info in selected:
                    if _safe_target(dest_resolved, info.filename) is None:
                        return f"HATA: Güvensiz arşiv yolu engellendi (Zip-Slip): {info.filename}"
                for info in selected:
                    target = _safe_target(dest_resolved, info.filename)
                    assert target is not None
                    if info.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(info, "r") as in_f, target.open("wb") as out_f:
                            shutil.copyfileobj(in_f, out_f)
                        extracted += 1
            return f"Arşiv çıkartıldı ({extracted} dosya): {dest}"

        if _is_tar_path(src):
            dest.mkdir(parents=True, exist_ok=True)
            dest_resolved = dest.resolve()
            extracted = 0
            with tarfile.open(src, _tar_mode_for(src, write=False)) as tf:
                members = tf.getmembers()
                selected = [
                    m for m in members
                    if not mem_pat or fnmatch.fnmatch(m.name, mem_pat) or fnmatch.fnmatch(Path(m.name).name, mem_pat)
                ]
                for m in selected:
                    if m.issym() or m.islnk():
                        return f"HATA: Güvensiz bağlantı engellendi (Tar-Slip): {m.name}"
                    if _safe_target(dest_resolved, m.name) is None:
                        return f"HATA: Güvensiz arşiv yolu engellendi (Tar-Slip): {m.name}"
                for m in selected:
                    target = _safe_target(dest_resolved, m.name)
                    assert target is not None
                    if m.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                    elif m.isfile():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        in_f = tf.extractfile(m)
                        if in_f:
                            with in_f, target.open("wb") as out_f:
                                shutil.copyfileobj(in_f, out_f)
                            extracted += 1
            return f"TAR arşivi çıkartıldı ({extracted} dosya): {dest}"

        return f"HATA: Geçerli bir ZIP/TAR arşivi değil: {src}"

    return "HATA: Geçersiz action. Kullanılabilir değerler: zip, unzip, list, verify, add, read."

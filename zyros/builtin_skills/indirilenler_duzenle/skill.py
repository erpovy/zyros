"""Klasörleri türe/tarihe göre düzenler, klasör analizi raporu çıkarır ve son düzenlemeleri geri alır."""
from __future__ import annotations

from collections import Counter, defaultdict
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

CATEGORIES: dict[str, set[str]] = {
    "PDF": {".pdf"},
    "Belgeler": {".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".xls", ".xlsx", ".csv", ".ppt", ".pptx", ".ods", ".odp"},
    "Gorseller": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".ico", ".heic", ".tiff"},
    "Videolar": {".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv", ".flv"},
    "Sesler": {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus"},
    "Arsivler": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".tgz"},
    "Kurulumlar": {".exe", ".msi", ".msix", ".bat", ".ps1"},
    "Kod": {".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".json", ".sql", ".yaml", ".yml", ".ipynb", ".rs", ".go", ".cpp", ".c", ".h", ".java"},
    "EKitap": {".epub", ".mobi", ".azw3"},
    "Fontlar": {".ttf", ".otf", ".woff", ".woff2"},
    "DiskImaj": {".iso", ".img", ".vhd", ".vhdx"},
    "Model3D": {".stl", ".obj", ".fbx", ".glb", ".gltf", ".blend"},
}
SKIP_SUFFIXES = {".crdownload", ".part", ".tmp"}
LOG_NAME = ".zyros_last_sort.json"


def _category_for(path: Path) -> str:
    ext = path.suffix.lower()
    for cat, exts in CATEGORIES.items():
        if ext in exts:
            return cat
    return "Diger"


def _unique_dest(target_dir: Path, filename: str) -> Path:
    dest = target_dir / filename
    if not os.path.lexists(dest):
        return dest
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    i = 1
    while True:
        candidate = target_dir / f"{stem}_{i}{suffix}"
        if not os.path.lexists(candidate):
            return candidate
        i += 1


def _load_history(log_path: Path) -> list[list[dict[str, str]]]:
    data = json.loads(log_path.read_text(encoding="utf-8"))
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return [data]  # eski tek-katmanlı liste biçimiyle uyumluluk
    if not isinstance(data, list) or any(not isinstance(batch, list) for batch in data):
        raise ValueError("Geçersiz kayıt")
    return data


def _save_history(path, batches):
    if not batches:
        path.unlink(missing_ok=True)
        return
    stream = tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".zyros-",
                                         encoding="utf-8", delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            json.dump(batches, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _validate(base, batches):
    for batch in batches:
        for entry in batch:
            if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) for k in ("from", "to")):
                raise ValueError("Geçersiz kayıt")
            src, dst = Path(entry["from"]), Path(entry["to"])
            if not isinstance(entry.get("created", []), list):
                raise ValueError("Geçersiz klasör kaydı")
            if (src.parent.resolve() != base or src.name.startswith(".") or dst.is_symlink()
                    or dst.parent.resolve() == base or not dst.parent.resolve().is_relative_to(base)
                    or dst.parent.resolve() != dst.parent.absolute() or dst.name.startswith(".")):
                raise ValueError("Geçersiz geri alma yolu")


def _undo_sort(base: Path, dry_run: bool) -> str:
    log_path = base / LOG_NAME
    if not log_path.is_file():
        return f"{base} içinde geri alınacak bir düzenleme kaydı yok."
    try:
        batches = _load_history(log_path)
        _validate(base, batches)
    except (OSError, ValueError, RuntimeError):
        return "HATA: Son düzenleme kaydı okunamadı veya geçersiz."
    if not batches:
        return "Geri alınacak taşınmış dosya kaydı bulunamadı."
    moves = batches.pop()
    if dry_run:
        return f"[Önizleme] Geri alınacak kayıt: {len(moves)}"
    pending = []
    for entry in reversed(moves):
        src, dst = Path(entry["from"]), Path(entry["to"])
        try:
            if not dst.is_file():
                pending.append(entry)
                continue
            dst.rename(_unique_dest(src.parent, src.name))
        except OSError:
            pending.append(entry)
            continue
        cur = dst.parent
        for _ in range(2):
            if cur == base or cur.name not in entry.get("created", []):
                break
            try:
                cur.rmdir()
            except OSError:
                break
            cur = cur.parent
    restored = len(moves) - len(pending)
    if pending:
        batches.append(pending[::-1])
    try:
        _save_history(log_path, batches)
    except OSError:
        return f"HATA: {restored} dosya geri alındı ancak kayıt güncellenemedi."
    if pending:
        return f"HATA: {restored} dosya geri alındı. {len(pending)} kayıt tekrar denemek için saklandı."
    return f"Geri alındı ({base}): {restored} dosya eski yerine taşındı."


def _folder_report(base: Path) -> str:
    cat_counts: Counter[str] = Counter()
    cat_bytes: Counter[str] = Counter()
    files_info: list[tuple[int, str]] = []
    by_size: dict[int, list[Path]] = defaultdict(list)
    for item in base.iterdir():
        if item.is_symlink() or not item.is_file() or item.name.startswith("."):
            continue
        try:
            sz = item.stat().st_size
        except OSError:
            continue
        cat = _category_for(item)
        cat_counts[cat] += 1
        cat_bytes[cat] += sz
        files_info.append((sz, item.name))
        if sz > 0:
            by_size[sz].append(item)
    if not files_info:
        return f"{base} içinde analiz edilecek dosya yok."
    dup_count = 0
    for plist in by_size.values():
        if len(plist) < 2:
            continue
        seen_h: set[str] = set()
        for p in plist:
            try:
                digest = hashlib.sha256()
                with p.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
                h = digest.hexdigest()
                if h in seen_h:
                    dup_count += 1
                else:
                    seen_h.add(h)
            except OSError:
                continue
    total_mb = sum(cat_bytes.values()) / (1024 ** 2)
    lines = [f"Klasör Analizi ({base}): {len(files_info)} dosya, {total_mb:.1f} MB"]
    lines.append("Kategoriler: " + ", ".join(f"{c}: {n} ({cat_bytes[c] / (1024**2):.1f} MB)" for c, n in cat_counts.most_common()))
    files_info.sort(reverse=True)
    lines.append("En büyük dosyalar: " + ", ".join(f"{name} ({sz / (1024**2):.1f} MB)" for sz, name in files_info[:5]))
    if dup_count:
        lines.append(f"Olası yinelenen dosya: {dup_count} adet")
    return "\n".join(lines)


def run(
    folder: str = "",
    dry_run: bool = False,
    undo: bool = False,
    action: str = "organize",
    group_by: str = "type",
    min_age_days: float = 0,
) -> str:
    base = Path(os.path.expandvars(os.path.expanduser(folder.strip()))) if folder and folder.strip() else Path.home() / "Downloads"
    if not base.is_dir():
        return f"HATA: Klasör bulunamadı: {base}"

    base = base.resolve()
    act = "undo" if undo else (action or "organize").strip().lower()
    if act == "undo":
        return _undo_sort(base, dry_run)
    if act == "report":
        return _folder_report(base)

    if act != "organize":
        return "HATA: Geçersiz işlem."
    gb = (group_by or "type").strip().lower()
    if gb not in ("type", "date", "type_date"):
        return "HATA: Geçersiz group_by. Değerler: type, date, type_date."
    cutoff_ts = (time.time() - float(min_age_days) * 86400) if min_age_days and min_age_days > 0 else 0.0

    counts: Counter[str] = Counter()
    planned = []
    reserved = set()
    skipped = 0
    skipped_age = 0
    for item in sorted(base.iterdir(), key=lambda p: p.name.lower()):
        if item.is_symlink() or not item.is_file() or item.name.startswith("."):
            continue
        if item.suffix.lower() in SKIP_SUFFIXES:
            skipped += 1
            continue
        try:
            st = item.stat()
        except OSError:
            continue
        if cutoff_ts and st.st_mtime > cutoff_ts:
            skipped_age += 1
            continue

        cat = _category_for(item)
        ym = dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m")
        if gb == "date":
            sub_rel = Path(ym)
            label = ym
        elif gb == "type_date":
            sub_rel = Path(cat) / ym
            label = f"{cat}/{ym}"
        else:
            sub_rel = Path(cat)
            label = cat
        counts[label] += 1
        if not dry_run:
            dest_dir = base / sub_rel
            if dest_dir.resolve() != dest_dir or not dest_dir.is_relative_to(base):
                return "HATA: Bağlantılı hedef klasöre taşıma yapılmadı."
            dest = _unique_dest(dest_dir, item.name)
            n = 1
            while dest in reserved or os.path.lexists(dest):
                dest = dest_dir / f"{item.stem}_{n}{item.suffix}"
                n += 1
            reserved.add(dest)
            created = [d.name for d in (dest_dir, dest_dir.parent) if not d.exists()]
            planned.append({"from": str(item), "to": str(dest), "created": created})

    total = sum(counts.values())
    if total == 0:
        return f"{base} içinde düzenlenecek dosya yok." + (f" ({skipped} yarım indirme atlandı)" if skipped else "")
    if planned:
        log_path = base / LOG_NAME
        try:
            batches = _load_history(log_path) if log_path.is_file() else []
            _validate(base, batches)
            _save_history(log_path, batches[-9:] + [planned])
        except (OSError, ValueError, RuntimeError):
            return "HATA: Geri alma kaydı hazırlanamadı. Dosyalar taşınmadı."
        for index, entry in enumerate(planned):
            dest = Path(entry["to"])
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.parent.resolve() != dest.parent or os.path.lexists(dest):
                    raise FileExistsError(str(dest))
                Path(entry["from"]).rename(dest)
            except OSError as exc:
                try:
                    _save_history(log_path, batches[-9:] + [planned[:index]] if index else batches)
                except OSError:
                    return f"HATA: {index} dosya taşındı. Geri alma kaydı güncellenemedi."
                return f"HATA: {index} dosya taşındı, işlem durdu: {exc}"
    summary = ", ".join(f"{cat}: {n}" for cat, n in sorted(counts.items()))
    prefix = "[Önizleme] Düzenlenecek" if dry_run else "Düzenlendi"
    tails: list[str] = []
    if skipped:
        tails.append(f"{skipped} yarım indirme atlandı")
    if skipped_age:
        tails.append(f"{skipped_age} yeni dosya yaş filtresiyle atlandı")
    tail = f" ({', '.join(tails)})" if tails else ""
    return f"{prefix} ({base}): toplam {total} dosya -> {summary}{tail}."

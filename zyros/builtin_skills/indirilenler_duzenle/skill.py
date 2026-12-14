"""Klasörleri türe/tarihe göre düzenler, klasör analizi raporu çıkarır ve son düzenlemeleri geri alır."""
from __future__ import annotations

from collections import Counter, defaultdict
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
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
    if not dest.exists():
        return dest
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    i = 1
    while True:
        candidate = target_dir / f"{stem}_{i}{suffix}"
        if not candidate.exists():
            return candidate
        i += 1


def _load_history(log_path: Path) -> list[list[dict[str, str]]]:
    data = json.loads(log_path.read_text(encoding="utf-8"))
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return [data]  # eski tek-katmanlı liste biçimiyle uyumluluk
    if isinstance(data, list):
        return [batch for batch in data if isinstance(batch, list)]
    return []


def _undo_sort(base: Path) -> str:
    log_path = base / LOG_NAME
    if not log_path.is_file():
        return f"{base} içinde geri alınacak bir düzenleme kaydı yok."
    try:
        batches = _load_history(log_path)
    except (OSError, ValueError):
        return "HATA: Son düzenleme kaydı okunamadı."
    if not batches:
        return "Geri alınacak taşınmış dosya kaydı bulunamadı."

    moves = batches.pop()
    restored = 0
    touched_dirs: set[Path] = set()
    for entry in reversed(moves):
        src = Path(entry.get("from", ""))
        dst = Path(entry.get("to", ""))
        if dst.is_file():
            target = src if not src.exists() else _unique_dest(src.parent, src.name)
            shutil.move(str(dst), str(target))
            restored += 1
            touched_dirs.add(dst.parent)

    for folder in sorted(touched_dirs, key=lambda p: len(p.parts), reverse=True):
        cur = folder
        while cur != base and cur.is_dir():
            try:
                if not any(cur.iterdir()):
                    cur.rmdir()
                    cur = cur.parent
                else:
                    break
            except OSError:
                break
    try:
        if batches:
            log_path.write_text(json.dumps(batches, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            log_path.unlink(missing_ok=True)
    except OSError:
        pass
    return f"Geri alındı ({base}): {restored} dosya eski yerine taşındı."


def _folder_report(base: Path) -> str:
    cat_counts: Counter[str] = Counter()
    cat_bytes: Counter[str] = Counter()
    files_info: list[tuple[int, str]] = []
    by_size: dict[int, list[Path]] = defaultdict(list)
    for item in base.iterdir():
        if item.is_dir() or item.name.startswith("."):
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
                h = hashlib.sha256(p.read_bytes()).hexdigest()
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

    act = "undo" if undo else (action or "organize").strip().lower()
    if act == "undo":
        return _undo_sort(base)
    if act == "report":
        return _folder_report(base)

    gb = (group_by or "type").strip().lower()
    if gb not in ("type", "date", "type_date"):
        return "HATA: Geçersiz group_by. Değerler: type, date, type_date."
    cutoff_ts = (time.time() - float(min_age_days) * 86400) if min_age_days and min_age_days > 0 else 0.0

    counts: Counter[str] = Counter()
    moved: list[dict[str, str]] = []
    skipped = 0
    skipped_age = 0
    for item in sorted(base.iterdir(), key=lambda p: p.name.lower()):
        if item.is_dir() or item.name.startswith("."):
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
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = _unique_dest(dest_dir, item.name)
            shutil.move(str(item), str(dest))
            moved.append({"from": str(item), "to": str(dest)})

    total = sum(counts.values())
    if total == 0:
        return f"{base} içinde düzenlenecek dosya yok." + (f" ({skipped} yarım indirme atlandı)" if skipped else "")
    if not dry_run and moved:
        try:
            log_path = base / LOG_NAME
            batches = _load_history(log_path) if log_path.is_file() else []
            batches.append(moved)
            log_path.write_text(json.dumps(batches[-10:], ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
    summary = ", ".join(f"{cat}: {n}" for cat, n in sorted(counts.items()))
    prefix = "[Önizleme] Düzenlenecek" if dry_run else "Düzenlendi"
    tails: list[str] = []
    if skipped:
        tails.append(f"{skipped} yarım indirme atlandı")
    if skipped_age:
        tails.append(f"{skipped_age} yeni dosya yaş filtresiyle atlandı")
    tail = f" ({', '.join(tails)})" if tails else ""
    return f"{prefix} ({base}): toplam {total} dosya -> {summary}{tail}."

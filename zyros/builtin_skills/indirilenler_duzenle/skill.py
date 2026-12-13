"""İndirilenler veya belirtilen klasördeki dosyaları türüne göre alt klasörlere düzenler; son işlemi geri alabilir."""
from __future__ import annotations

import json
import os
import shutil
from collections import Counter
from pathlib import Path

CATEGORIES: dict[str, set[str]] = {
    "PDF": {".pdf"},
    "Belgeler": {".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".xls", ".xlsx", ".csv", ".ppt", ".pptx"},
    "Gorseller": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".ico", ".heic"},
    "Videolar": {".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv"},
    "Sesler": {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"},
    "Arsivler": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"},
    "Kurulumlar": {".exe", ".msi", ".msix", ".bat"},
    "Kod": {".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".json", ".sql", ".yaml", ".yml", ".ipynb"},
    "EKitap": {".epub", ".mobi"},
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


def _undo_sort(base: Path) -> str:
    log_path = base / LOG_NAME
    if not log_path.is_file():
        return f"{base} içinde geri alınacak bir düzenleme kaydı yok."
    try:
        moves = json.loads(log_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "HATA: Son düzenleme kaydı okunamadı."
    if not isinstance(moves, list) or not moves:
        return "Geri alınacak taşınmış dosya kaydı bulunamadı."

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

    for folder in touched_dirs:
        try:
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass
    try:
        log_path.unlink(missing_ok=True)
    except OSError:
        pass
    return f"Geri alındı ({base}): {restored} dosya eski yerine taşındı."


def run(folder: str = "", dry_run: bool = False, undo: bool = False) -> str:
    base = Path(os.path.expandvars(os.path.expanduser(folder.strip()))) if folder and folder.strip() else Path.home() / "Downloads"
    if not base.is_dir():
        return f"HATA: Klasör bulunamadı: {base}"

    if undo:
        return _undo_sort(base)

    counts: Counter[str] = Counter()
    moved: list[dict[str, str]] = []
    skipped = 0
    for item in sorted(base.iterdir(), key=lambda p: p.name.lower()):
        if item.is_dir() or item.name.startswith("."):
            continue
        if item.suffix.lower() in SKIP_SUFFIXES:
            skipped += 1
            continue
        cat = _category_for(item)
        counts[cat] += 1
        if not dry_run:
            dest_dir = base / cat
            dest_dir.mkdir(exist_ok=True)
            dest = _unique_dest(dest_dir, item.name)
            shutil.move(str(item), str(dest))
            moved.append({"from": str(item), "to": str(dest)})

    total = sum(counts.values())
    if total == 0:
        return f"{base} içinde düzenlenecek dosya yok." + (f" ({skipped} yarım indirme atlandı)" if skipped else "")
    if not dry_run and moved:
        try:
            (base / LOG_NAME).write_text(json.dumps(moved, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
    summary = ", ".join(f"{cat}: {n}" for cat, n in sorted(counts.items()))
    prefix = "[Önizleme] Düzenlenecek" if dry_run else "Düzenlendi"
    tail = f" ({skipped} yarım indirme atlandı)" if skipped else ""
    return f"{prefix} ({base}): toplam {total} dosya -> {summary}{tail}."

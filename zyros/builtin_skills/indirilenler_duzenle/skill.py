"""İndirilenler veya belirtilen klasördeki dosyaları türüne göre alt klasörlere düzenler."""
from __future__ import annotations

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
}
SKIP_SUFFIXES = {".crdownload", ".part", ".tmp"}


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


def run(folder: str = "", dry_run: bool = False) -> str:
    base = Path(os.path.expandvars(os.path.expanduser(folder.strip()))) if folder and folder.strip() else Path.home() / "Downloads"
    if not base.is_dir():
        return f"HATA: Klasör bulunamadı: {base}"

    counts: Counter[str] = Counter()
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

    total = sum(counts.values())
    if total == 0:
        return f"{base} içinde düzenlenecek dosya yok." + (f" ({skipped} yarım indirme atlandı)" if skipped else "")
    summary = ", ".join(f"{cat}: {n}" for cat, n in sorted(counts.items()))
    prefix = "[Önizleme] Düzenlenecek" if dry_run else "Düzenlendi"
    tail = f" ({skipped} yarım indirme atlandı)" if skipped else ""
    return f"{prefix} ({base}): toplam {total} dosya -> {summary}{tail}."

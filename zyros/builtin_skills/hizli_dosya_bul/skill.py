"""Masaüstü, Belgeler, İndirilenler veya belirtilen klasörde hızlı dosya ve içerik araması yapar."""
from __future__ import annotations

import os
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "AppData", "$Recycle.Bin", "Windows"}
MAX_DEPTH = 5
MAX_SCANNED = 25000
CONTENT_BYTES = 262144


def _roots(folder: str) -> list[Path]:
    if folder and folder.strip():
        p = Path(os.path.expandvars(os.path.expanduser(folder.strip())))
        return [p] if p.exists() else []
    home = Path.home()
    return [p for p in (home / "Desktop", home / "Documents", home / "Downloads") if p.is_dir()]


def run(query: str, folder: str = "", extension: str = "", content: str = "", max_results: int = 20) -> str:
    q = (query or "").strip().lower()
    ext = (extension or "").strip().lower()
    if ext and not ext.startswith("."):
        ext = "." + ext
    content_q = (content or "").strip().lower()
    if not q and not ext and not content_q:
        return "HATA: En azından query, extension veya content parametresi verilmelidir."

    roots = _roots(folder)
    if not roots:
        return f"HATA: Aranacak klasör bulunamadı: {folder}"

    limit = max(1, min(int(max_results or 20), 50))
    matches: list[str] = []
    scanned = 0

    for root in roots:
        root_depth = len(root.parts)
        for cur, dirs, files in os.walk(root):
            cur_path = Path(cur)
            if len(cur_path.parts) - root_depth >= MAX_DEPTH:
                dirs[:] = []
            else:
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]

            for fname in files:
                scanned += 1
                if scanned > MAX_SCANNED:
                    break
                if ext and not fname.lower().endswith(ext):
                    continue
                if q and q not in fname.lower():
                    continue
                fpath = cur_path / fname
                if content_q:
                    try:
                        with fpath.open("rb") as fh:
                            chunk = fh.read(CONTENT_BYTES).decode("utf-8", errors="ignore").lower()
                        if content_q not in chunk:
                            continue
                    except OSError:
                        continue
                try:
                    kb = max(1, fpath.stat().st_size // 1024)
                    matches.append(f"{fpath} ({kb} KB)")
                except OSError:
                    matches.append(str(fpath))
                if len(matches) >= limit:
                    return "\n".join(matches)
            if scanned > MAX_SCANNED:
                break

    if not matches:
        return f"Eşleşen dosya bulunamadı ({scanned} dosya tarandı)."
    return "\n".join(matches)

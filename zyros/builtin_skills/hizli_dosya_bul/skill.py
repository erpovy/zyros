"""Masaüstü, Belgeler, İndirilenler veya verilen klasörde dosya/içerik arama, son/en büyük ve yinelenen dosya analizi."""
from __future__ import annotations

from collections import defaultdict
import datetime as dt
import fnmatch
import hashlib
import os
from pathlib import Path
import re
import time

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "AppData", "$Recycle.Bin", "Windows"}
MAX_DEPTH = 6
MAX_SCANNED = 30000
CONTENT_BYTES = 524288


def _roots(folder: str) -> list[Path]:
    if folder and folder.strip():
        p = Path(os.path.expandvars(os.path.expanduser(folder.strip())))
        return [p] if p.exists() else []
    home = Path.home()
    return [p for p in (home / "Desktop", home / "Documents", home / "Downloads") if p.is_dir()]


def _fmt_size(size_b: int) -> str:
    if size_b >= 1024 ** 3:
        return f"{size_b / (1024 ** 3):.2f} GB"
    if size_b >= 1024 ** 2:
        return f"{size_b / (1024 ** 2):.1f} MB"
    return f"{max(1, size_b // 1024)} KB"


def _sha256_file(path: Path) -> str | None:
    h = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            while True:
                blk = fh.read(65536)
                if not blk:
                    break
                h.update(blk)
        return h.hexdigest()
    except OSError:
        return None


def _find_content_line(path: Path, needle: str, use_regex: bool, rx: re.Pattern[str] | None) -> str | None:
    try:
        with path.open("rb") as fh:
            chunk = fh.read(CONTENT_BYTES).decode("utf-8", errors="ignore")
    except OSError:
        return None
    for idx, line in enumerate(chunk.splitlines(), 1):
        hit = bool(rx.search(line)) if (use_regex and rx) else (needle in line.lower())
        if hit:
            return f"satır {idx}: {line.strip()[:80]}"
    return None


def run(
    query: str = "",
    folder: str = "",
    extension: str = "",
    content: str = "",
    action: str = "search",
    regex: bool = False,
    min_size_kb: float = 0,
    max_size_kb: float = 0,
    modified_days: float = 0,
    sort_by: str = "relevance",
    max_results: int = 20,
) -> str:
    act = (action or "search").strip().lower()
    q_raw = (query or "").strip()
    q = q_raw.lower()
    exts = tuple(
        (e if e.startswith(".") else "." + e)
        for e in (part.strip().lower() for part in (extension or "").split(","))
        if e
    )
    content_q = (content or "").strip()
    content_low = content_q.lower()

    if act == "search" and not q and not exts and not content_q and not modified_days and not min_size_kb:
        return "HATA: En azından query, extension veya content parametresi verilmelidir."

    name_rx = content_rx = None
    if regex:
        try:
            if q_raw:
                name_rx = re.compile(q_raw, re.I)
            if content_q:
                content_rx = re.compile(content_q, re.I)
        except re.error as exc:
            return f"HATA: Geçersiz regex deseni: {exc}"

    roots = _roots(folder)
    if not roots:
        return f"HATA: Aranacak klasör bulunamadı: {folder}"

    limit = max(1, min(int(max_results or 20), 60))
    min_b = int(float(min_size_kb or 0) * 1024)
    max_b = int(float(max_size_kb or 0) * 1024)
    cutoff_ts = (time.time() - float(modified_days) * 86400) if modified_days and modified_days > 0 else 0.0

    rows: list[tuple[float, int, str, str]] = []  # (mtime, size, path_str, snippet)
    by_size: dict[int, list[Path]] = defaultdict(list)
    scanned = 0
    is_glob = any(ch in q for ch in "*?[") and not regex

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
                low_name = fname.lower()
                if exts and not low_name.endswith(exts):
                    continue
                if q:
                    if name_rx:
                        if not name_rx.search(fname):
                            continue
                    elif is_glob:
                        if not fnmatch.fnmatch(low_name, q):
                            continue
                    elif q not in low_name:
                        continue
                fpath = cur_path / fname
                try:
                    st = fpath.stat()
                except OSError:
                    continue
                if min_b and st.st_size < min_b:
                    continue
                if max_b and st.st_size > max_b:
                    continue
                if cutoff_ts and st.st_mtime < cutoff_ts:
                    continue

                if act == "duplicates":
                    if st.st_size > 0:
                        by_size[st.st_size].append(fpath)
                    continue

                snip = ""
                if content_q:
                    hit_line = _find_content_line(fpath, content_low, regex, content_rx)
                    if hit_line is None:
                        continue
                    snip = f" — {hit_line}"
                rows.append((st.st_mtime, st.st_size, str(fpath), snip))
            if scanned > MAX_SCANNED:
                break

    if act == "duplicates":
        dup_groups: list[tuple[int, list[Path]]] = []
        for size_b, plist in by_size.items():
            if len(plist) < 2:
                continue
            hashes: dict[str, list[Path]] = defaultdict(list)
            for p in plist:
                digest = _sha256_file(p)
                if digest:
                    hashes[digest].append(p)
            for group in hashes.values():
                if len(group) >= 2:
                    dup_groups.append((size_b, group))
        if not dup_groups:
            return f"Yinelenen dosya bulunamadı ({scanned} dosya tarandı)."
        dup_groups.sort(key=lambda x: x[0] * (len(x[1]) - 1), reverse=True)
        wasted = sum(sz * (len(g) - 1) for sz, g in dup_groups)
        lines = [f"Yinelenen dosyalar ({len(dup_groups)} grup, kazanılabilir alan ~{_fmt_size(wasted)}):"]
        for sz, group in dup_groups[:limit]:
            lines.append(f"- {_fmt_size(sz)} x{len(group)}: " + " | ".join(str(p) for p in group[:4]))
        return "\n".join(lines)

    if not rows:
        return f"Eşleşen dosya bulunamadı ({scanned} dosya tarandı)."

    mode = (sort_by or "relevance").strip().lower()
    if act == "recent" or mode == "newest":
        rows.sort(key=lambda r: r[0], reverse=True)
    elif act == "largest" or mode == "largest":
        rows.sort(key=lambda r: r[1], reverse=True)
    elif mode == "name":
        rows.sort(key=lambda r: Path(r[2]).name.lower())

    out: list[str] = []
    for mtime, sz, path_str, snip in rows[:limit]:
        date_s = dt.datetime.fromtimestamp(mtime).strftime("%d.%m.%Y") if act == "recent" else ""
        prefix = f"[{date_s}] " if date_s else ""
        out.append(f"{prefix}{path_str} ({_fmt_size(sz)}){snip}")
    return "\n".join(out)

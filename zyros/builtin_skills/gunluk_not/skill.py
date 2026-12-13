"""Tarih damgalı günlük notlar ve yapılacaklar listesi tutar."""
from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path


def _notes_dir() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros") / "notes"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _parse_date(date_str: str) -> str:
    s = (date_str or "").strip()
    if not s:
        return dt.date.today().isoformat()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        raise ValueError("Tarih YYYY-MM-DD biçiminde olmalıdır.")
    return s


def run(action: str, text: str = "", date: str = "") -> str:
    act = (action or "").strip().lower()
    notes_dir = _notes_dir()

    if act == "list_days":
        files = sorted((p.stem for p in notes_dir.glob("*.md")), reverse=True)[:15]
        return "Not tutulan günler:\n" + "\n".join(f"- {d}" for d in files) if files else "Henüz kaydedilmiş günlük not yok."

    if act == "pending":
        pending: list[str] = []
        for p in sorted(notes_dir.glob("*.md"), reverse=True)[:30]:
            for ln in p.read_text(encoding="utf-8").splitlines():
                if ln.startswith("- [ ] "):
                    pending.append(f"[{p.stem}] {ln[6:]}")
        return "Açık yapılacaklar:\n" + "\n".join(f"- {item}" for item in pending) if pending else "Açık yapılacak madde yok."

    if act == "search":
        q = (text or "").strip().lower()
        if not q:
            return "HATA: Aranacak metin boş olamaz."
        hits: list[str] = []
        for p in sorted(notes_dir.glob("*.md"), reverse=True):
            for ln in p.read_text(encoding="utf-8").splitlines():
                if q in ln.lower():
                    hits.append(f"[{p.stem}] {ln}")
                    if len(hits) >= 30:
                        return "\n".join(hits)
        return "\n".join(hits) if hits else f"'{text}' için eşleşen not bulunamadı."

    try:
        day = _parse_date(date)
    except ValueError as exc:
        return f"HATA: {exc}"

    note_file = notes_dir / f"{day}.md"
    now_hm = dt.datetime.now().strftime("%H:%M")

    if act == "read":
        if not note_file.is_file():
            return f"{day} için not bulunmuyor."
        return note_file.read_text(encoding="utf-8").strip() or f"{day} notu boş."

    if act == "add":
        body = (text or "").strip()
        if not body:
            return "HATA: Eklenecek not metni boş olamaz."
        header = "" if note_file.exists() else f"# {day} Notları\n\n"
        with note_file.open("a", encoding="utf-8") as f:
            f.write(f"{header}- [{now_hm}] {body}\n")
        return f"{day} notlarına eklendi: {body}"

    if act == "todo":
        body = (text or "").strip()
        if not body:
            return "HATA: Yapılacak madde metni boş olamaz."
        header = "" if note_file.exists() else f"# {day} Notları\n\n"
        with note_file.open("a", encoding="utf-8") as f:
            f.write(f"{header}- [ ] {body} ({now_hm})\n")
        return f"{day} yapılacaklar listesine eklendi: {body}"

    if act == "done":
        needle = (text or "").strip().lower()
        if not needle or not note_file.is_file():
            return f"{day} için eşleşen açık görev bulunamadı."
        lines = note_file.read_text(encoding="utf-8").splitlines()
        changed = False
        for idx, line in enumerate(lines):
            if line.startswith("- [ ] ") and needle in line.lower():
                lines[idx] = line.replace("- [ ] ", "- [x] ", 1)
                changed = True
                break
        if not changed:
            return f"'{text}' ile eşleşen açık görev bulunamadı."
        note_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return f"Görev tamamlandı olarak işaretlendi: {text}"

    if act == "delete":
        needle = (text or "").strip().lower()
        if not needle or not note_file.is_file():
            return f"{day} için silinecek eşleşen satır bulunamadı."
        lines = note_file.read_text(encoding="utf-8").splitlines()
        removed = ""
        kept: list[str] = []
        for line in lines:
            if not removed and line.startswith("- ") and needle in line.lower():
                removed = line
            else:
                kept.append(line)
        if not removed:
            return f"'{text}' ile eşleşen not satırı bulunamadı."
        note_file.write_text("\n".join(kept) + "\n", encoding="utf-8")
        return f"Not silindi: {removed}"

    return "HATA: Geçersiz action. Kullanılabilir değerler: add, read, todo, done, pending, search, delete, list_days."

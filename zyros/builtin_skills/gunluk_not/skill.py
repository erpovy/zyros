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

    return "HATA: Geçersiz action. Kullanılabilir değerler: add, read, todo, done, list_days."

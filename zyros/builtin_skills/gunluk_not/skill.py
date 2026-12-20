"""Tarih damgalı günlük notlar, öncelikli/etiketli görevler, devir, özet ve dışa aktarım."""
from __future__ import annotations

from collections import Counter
import datetime as dt
import os
from pathlib import Path
import re


def _notes_dir() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros") / "notes"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _parse_date(date_str: str) -> str:
    s = (date_str or "").strip().lower()
    today = dt.date.today()
    if not s or s in ("bugün", "bugun", "today"):
        return today.isoformat()
    if s in ("dün", "dun", "yesterday"):
        return (today - dt.timedelta(days=1)).isoformat()
    if s in ("yarın", "yarin", "tomorrow"):
        return (today + dt.timedelta(days=1)).isoformat()
    if re.match(r"^[+-]\d{1,3}$", s):
        return (today + dt.timedelta(days=int(s))).isoformat()
    try:
        if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", s):
            day, month, year = map(int, s.split("."))
            return dt.date(year, month, day).isoformat()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return dt.date.fromisoformat(s).isoformat()
    except ValueError as exc:
        raise ValueError("Geçersiz takvim tarihi.") from exc
    raise ValueError("Tarih YYYY-MM-DD, GG.AA.YYYY veya 'bugün', 'dün', 'yarın' biçiminde olmalıdır.")


def _day_files(notes_dir: Path) -> list[Path]:
    return sorted((p for p in notes_dir.glob("*.md") if re.match(r"^\d{4}-\d{2}-\d{2}$", p.stem)), reverse=True)


def _format_extras(priority: str, tag: str) -> str:
    parts: list[str] = []
    pr = (priority or "").strip().lower()
    if pr in ("yuksek", "yüksek", "high"):
        parts.append("[!!]")
    elif pr in ("orta", "medium"):
        parts.append("[!]")
    elif pr in ("dusuk", "düşük", "low"):
        parts.append("[.]")
    tg = (tag or "").strip().lstrip("#")
    if tg:
        parts.append(f"#{tg}")
    return (" " + " ".join(parts)) if parts else ""


def run(
    action: str,
    text: str = "",
    date: str = "",
    priority: str = "",
    tag: str = "",
    days: int = 7,
) -> str:
    act = (action or "").strip().lower()
    notes_dir = _notes_dir()
    files = _day_files(notes_dir)

    if act == "list_days":
        stems = [p.stem for p in files[:20]]
        return "Not tutulan günler:\n" + "\n".join(f"- {d}" for d in stems) if stems else "Henüz kaydedilmiş günlük not yok."

    if act == "pending":
        pending: list[str] = []
        for p in files[:45]:
            for ln in p.read_text(encoding="utf-8").splitlines():
                if ln.startswith("- [ ] "):
                    pending.append(f"[{p.stem}] {ln[6:]}")
        return "Açık yapılacaklar:\n" + "\n".join(f"- {item}" for item in pending) if pending else "Açık yapılacak madde yok."

    if act == "search":
        q = (text or tag or "").strip().lower()
        if not q:
            return "HATA: Aranacak metin boş olamaz."
        hits: list[str] = []
        for p in files:
            for ln in p.read_text(encoding="utf-8").splitlines():
                if q in ln.lower():
                    hits.append(f"[{p.stem}] {ln}")
                    if len(hits) >= 35:
                        return "\n".join(hits)
        return "\n".join(hits) if hits else f"'{text}' için eşleşen not bulunamadı."

    if act == "tags":
        target_tag = (tag or text or "").strip().lstrip("#").lower()
        if target_tag:
            needle = f"#{target_tag}"
            hits = []
            for p in files:
                for ln in p.read_text(encoding="utf-8").splitlines():
                    if needle in ln.lower():
                        hits.append(f"[{p.stem}] {ln}")
            return "\n".join(hits[:30]) if hits else f"#{target_tag} etiketiyle not bulunamadı."
        counts: Counter[str] = Counter()
        for p in files[:60]:
            for m in re.finditer(r"(?<!\S)#([A-Za-z0-9_çğıöşüÇĞİÖŞÜ-]+)", p.read_text(encoding="utf-8")):
                counts[m.group(1).lower()] += 1
        if not counts:
            return "Henüz etiket (#etiket) kullanılmamış."
        return "Etiketler:\n" + "\n".join(f"- #{k}: {v}" for k, v in counts.most_common(20))

    if act == "summary":
        lookback = max(1, min(int(days or 7), 90))
        cutoff = (dt.date.today() - dt.timedelta(days=lookback - 1)).isoformat()
        recent = [p for p in files if p.stem >= cutoff]
        if not recent:
            return f"Son {lookback} günde kaydedilmiş not bulunamadı."
        done_cnt = open_cnt = note_cnt = 0
        tag_counts: Counter[str] = Counter()
        for p in recent:
            txt = p.read_text(encoding="utf-8")
            for ln in txt.splitlines():
                if ln.startswith("- [x] "):
                    done_cnt += 1
                elif ln.startswith("- [ ] "):
                    open_cnt += 1
                elif ln.startswith("- "):
                    note_cnt += 1
            for m in re.finditer(r"(?<!\S)#([A-Za-z0-9_çğıöşüÇĞİÖŞÜ-]+)", txt):
                tag_counts[m.group(1).lower()] += 1
        total_tasks = done_cnt + open_cnt
        pct = f" (%{int(round(done_cnt * 100 / total_tasks))})" if total_tasks else ""
        top_tags = ", ".join(f"#{k}({v})" for k, v in tag_counts.most_common(5))
        res = (
            f"Son {lookback} gün özeti ({len(recent)} gün aktif): "
            f"{note_cnt} not | Görevler: {done_cnt} tamamlandı, {open_cnt} açık{pct}"
        )
        if top_tags:
            res += f" | Öne çıkan etiketler: {top_tags}"
        return res

    if act == "export":
        lookback = max(1, min(int(days or 7), 90))
        cutoff = (dt.date.today() - dt.timedelta(days=lookback - 1)).isoformat()
        recent = sorted((p for p in files if p.stem >= cutoff))
        if not recent:
            return f"Son {lookback} günde dışa aktarılacak not yok."
        exp_dir = notes_dir / "exports"
        exp_dir.mkdir(exist_ok=True)
        out_path = exp_dir / f"ozet_{dt.date.today().isoformat()}.md"
        body = "\n\n---\n\n".join(p.read_text(encoding="utf-8").strip() for p in recent)
        out_path.write_text(body + "\n", encoding="utf-8")
        return f"Son {lookback} günün notları derlendi ({len(recent)} gün): {out_path}"

    if act == "carry_over":
        today = dt.date.today().isoformat()
        today_file = notes_dir / f"{today}.md"
        existing = today_file.read_text(encoding="utf-8") if today_file.is_file() else ""
        moved: list[str] = []
        for p in files:
            if p.stem >= today:
                continue
            lines = p.read_text(encoding="utf-8").splitlines()
            kept: list[str] = []
            changed = False
            for ln in lines:
                if ln.startswith("- [ ] "):
                    task_txt = ln[6:].strip()
                    if task_txt and task_txt not in existing:
                        moved.append(ln)
                    kept.append(ln.replace("- [ ] ", "- [>] ", 1))
                    changed = True
                else:
                    kept.append(ln)
            if changed:
                p.write_text("\n".join(kept) + "\n", encoding="utf-8")
        if not moved:
            return "Önceki günlerden devredilecek açık görev yok."
        header = "" if today_file.exists() else f"# {today} Notları\n\n"
        with today_file.open("a", encoding="utf-8") as fh:
            fh.write(header + "\n".join(moved) + "\n")
        return f"{len(moved)} açık görev bugüne ({today}) devredildi."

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
        extra = _format_extras("", tag)
        with note_file.open("a", encoding="utf-8") as f:
            f.write(f"{header}- [{now_hm}] {body}{extra}\n")
        return f"{day} notlarına eklendi: {body}"

    if act == "todo":
        body = (text or "").strip()
        if not body:
            return "HATA: Yapılacak madde metni boş olamaz."
        header = "" if note_file.exists() else f"# {day} Notları\n\n"
        extra = _format_extras(priority, tag)
        with note_file.open("a", encoding="utf-8") as f:
            f.write(f"{header}- [ ] {body}{extra} ({now_hm})\n")
        return f"{day} yapılacaklar listesine eklendi: {body}"

    if act in ("done", "undone"):
        needle = (text or "").strip().lower()
        if not needle or not note_file.is_file():
            return f"{day} için eşleşen görev bulunamadı."
        src_mark, dst_mark = ("- [ ] ", "- [x] ") if act == "done" else ("- [x] ", "- [ ] ")
        lines = note_file.read_text(encoding="utf-8").splitlines()
        changed = False
        for idx, line in enumerate(lines):
            if line.startswith(src_mark) and needle in line.lower():
                lines[idx] = line.replace(src_mark, dst_mark, 1)
                changed = True
                break
        if not changed:
            return f"'{text}' ile eşleşen görev bulunamadı."
        note_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        verb = "tamamlandı" if act == "done" else "yeniden açıldı"
        return f"Görev {verb} olarak işaretlendi: {text}"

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

    return "HATA: Geçersiz action."

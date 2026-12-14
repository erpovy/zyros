"""Kişisel takvim, ajanda, Türkiye resmi tatilleri, geri sayım, reminders.json ve .ics senkronu."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import re
import time

TR_FIXED_HOLIDAYS = (
    (1, 1, "Yılbaşı"),
    (4, 23, "Ulusal Egemenlik ve Çocuk Bayramı"),
    (5, 1, "Emek ve Dayanışma Günü"),
    (5, 19, "Atatürk'ü Anma, Gençlik ve Spor Bayramı"),
    (7, 15, "Demokrasi ve Millî Birlik Günü"),
    (8, 30, "Zafer Bayramı"),
    (10, 29, "Cumhuriyet Bayramı"),
)


def _data_dir() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _cal_path() -> Path:
    return _data_dir() / "calendar.json"


def _rem_path() -> Path:
    return _data_dir() / "reminders.json"


def _load() -> list[dict]:
    p = _cal_path()
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    p = _cal_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _parse_date(raw: str) -> dt.date:
    s = (raw or "").strip().lower()
    today = dt.date.today()
    if not s or s in ("bugün", "bugun", "today"):
        return today
    if s in ("yarın", "yarin", "tomorrow"):
        return today + dt.timedelta(days=1)
    if s in ("dün", "dun"):
        return today - dt.timedelta(days=1)
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        raise ValueError("Tarih YYYY-MM-DD, 'bugün' veya 'yarın' biçiminde olmalıdır.")
    return dt.date.fromisoformat(s)


def _sync_event_reminder(ev: dict, remind_min: int) -> None:
    if remind_min <= 0:
        return
    start_dt = dt.datetime.fromisoformat(f"{ev['date']}T{ev['time']}:00")
    due_ts = start_dt.timestamp() - remind_min * 60
    if due_ts <= time.time():
        return
    rp = _rem_path()
    now = time.time()
    try:
        items = json.loads(rp.read_text(encoding="utf-8")) if rp.is_file() else []
        if not isinstance(items, list):
            items = []
    except Exception:
        items = []
    active = [i for i in items if isinstance(i, dict) and float(i.get("due_ts", 0)) > now]
    rid = max((int(i.get("id", 0) or 0) for i in active), default=0) + 1
    active.append({
        "id": rid,
        "message": f"Yaklaşan etkinlik ({remind_min} dk sonra): {ev['title']} ({ev['time']})",
        "due_ts": due_ts,
        "source": f"calendar:{ev['id']}",
    })
    tmp = rp.with_suffix(".tmp")
    tmp.write_text(json.dumps(active[-50:], ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, rp)


def _fmt_event(ev: dict) -> str:
    loc = f" @ {ev['location']}" if ev.get("location") else ""
    return f"- #{ev['id']} {ev['date']} {ev['time']} ({ev.get('duration_min', 60)} dk): {ev['title']}{loc}"


def _export_ics(items: list[dict], path: str) -> str:
    out_p = Path(os.path.expandvars(os.path.expanduser(path.strip()))) if path and path.strip() else (_data_dir() / "zyros_takvim.ics")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Zyros//Takvim//TR"]
    for ev in items:
        try:
            st = dt.datetime.fromisoformat(f"{ev['date']}T{ev['time']}:00")
            en = st + dt.timedelta(minutes=int(ev.get("duration_min", 60)))
        except ValueError:
            continue
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:zyros-{ev['id']}@zyros.local",
            f"DTSTART:{st:%Y%m%dT%H%M%S}",
            f"DTEND:{en:%Y%m%dT%H%M%S}",
            f"SUMMARY:{ev.get('title', 'Etkinlik')}",
            *( [f"LOCATION:{ev['location']}"] if ev.get("location") else [] ),
            "END:VEVENT",
        ])
    lines.append("END:VCALENDAR")
    out_p.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return f"Takvim .ics olarak dışa aktarıldı ({len(items)} etkinlik): {out_p}"


def _import_ics(path: str, items: list[dict]) -> str:
    if not path or not path.strip():
        return "HATA: İçe aktarılacak .ics dosyası (path) belirtilmelidir."
    p = Path(os.path.expandvars(os.path.expanduser(path.strip())))
    if not p.is_file():
        return f"HATA: Dosya bulunamadı: {p}"
    raw = p.read_text(encoding="utf-8", errors="replace")
    blocks = re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", raw, re.S)
    next_id = max((int(i.get("id", 0) or 0) for i in items), default=0) + 1
    added = 0
    for blk in blocks:
        m_sum = re.search(r"^SUMMARY[^:]*:(.+)$", blk, re.M)
        m_dt = re.search(r"^DTSTART[^:]*:(\d{8})(?:T(\d{4}))?", blk, re.M)
        if not m_sum or not m_dt:
            continue
        d_raw = m_dt.group(1)
        t_raw = m_dt.group(2) or "0900"
        d_iso = f"{d_raw[:4]}-{d_raw[4:6]}-{d_raw[6:8]}"
        t_hm = f"{t_raw[:2]}:{t_raw[2:4]}"
        m_loc = re.search(r"^LOCATION[^:]*:(.+)$", blk, re.M)
        items.append({
            "id": next_id,
            "title": m_sum.group(1).strip(),
            "date": d_iso,
            "time": t_hm,
            "duration_min": 60,
            "location": m_loc.group(1).strip() if m_loc else "",
        })
        next_id += 1
        added += 1
    _save(items)
    return f"{added} etkinlik .ics dosyasından içe aktarıldı."


def run(
    action: str = "upcoming",
    title: str = "",
    date: str = "",
    time_str: str = "09:00",
    duration_min: int = 60,
    location: str = "",
    remind_before_min: int = 15,
    id: int | None = None,
    query: str = "",
    path: str = "",
    year: int = 0,
) -> str:
    act = (action or "upcoming").strip().lower()
    items = _load()
    today = dt.date.today()

    if act == "holidays":
        yr = int(year or today.year)
        lines = [f"{yr} Türkiye Resmi Tatilleri (Sabit Tarihler):"]
        for m, d, label in TR_FIXED_HOLIDAYS:
            hdate = dt.date(yr, m, d)
            diff = (hdate - today).days
            tag = f" ({diff} gün kaldı)" if diff >= 0 and yr == today.year else ""
            lines.append(f"- {hdate:%d.%m.%Y}: {label}{tag}")
        return "\n".join(lines)

    if act == "export_ics":
        return _export_ics(items, path)

    if act == "import_ics":
        return _import_ics(path, items)

    if act == "add":
        if not title or not title.strip():
            return "HATA: Etkinlik başlığı (title) boş olamaz."
        try:
            ev_date = _parse_date(date)
        except ValueError as exc:
            return f"HATA: {exc}"
        tm = (time_str or "09:00").strip()
        if not re.match(r"^\d{1,2}:\d{2}$", tm):
            return "HATA: Saat HH:MM biçiminde olmalıdır (ör. '14:30')."
        hh, mm = map(int, tm.split(":"))
        if hh > 23 or mm > 59:
            return "HATA: Geçersiz saat."
        tm_fmt = f"{hh:02d}:{mm:02d}"
        eid = max((int(i.get("id", 0) or 0) for i in items), default=0) + 1
        ev = {
            "id": eid,
            "title": title.strip(),
            "date": ev_date.isoformat(),
            "time": tm_fmt,
            "duration_min": max(5, min(int(duration_min or 60), 1440)),
            "location": (location or "").strip(),
        }
        items.append(ev)
        items.sort(key=lambda x: (x.get("date", ""), x.get("time", "")))
        _save(items)
        _sync_event_reminder(ev, int(remind_before_min or 0))
        return f"Etkinlik #{eid} eklendi: {ev['date']} {ev['time']} — {ev['title']}"

    if act == "today":
        t_iso = today.isoformat()
        hits = [ev for ev in items if ev.get("date") == t_iso]
        return f"Bugünkü etkinlikler ({t_iso}):\n" + "\n".join(_fmt_event(e) for e in hits) if hits else "Bugün planlanmış etkinlik yok."

    if act == "week":
        end_iso = (today + dt.timedelta(days=7)).isoformat()
        t_iso = today.isoformat()
        hits = [ev for ev in items if t_iso <= str(ev.get("date", "")) <= end_iso]
        return "Bu haftaki etkinlikler:\n" + "\n".join(_fmt_event(e) for e in hits) if hits else "Önümüzdeki 7 günde etkinlik yok."

    if act == "upcoming":
        t_iso = today.isoformat()
        hits = [ev for ev in items if str(ev.get("date", "")) >= t_iso][:15]
        return "Yaklaşan etkinlikler:\n" + "\n".join(_fmt_event(e) for e in hits) if hits else "Yaklaşan etkinlik yok."

    if act == "countdown":
        t_iso = today.isoformat()
        q = (query or title or "").strip().lower()
        cand = [ev for ev in items if str(ev.get("date", "")) >= t_iso and (not q or q in str(ev.get("title", "")).lower())]
        if not cand:
            return "Geri sayım yapılacak yaklaşan etkinlik bulunamadı."
        ev = cand[0]
        target_dt = dt.datetime.fromisoformat(f"{ev['date']}T{ev['time']}:00")
        delta = target_dt - dt.datetime.now()
        days = delta.days
        hrs = max(0, delta.seconds // 3600)
        return f"'{ev['title']}' etkinliğine {days} gün {hrs} saat kaldı ({ev['date']} {ev['time']})."

    if act == "search":
        q = (query or title or "").strip().lower()
        if not q:
            return "HATA: Aranacak metin belirtilmelidir."
        hits = [ev for ev in items if q in str(ev.get("title", "")).lower() or q in str(ev.get("location", "")).lower()]
        return "\n".join(_fmt_event(e) for e in hits[:20]) if hits else f"'{query or title}' ile eşleşen etkinlik yok."

    if act == "delete":
        q = (query or title or "").strip().lower()
        kept: list[dict] = []
        removed: list[dict] = []
        for ev in items:
            if (id is not None and int(ev.get("id", -1)) == int(id)) or (id is None and q and q in str(ev.get("title", "")).lower()):
                removed.append(ev)
            else:
                kept.append(ev)
        if not removed:
            return "Silinecek eşleşen etkinlik bulunamadı."
        _save(kept)
        return "Etkinlik silindi: " + ", ".join(f"#{r['id']} ({r['title']})" for r in removed)

    return "HATA: Geçersiz action."

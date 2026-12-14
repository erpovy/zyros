"""Windows bildirimli, saat hedefli, tekrarlı ve ertelemeli hatırlatıcı yöneticisi."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import time

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)
MAX_DELAY_SEC = 7 * 86400
VALID_REPEATS = {"", "hourly", "daily", "weekdays", "weekly"}


def _data_dir() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _store_path() -> Path:
    return _data_dir() / "reminders.json"


def _history_path() -> Path:
    return _data_dir() / "reminders_history.json"


def _load() -> list[dict]:
    p = _store_path()
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    now = time.time()
    active = [i for i in items if float(i.get("due_ts", 0)) > now][-50:]
    path = _store_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(active, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _append_history(entry: dict) -> None:
    hp = _history_path()
    try:
        items = json.loads(hp.read_text(encoding="utf-8")) if hp.is_file() else []
        if not isinstance(items, list):
            items = []
    except Exception:
        items = []
    items.append(entry)
    tmp = hp.with_suffix(".tmp")
    tmp.write_text(json.dumps(items[-40:], ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, hp)


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _spawn_toast(delay_sec: int, message: str) -> None:
    msg_q = _ps_quote(message)
    ico_q = _ps_quote(str(Path(__file__).resolve().parents[2] / "hud" / "zyros.ico"))
    script = (
        f"Start-Sleep -Seconds {delay_sec}; "
        "[console]::beep(880, 220); Start-Sleep -Milliseconds 120; [console]::beep(1175, 280); "
        "Add-Type -AssemblyName System.Windows.Forms; "
        "Add-Type -AssemblyName System.Drawing; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        f"if (Test-Path {ico_q}) {{ $n.Icon = New-Object System.Drawing.Icon({ico_q}) }} "
        "else { $n.Icon = [System.Drawing.SystemIcons]::Information }; "
        "$n.Visible = $true; "
        f"$n.ShowBalloonTip(8000, 'Zyros Hatırlatıcı', {msg_q}, [System.Windows.Forms.ToolTipIcon]::Info); "
        "Start-Sleep -Seconds 9; "
        "$n.Dispose()"
    )
    subprocess.Popen(
        ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=NO_WINDOW | DETACHED,
    )


def _normalize_items(items: list[dict], now: float) -> list[dict]:
    active = [dict(i) for i in items if float(i.get("due_ts", 0)) > now]
    next_id = max((int(i.get("id", 0) or 0) for i in active), default=0) + 1
    for item in active:
        if not item.get("id"):
            item["id"] = next_id
            next_id += 1
    return active


def _parse_at_time(raw: str) -> int:
    s = raw.strip().lower()
    now_dt = dt.datetime.now()
    m_dt = re.match(r"^(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})$", s)
    if m_dt:
        target = dt.datetime.strptime(f"{m_dt.group(1)} {int(m_dt.group(2)):02d}:{int(m_dt.group(3)):02d}", "%Y-%m-%d %H:%M")
        return int((target - now_dt).total_seconds())
    add_day = 0
    if s.startswith(("yarın ", "yarin ")):
        add_day = 1
        s = s.split(None, 1)[1].strip()
    m_hm = re.match(r"^(\d{1,2}):(\d{2})$", s)
    if not m_hm:
        raise ValueError("at_time 'HH:MM', 'yarın HH:MM' veya 'YYYY-MM-DD HH:MM' biçiminde olmalıdır.")
    hh, mm = int(m_hm.group(1)), int(m_hm.group(2))
    if hh > 23 or mm > 59:
        raise ValueError("Saat 00:00 ile 23:59 arasında olmalıdır.")
    target = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0) + dt.timedelta(days=add_day)
    if add_day == 0 and target <= now_dt:
        target += dt.timedelta(days=1)
    return int((target - now_dt).total_seconds())


def _valid_repeat(rep: str) -> str:
    r = (rep or "").strip().lower()
    if r in VALID_REPEATS:
        return r
    if re.match(r"^every:\d+[mh]$", r):
        return r
    raise ValueError("repeat değeri '', 'hourly', 'daily', 'weekdays', 'weekly' veya 'every:30m' olmalıdır.")


def run(
    action: str = "set",
    message: str = "Hatırlatma",
    minutes: float = 0,
    seconds: float = 0,
    hours: float = 0,
    at_time: str = "",
    repeat: str = "",
    id: int | None = None,
    query: str = "",
) -> str:
    act = (action or "set").strip().lower()
    now = time.time()
    items = _normalize_items(_load(), now)

    if act == "list":
        if not items:
            return "Aktif hatırlatıcı yok."
        lines = []
        for i in sorted(items, key=lambda x: x["due_ts"]):
            rem = max(0, int(i["due_ts"] - now))
            due_str = dt.datetime.fromtimestamp(i["due_ts"]).strftime("%d.%m %H:%M:%S")
            rep = f" [{i['repeat']}]" if i.get("repeat") else ""
            lines.append(f"- #{i['id']} {due_str} ({rem} sn kaldı){rep}: {i['message']}")
        return "\n".join(lines)

    if act == "history":
        hp = _history_path()
        if not hp.is_file():
            return "Hatırlatıcı geçmişi boş."
        try:
            hist = json.loads(hp.read_text(encoding="utf-8"))
        except Exception:
            hist = []
        if not hist:
            return "Hatırlatıcı geçmişi boş."
        lines = [f"- [{h.get('at', '')}] ({h.get('status', 'ok')}) {h.get('message', '')}" for h in reversed(hist[-20:])]
        return "Son hatırlatıcılar:\n" + "\n".join(lines)

    if act == "clear":
        if not items:
            return "Aktif hatırlatıcı yok."
        count = len(items)
        _save([])
        return f"Tüm aktif hatırlatıcılar temizlendi ({count} adet)."

    if act == "cancel":
        if not items:
            return "İptal edilecek aktif hatırlatıcı yok."
        target_id = int(id) if id is not None else None
        q = (query or (message if message != "Hatırlatma" else "") or "").strip().lower()
        kept: list[dict] = []
        removed: list[dict] = []
        for item in items:
            matched = False
            if target_id is not None and int(item.get("id", -1)) == target_id:
                matched = True
            elif target_id is None and q and q in str(item.get("message", "")).lower():
                matched = True
            if matched:
                removed.append(item)
            else:
                kept.append(item)
        if not removed:
            return "Eşleşen aktif hatırlatıcı bulunamadı."
        _save(kept)
        for r in removed:
            _append_history({"message": r.get("message", ""), "status": "iptal", "at": dt.datetime.now().strftime("%d.%m %H:%M")})
        summary = ", ".join(f"#{r['id']} ({r['message']})" for r in removed)
        return f"Hatırlatıcı iptal edildi: {summary}"

    if act == "snooze":
        mins = float(minutes or 10)
        delay = max(10, min(int(round(mins * 60 + float(seconds or 0))), MAX_DELAY_SEC))
        target_id = int(id) if id is not None else None
        q = (query or (message if message != "Hatırlatma" else "") or "").strip().lower()
        target_item = None
        for item in items:
            if (target_id is not None and int(item.get("id", -1)) == target_id) or (target_id is None and q and q in str(item.get("message", "")).lower()):
                target_item = item
                break
        if target_item is not None:
            target_item["due_ts"] = now + delay
            _save(items)
            due_str = dt.datetime.fromtimestamp(target_item["due_ts"]).strftime("%H:%M:%S")
            return f"Hatırlatıcı #{target_item['id']} ertelendi ({due_str}, {delay} sn sonra): {target_item['message']}"
        # Aktif değilse geçmişteki son hatırlatıcıyı yeniden kur
        hp = _history_path()
        last_msg = message if message != "Hatırlatma" else ""
        if not last_msg and hp.is_file():
            try:
                hist = json.loads(hp.read_text(encoding="utf-8"))
                if hist:
                    last_msg = str(hist[-1].get("message", ""))
            except Exception:
                pass
        if not last_msg:
            return "HATA: Ertelenecek aktif veya geçmiş hatırlatıcı bulunamadı."
        rid = max((int(i.get("id", 0) or 0) for i in items), default=0) + 1
        due_ts = now + delay
        items.append({"id": rid, "message": last_msg, "due_ts": due_ts, "created": dt.datetime.now().isoformat(timespec="seconds")})
        _save(items)
        due_str = dt.datetime.fromtimestamp(due_ts).strftime("%H:%M:%S")
        return f"Son hatırlatıcı #{rid} olarak ertelendi ({due_str}): {last_msg}"

    if act != "set":
        return "HATA: Geçersiz action. Kullanılabilir değerler: set, list, cancel, clear, snooze, history."

    try:
        rep = _valid_repeat(repeat)
    except ValueError as exc:
        return f"HATA: {exc}"

    if at_time and at_time.strip():
        try:
            delay = _parse_at_time(at_time)
        except ValueError as exc:
            return f"HATA: {exc}"
    else:
        delay = int(round(float(hours or 0) * 3600 + float(minutes or 0) * 60 + float(seconds or 0)))

    if delay < 1 or delay > MAX_DELAY_SEC:
        return "HATA: Süre 1 saniye ile 7 gün arasında olmalıdır."

    msg = (message or "Hatırlatma").strip()
    due_ts = now + delay
    rid = max((int(i.get("id", 0) or 0) for i in items), default=0) + 1
    rec: dict = {
        "id": rid,
        "message": msg,
        "due_ts": due_ts,
        "created": dt.datetime.now().isoformat(timespec="seconds"),
    }
    if rep:
        rec["repeat"] = rep
    items.append(rec)
    _save(items)
    if os.environ.get("ZYROS_REMINDER_DAEMON") != "1":
        _spawn_toast(delay, msg)
    due_str = dt.datetime.fromtimestamp(due_ts).strftime("%H:%M:%S")
    rep_tag = f", tekrar: {rep}" if rep else ""
    return f"Hatırlatıcı #{rid} kuruldu ({due_str}, {delay} sn sonra{rep_tag}): {msg}"

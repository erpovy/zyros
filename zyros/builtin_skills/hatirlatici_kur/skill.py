"""Windows bildirimli zamanlayıcı ve hatırlatıcı kurar/listeler."""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import time
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)


def _store_path() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    root.mkdir(parents=True, exist_ok=True)
    return root / "reminders.json"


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


def run(
    action: str = "set",
    message: str = "Hatırlatma",
    minutes: float = 0,
    seconds: float = 0,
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
            due_str = dt.datetime.fromtimestamp(i["due_ts"]).strftime("%H:%M:%S")
            lines.append(f"- #{i['id']} {due_str} ({rem} sn kaldı): {i['message']}")
        return "\n".join(lines)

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
        summary = ", ".join(f"#{r['id']} ({r['message']})" for r in removed)
        return f"Hatırlatıcı iptal edildi: {summary}"

    if act != "set":
        return "HATA: Geçersiz action. Kullanılabilir değerler: set, list, cancel, clear."

    delay = int(round(float(minutes or 0) * 60 + float(seconds or 0)))
    if delay < 1 or delay > 86400:
        return "HATA: Süre 1 saniye ile 24 saat (1440 dakika) arasında olmalıdır."

    msg = (message or "Hatırlatma").strip()
    due_ts = now + delay
    rid = max((int(i.get("id", 0) or 0) for i in items), default=0) + 1
    items.append({
        "id": rid,
        "message": msg,
        "due_ts": due_ts,
        "created": dt.datetime.now().isoformat(timespec="seconds"),
    })
    _save(items)
    if os.environ.get("ZYROS_REMINDER_DAEMON") != "1":
        _spawn_toast(delay, msg)
    due_str = dt.datetime.fromtimestamp(due_ts).strftime("%H:%M:%S")
    return f"Hatırlatıcı #{rid} kuruldu ({due_str}, {delay} sn sonra): {msg}"

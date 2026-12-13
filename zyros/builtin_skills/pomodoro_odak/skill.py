"""Zyros sesli bildirimli Pomodoro odaklanma ve mola zamanlayıcısı."""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from pathlib import Path


def _data_dir() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _state_path() -> Path:
    return _data_dir() / "pomodoro.json"


def _rem_path() -> Path:
    return _data_dir() / "reminders.json"


def _load_state() -> dict:
    p = _state_path()
    if not p.is_file():
        return {"active": None, "completed_today": 0, "day": dt.date.today().isoformat(), "total_minutes": 0}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"active": None, "completed_today": 0, "day": dt.date.today().isoformat(), "total_minutes": 0}
        today = dt.date.today().isoformat()
        if data.get("day") != today:
            data["day"] = today
            data["completed_today"] = 0
        return data
    except Exception:
        return {"active": None, "completed_today": 0, "day": dt.date.today().isoformat(), "total_minutes": 0}


def _save_state(data: dict) -> None:
    p = _state_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _sync_reminder(kind: str, task: str, due_ts: float | None) -> None:
    rp = _rem_path()
    now = time.time()
    try:
        items = json.loads(rp.read_text(encoding="utf-8")) if rp.is_file() else []
        if not isinstance(items, list):
            items = []
    except Exception:
        items = []
    kept = [i for i in items if isinstance(i, dict) and i.get("source") != "pomodoro" and float(i.get("due_ts", 0)) > now]
    if due_ts is not None:
        rid = max((int(i.get("id", 0) or 0) for i in kept), default=0) + 1
        label = f"Pomodoro tamamlandı: {task}. Mola verebilirsin." if kind == "focus" else "Mola süresi doldu, odaklanmaya dönebilirsin."
        kept.append({"id": rid, "message": label, "due_ts": due_ts, "source": "pomodoro"})
    tmp = rp.with_suffix(".tmp")
    tmp.write_text(json.dumps(kept[-50:], ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, rp)


def _reconcile_completed(state: dict, now: float) -> dict:
    active = state.get("active")
    if isinstance(active, dict) and float(active.get("due_ts", 0)) <= now:
        if active.get("kind") == "focus":
            state["completed_today"] = int(state.get("completed_today", 0)) + 1
            state["total_minutes"] = int(state.get("total_minutes", 0)) + int(active.get("minutes", 25))
        state["active"] = None
        _save_state(state)
    return state


def run(action: str = "start", minutes: float = 25, task: str = "Odak oturumu") -> str:
    act = (action or "start").strip().lower()
    now = time.time()
    state = _reconcile_completed(_load_state(), now)

    if act in ("start", "break"):
        kind = "focus" if act == "start" else "break"
        default_min = 25 if kind == "focus" else 5
        mins = float(minutes or default_min)
        if mins <= 0 or mins > 180:
            return "HATA: Süre 1 ile 180 dakika arasında olmalıdır."
        due_ts = now + mins * 60
        label = (task or ("Odak oturumu" if kind == "focus" else "Mola")).strip()
        state["active"] = {"kind": kind, "task": label, "minutes": round(mins, 1), "due_ts": due_ts}
        _save_state(state)
        _sync_reminder(kind, label, due_ts)
        due_str = dt.datetime.fromtimestamp(due_ts).strftime("%H:%M:%S")
        title = "Odaklanma" if kind == "focus" else "Mola"
        return f"{title} zamanlayıcısı başlatıldı ({mins:g} dk, bitiş {due_str}): {label}"

    if act == "status":
        active = state.get("active")
        if not isinstance(active, dict):
            return f"Aktif Pomodoro yok. Bugün tamamlanan: {state.get('completed_today', 0)} oturum."
        rem = max(0, int(active["due_ts"] - now))
        mm, ss = divmod(rem, 60)
        kind_tr = "Odak" if active.get("kind") == "focus" else "Mola"
        return f"Aktif {kind_tr}: {active.get('task')} — {mm:02d}:{ss:02d} kaldı."

    if act == "stop":
        had = state.get("active") is not None
        state["active"] = None
        _save_state(state)
        _sync_reminder("focus", "", None)
        return "Aktif Pomodoro durduruldu." if had else "Zaten aktif Pomodoro yoktu."

    if act == "stats":
        return f"Bugün tamamlanan Pomodoro: {state.get('completed_today', 0)} | Toplam odak: {state.get('total_minutes', 0)} dk."

    return "HATA: Geçersiz action. Kullanılabilir değerler: start, break, status, stop, stats."

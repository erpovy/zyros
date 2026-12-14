"""Zyros sesli bildirimli Pomodoro odaklanma, uzun mola, duraklatma, uzatma, seri ve hedef takibi."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import time


def _data_dir() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _state_path() -> Path:
    return _data_dir() / "pomodoro.json"


def _rem_path() -> Path:
    return _data_dir() / "reminders.json"


def _default_state() -> dict:
    return {
        "active": None,
        "paused": None,
        "completed_today": 0,
        "day": dt.date.today().isoformat(),
        "total_minutes": 0,
        "daily_goal": 4,
        "history": {},
        "task_minutes": {},
    }


def _load_state() -> dict:
    p = _state_path()
    if not p.is_file():
        return _default_state()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return _default_state()
        base = _default_state()
        base.update(data)
        today = dt.date.today().isoformat()
        if base.get("day") != today:
            base["day"] = today
            base["completed_today"] = 0
            base["task_minutes"] = {}
        return base
    except Exception:
        return _default_state()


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
        label = (
            f"Pomodoro tamamlandı: {task}. Mola verebilirsin."
            if kind == "focus"
            else "Mola süresi doldu, odaklanmaya dönebilirsin."
        )
        kept.append({"id": rid, "message": label, "due_ts": due_ts, "source": "pomodoro"})
    tmp = rp.with_suffix(".tmp")
    tmp.write_text(json.dumps(kept[-50:], ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, rp)


def _reconcile_completed(state: dict, now: float) -> dict:
    active = state.get("active")
    if isinstance(active, dict) and float(active.get("due_ts", 0)) <= now:
        if active.get("kind") == "focus":
            mins = int(round(float(active.get("minutes", 25))))
            state["completed_today"] = int(state.get("completed_today", 0)) + 1
            state["total_minutes"] = int(state.get("total_minutes", 0)) + mins
            today = dt.date.today().isoformat()
            hist = state.setdefault("history", {})
            hist[today] = int(hist.get(today, 0)) + 1
            tname = str(active.get("task") or "Odak oturumu")
            tmap = state.setdefault("task_minutes", {})
            tmap[tname] = int(tmap.get(tname, 0)) + mins
        state["active"] = None
        _save_state(state)
    return state


def _streak_days(history: dict) -> int:
    if not isinstance(history, dict) or not history:
        return 0
    streak = 0
    cur = dt.date.today()
    if int(history.get(cur.isoformat(), 0) or 0) == 0:
        cur -= dt.timedelta(days=1)
    while int(history.get(cur.isoformat(), 0) or 0) > 0:
        streak += 1
        cur -= dt.timedelta(days=1)
    return streak


def run(action: str = "start", minutes: float = 25, task: str = "Odak oturumu", goal: int | None = None) -> str:
    act = (action or "start").strip().lower()
    now = time.time()
    state = _reconcile_completed(_load_state(), now)

    if act == "set_goal":
        g = max(1, min(int(goal or minutes or 4), 24))
        state["daily_goal"] = g
        _save_state(state)
        return f"Günlük Pomodoro hedefi {g} oturum olarak ayarlandı."

    if act in ("start", "break", "long_break"):
        kind = "focus" if act == "start" else "break"
        if act == "start":
            default_min = 25
        elif act == "long_break":
            default_min = 15
        else:
            default_min = 15 if (state.get("completed_today", 0) > 0 and state.get("completed_today", 0) % 4 == 0) else 5
        mins = float(minutes if (minutes is not None and minutes != 25 or act == "start") else default_min)
        if act in ("break", "long_break") and minutes == 25:
            mins = float(default_min)
        if mins <= 0 or mins > 180:
            return "HATA: Süre 1 ile 180 dakika arasında olmalıdır."
        due_ts = now + mins * 60
        label = (task or ("Odak oturumu" if kind == "focus" else ("Uzun mola" if mins >= 15 else "Kısa mola"))).strip()
        state["active"] = {"kind": kind, "task": label, "minutes": round(mins, 1), "due_ts": due_ts}
        state["paused"] = None
        _save_state(state)
        _sync_reminder(kind, label, due_ts)
        due_str = dt.datetime.fromtimestamp(due_ts).strftime("%H:%M:%S")
        title = "Odaklanma" if kind == "focus" else ("Uzun mola" if mins >= 15 else "Mola")
        return f"{title} zamanlayıcısı başlatıldı ({mins:g} dk, bitiş {due_str}): {label}"

    if act == "pause":
        active = state.get("active")
        if not isinstance(active, dict):
            return "Duraklatılacak aktif Pomodoro yok."
        rem_sec = max(1, int(active["due_ts"] - now))
        state["paused"] = {**active, "remaining_sec": rem_sec}
        state["active"] = None
        _save_state(state)
        _sync_reminder("focus", "", None)
        mm, ss = divmod(rem_sec, 60)
        return f"Pomodoro duraklatıldı ({mm:02d}:{ss:02d} kaldı): {active.get('task')}"

    if act == "resume":
        paused = state.get("paused")
        if not isinstance(paused, dict):
            return "Devam ettirilecek duraklatılmış Pomodoro yok."
        rem_sec = max(1, int(paused.get("remaining_sec", 60)))
        due_ts = now + rem_sec
        kind = paused.get("kind", "focus")
        label = str(paused.get("task", "Odak oturumu"))
        state["active"] = {"kind": kind, "task": label, "minutes": paused.get("minutes", 25), "due_ts": due_ts}
        state["paused"] = None
        _save_state(state)
        _sync_reminder(kind, label, due_ts)
        mm, ss = divmod(rem_sec, 60)
        return f"Pomodoro devam ediyor ({mm:02d}:{ss:02d} kaldı): {label}"

    if act == "extend":
        active = state.get("active")
        if not isinstance(active, dict):
            return "Uzatılacak aktif Pomodoro yok."
        add_min = float(minutes or 5)
        if add_min <= 0 or add_min > 60:
            return "HATA: Uzatma süresi 1 ile 60 dakika arasında olmalıdır."
        active["due_ts"] = float(active["due_ts"]) + add_min * 60
        active["minutes"] = round(float(active.get("minutes", 25)) + add_min, 1)
        _save_state(state)
        _sync_reminder(active.get("kind", "focus"), str(active.get("task", "")), active["due_ts"])
        due_str = dt.datetime.fromtimestamp(active["due_ts"]).strftime("%H:%M:%S")
        return f"Oturum {add_min:g} dk uzatıldı (yeni bitiş {due_str})."

    if act == "status":
        active = state.get("active")
        if isinstance(active, dict):
            rem = max(0, int(active["due_ts"] - now))
            mm, ss = divmod(rem, 60)
            kind_tr = "Odak" if active.get("kind") == "focus" else "Mola"
            return f"Aktif {kind_tr}: {active.get('task')} — {mm:02d}:{ss:02d} kaldı."
        paused = state.get("paused")
        if isinstance(paused, dict):
            mm, ss = divmod(int(paused.get("remaining_sec", 0)), 60)
            return f"Duraklatılmış: {paused.get('task')} — {mm:02d}:{ss:02d} kaldı."
        return f"Aktif Pomodoro yok. Bugün tamamlanan: {state.get('completed_today', 0)}/{state.get('daily_goal', 4)} oturum."

    if act == "stop":
        had = state.get("active") is not None or state.get("paused") is not None
        state["active"] = None
        state["paused"] = None
        _save_state(state)
        _sync_reminder("focus", "", None)
        return "Aktif Pomodoro durduruldu." if had else "Zaten aktif Pomodoro yoktu."

    if act == "stats":
        done = state.get("completed_today", 0)
        dg = state.get("daily_goal", 4)
        streak = _streak_days(state.get("history", {}))
        tmap = state.get("task_minutes") or {}
        tasks_s = " | Görevler: " + ", ".join(f"{k} ({v} dk)" for k, v in list(tmap.items())[:5]) if tmap else ""
        return (
            f"Bugün tamamlanan Pomodoro: {done}/{dg} | Toplam odak: {state.get('total_minutes', 0)} dk"
            f" | Seri: {streak} gün{tasks_s}"
        )

    if act == "history":
        hist = state.get("history", {})
        if not hist:
            return "Henüz tamamlanmış Pomodoro geçmişi yok."
        rows = sorted(hist.items(), reverse=True)[:10]
        return "Pomodoro geçmişi:\n" + "\n".join(f"- {d}: {c} oturum" for d, c in rows)

    return "HATA: Geçersiz action."

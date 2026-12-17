"""Yerel otomasyonlar. Tetikleyiciler yalnızca görev kuyruğuna iş ekler."""
from __future__ import annotations

import datetime as dt
import os
import re
import threading
import time
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Callable

from zyros.tools.registry import Registry, Tool, schema
from zyros.watchers import (
    SYSTEM_METRICS, WatcherManager, _atomic_write_json, _fingerprint, _folder_files, _read_json,
)

FOLDERS = ("folder_create", "folder_change")
TRIGGERS = (*FOLDERS, "schedule", "app_start", "system_threshold", "manual")
PRESETS = ("calisma", "odak", "gece", "sunum", "oyun")
# Öğrenme için serbest metin, uygulama yolları veya özel rutin adları saklanmaz.
KNOWN_APPS = {"chrome", "firefox", "msedge", "code", "spotify", "discord", "notepad",
              "calc", "excel", "winword", "powerpnt", "outlook", "teams", "steam", "slack"}


def _apps() -> set[str]:
    import psutil
    return {p.info["name"] for p in psutil.process_iter(["name"]) if p.info["name"]}


def _text(value, label: str, limit: int = 120) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise ValueError(f"{label} gerekli (en çok {limit} karakter).")
    return value.strip()


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{low} ile {high} arasında bir tam sayı girin.")
    return value


def _clock(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise ValueError("Saat 00:00 ile 23:59 arasında olmalı.")
    return value


def _folder(value, *, destination=False) -> Path:
    path = Path(os.path.expandvars(_text(value, "Klasör yolu", 2048))).expanduser()
    if not path.is_absolute() or (not path.is_dir() and (not destination or path.exists())):
        raise ValueError("Geçerli bir klasörün tam yolunu girin.")
    return path.resolve()


def _app(value):
    name = _text(value, "Uygulama adı").casefold().removesuffix(".exe")
    if not re.fullmatch(r"[\w][\w .+()-]*", name):
        raise ValueError("Yalnızca uygulama adını girin (ör. Code.exe).")
    return name


def _trigger(raw: dict) -> dict:
    kind = raw.get("kind") if isinstance(raw, dict) else None
    if kind not in TRIGGERS:
        raise ValueError("Geçerli bir tetikleyici seçin.")
    result = {"kind": kind}
    if kind in FOLDERS:
        result["folder"] = str(_folder(raw.get("folder")))
    if kind == "schedule":
        result["time"] = _clock(raw.get("time"))
    if kind == "app_start":
        result["app"] = _app(raw.get("app"))
    if kind == "system_threshold":
        metric = raw.get("metric")
        if metric not in SYSTEM_METRICS:
            raise ValueError("Geçerli bir sistem ölçümü seçin.")
        result.update(metric=metric, threshold=_integer(raw.get("threshold"), 0, 150 if metric == "gpu_temp" else 100))
    return result


def _conditions(raw: dict, kind: str) -> dict:
    allowed = {"days", "start", "end"} if kind != "manual" else set()
    if kind in FOLDERS:
        allowed.update({"ext", "contains"})
    if not isinstance(raw, dict) or set(raw) - allowed:
        raise ValueError("Koşullar tetikleyiciye uygun değil.")
    result = {}
    if "days" in raw:
        if not isinstance(raw["days"], list) or not raw["days"]:
            raise ValueError("En az bir gün seçin.")
        result["days"] = sorted({_integer(day, 0, 6) for day in raw["days"]})
    if raw.get("start") or raw.get("end"):
        result.update(start=_clock(raw.get("start")), end=_clock(raw.get("end")))
    if raw.get("ext"):
        ext = _text(raw["ext"], "Uzantı")
        if not re.fullmatch(r"\.?\w+(?:\s*,\s*\.?\w+)*", ext):
            raise ValueError("Uzantıları virgülle ayırın (pdf, docx).")
        result["ext"] = ext.lower()
    if raw.get("contains"):
        result["contains"] = _text(raw["contains"], "Dosya adında aranacak metin")
    return result


def _step(step: dict, kind: str) -> dict:
    if not isinstance(step, dict) or not isinstance(step.get("args", {}), dict):
        raise ValueError("Adım için araç ve parametreler gerekli.")
    name, args = step.get("tool"), step.get("args", {})
    if name == "automation_notify":
        clean = {"message": _text(args.get("message"), "Bildirim metni", 500)}
    elif name == "automation_quiet":
        clean = {"minutes": _integer(args.get("minutes"), 0, 1440)}
    elif name == "automation_organize":
        if kind != "folder_create":
            raise ValueError("Tarihe göre taşıma yalnızca yeni dosyalarda kullanılabilir.")
        clean = {}
    elif name == "skill_akilli_yedek" and args.get("action") == "backup":
        source, dest = _folder(args.get("path")), _folder(args.get("destination"), destination=True)
        if dest.is_relative_to(source):
            raise ValueError("Yedek hedefi kaynak klasörün dışında olmalı.")
        clean = {"action": "backup", "path": str(source), "destination": str(dest)}
    elif name == "skill_gunluk_brifing_rutin" and args.get("action") == "run_routine":
        clean = {"action": "run_routine", "name": _text(args.get("name"), "Rutin adı")}
    elif name == "skill_pomodoro_odak" and args.get("action") == "start":
        clean = {"action": "start", "minutes": _integer(args.get("minutes", 25), 1, 180)}
    elif name == "set_volume":
        clean = {"percent": _integer(args.get("percent"), 0, 100)}
    elif name == "skill_ekran_parlaklik":
        clean = {"brightness": _integer(args.get("brightness"), 0, 100)}
    elif name == "open_app":
        clean = {"name": _app(args.get("name"))}
    elif name == "wait":
        clean = {"seconds": _integer(args.get("seconds"), 1, 15)}
    else:
        raise ValueError("Bu işlem otomasyon adımı olarak kullanılamaz.")
    if set(args) - set(clean):
        raise ValueError("Adımda desteklenmeyen parametreler var.")
    return {"tool": name, "args": clean}


def _snapshot(rule: dict, data_dir: Path) -> dict:
    folder = Path(rule["trigger"]["folder"])
    if folder.resolve(strict=True) != folder:
        raise ValueError("İzlenen klasörün konumu değişti.")
    conditions = rule["conditions"]
    contains = conditions.get("contains", "").casefold()
    # Yeni dosya kuralında her turda binlerce dosya için stat gerekmez.
    track_changes = rule["trigger"]["kind"] == "folder_change"
    return {name: _fingerprint(folder / name) if track_changes else None
            for name in _folder_files(folder, conditions.get("ext", ""), data_dir)
            if contains in name.casefold()}


def _matches(conditions: dict, now: dt.datetime) -> bool:
    if "days" in conditions and now.weekday() not in conditions["days"]:
        return False
    if "start" not in conditions:
        return True
    start, end, current = conditions["start"], conditions["end"], now.strftime("%H:%M")
    if start > end:  # Gece yarısını aşan zaman aralığı.
        return current >= start or current <= end
    return start <= current <= end


class AutomationManager:
    def __init__(self, data_dir: Path, dispatch: Callable, notify: Callable,
                 watchers: WatcherManager | None = None, apps_provider: Callable = _apps):
        self.path = Path(data_dir) / "automations.json"
        self.dispatch = dispatch
        self.notify = notify
        self.watchers = watchers or WatcherManager(data_dir)
        self.watchers.on_restore = self._restored
        self.apps_provider = apps_provider
        self._lock = threading.RLock()
        self._data = _read_json(self.path, {})
        if not isinstance(self._data, dict):
            self._data = {}
        self._rules = self._data.setdefault("rules", {})
        self._states = self._data.setdefault("states", {})
        self._batches = self._data.setdefault("batches", {})
        self._previous = None

    def _write(self):
        _atomic_write_json(self.path, self._data)

    def _rule(self, rid):
        if rid not in self._rules:
            raise ValueError("Otomasyon bulunamadı.")
        return self._rules[rid]

    def _running_apps(self):
        return {a.casefold().removesuffix(".exe") for a in self.apps_provider()}

    def _reset(self, rid, rule=None):
        initial = None
        if rule and rule["enabled"]:
            trigger = rule["trigger"]
            if trigger["kind"] in FOLDERS:
                initial = _snapshot(rule, self.path.parent)
            elif trigger["kind"] == "app_start":
                initial = trigger["app"] in self._running_apps()
        if rule and rule["trigger"]["kind"] == "schedule" and self._rules.get(rid, {}).get("trigger") == rule["trigger"]:
            initial = self._states.get(rid)
        self._states[rid] = initial
        for token, batch in list(self._batches.items()):
            if batch["rule_id"] == rid:
                del self._batches[token]

    def save(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("Otomasyon bilgileri gerekli.")
        name = _text(payload.get("name"), "Otomasyon adı")
        trigger = _trigger(payload.get("trigger"))
        kind = trigger["kind"]
        conditions = _conditions(payload.get("conditions", {}), kind)
        steps = payload.get("steps")
        if not isinstance(steps, list) or not 1 <= len(steps) <= 25:
            raise ValueError("1 ile 25 arasında adım ekleyin.")
        steps = [_step(s, kind) for s in steps]
        if sum(s["tool"] == "automation_organize" for s in steps) > 1:
            raise ValueError("Dosyaları taşıma adımını yalnızca bir kez ekleyin.")
        with self._lock:
            rid = payload.get("id") or payload.get("rule_id")
            old = self._rule(rid) if rid else {}
            rid = rid or uuid.uuid4().hex[:12]
            rule = dict(id=rid, name=name, trigger=trigger, conditions=conditions, steps=steps,
                        enabled=old.get("enabled", True), last_triggered=old.get("last_triggered"))
            if old.get("trigger") != trigger or old.get("conditions") != conditions or old.get("steps") != steps:
                self._reset(rid, rule)
            self._rules[rid] = rule
            self._write()
            return deepcopy(rule)

    def delete(self, rid: str) -> bool:
        with self._lock:
            self._rule(rid)
            self._reset(rid)
            del self._states[rid], self._rules[rid]
            self._write()
            return True

    def toggle(self, rid: str) -> dict:
        with self._lock:
            rule = self._rule(rid)
            changed = {**rule, "enabled": not rule["enabled"]}
            changed.pop("error", None)
            self._reset(rid, changed)
            self._rules[rid] = changed
            self._write()
            return deepcopy(changed)

    def run(self, rid: str) -> str:
        with self._lock:
            rule = self._rule(rid)
            if any(s["tool"] == "automation_organize" for s in rule["steps"]):
                raise ValueError("Bu otomasyon yalnızca yeni dosya geldiğinde çalışır.")
            return self.dispatch(rule["name"], deepcopy(rule["steps"]))

    def _restored(self, folder: Path, names: set[str]):
        with self._lock:
            changed = False
            for rid, rule in self._rules.items():
                state = self._states.get(rid)
                if isinstance(state, dict) and Path(rule["trigger"]["folder"]) == folder:
                    for name in names:
                        try:
                            state[name] = _fingerprint(folder / name) if rule["trigger"]["kind"] == "folder_change" else None
                            changed = True
                        except OSError:
                            continue
            if changed:
                self._write()

    def _event(self, rule, now, apps, metrics):
        """Birden çok dosya aynı taramada değiştiyse tek görev üret."""
        prev = self._states.get(rule["id"])
        trigger = rule["trigger"]
        kind = trigger["kind"]
        if kind in FOLDERS:
            files = _snapshot(rule, self.path.parent)
            if prev is None or prev == files:
                return files, False, {}
            known = {os.path.normcase(k): v for k, v in prev.items()}
            changes = [k for k, v in files.items() if os.path.normcase(k) not in known
                       or (kind == "folder_change" and known[os.path.normcase(k)] != v)]
            return files, bool(changes), changes
        if kind == "schedule":
            today = now.date().isoformat()
            due = trigger["time"] == now.strftime("%H:%M") and prev != today
            return today if due else prev, due, {}
        if kind == "app_start":
            active = trigger["app"] in apps
            return active, active and prev is False, {}
        metric = trigger["metric"]
        value = metrics.get(metric)
        if value is None:
            return prev, False, {}
        crossed = value <= trigger["threshold"] if metric == "battery_low" else value >= trigger["threshold"]
        return crossed, crossed and not prev, {}

    def _dispatch(self, rule, changes, now):
        steps = deepcopy(rule["steps"])
        token = None
        for step in steps:
            if step["tool"] == "automation_organize":
                # Görev yalnızca bu taramada eklenen ve hâlâ aynı olan dosyaları taşıyabilir.
                folder = Path(rule["trigger"]["folder"])
                files = {name: _fingerprint(folder / name) for name in changes}
                token = uuid.uuid4().hex
                self._batches[token] = dict(rule_id=rule["id"], folder=str(folder),
                                            files=files, bucket=f"Faturalar/{now:%Y-%m-%d}")
                step["args"] = {"batch": token}
                self._write()
        try:
            return self.dispatch(rule["name"], steps)
        except Exception:
            if token:
                self._batches.pop(token, None)
            raise

    def check_once(self, now: float | None = None) -> list[str]:
        ts = time.time() if now is None else now
        moment = dt.datetime.fromtimestamp(ts)
        jobs = []
        with self._lock:
            active = [r for r in self._rules.values() if r["enabled"] and r["trigger"]["kind"] != "manual"]
            dirty = False
            apps = metrics = None
            for rule in active:
                rid, kind = rule["id"], rule["trigger"]["kind"]
                try:
                    if kind == "app_start" and apps is None:
                        apps = self._running_apps()
                    if kind == "system_threshold" and metrics is None:
                        metrics = self.watchers.metrics_provider()
                    state, due, changes = self._event(rule, moment, apps, metrics)
                    if due and _matches(rule["conditions"], moment):
                        jobs.append(self._dispatch(rule, changes, moment))
                        rule["last_triggered"] = ts
                        dirty = True
                    if state != self._states.get(rid):
                        self._states[rid] = state
                        dirty = True
                    if rule.pop("error", None):
                        dirty = True
                except Exception as exc:
                    # Başarısız kuyruğa alma diğer kuralları veya sonraki denemeyi engellemez.
                    error = str(exc)[:250] or "Tetikleyici denetlenemedi."
                    if rule.get("error") != error:
                        rule["error"] = error
                        dirty = True
            if dirty:
                self._write()
        return jobs

    def _organize(self, batch: str) -> str:
        with self._lock:
            entry = self._batches.get(batch)
            if not entry:
                return "HATA: Taşıma kaydı artık geçerli değil."
            result = self.watchers.organize(**entry)
            # Sonraki taramadan önce aynı adla yeni bir dosya gelebilir.
            for name in entry["files"]:
                if not os.path.lexists(Path(entry["folder"]) / name):
                    self._states[entry["rule_id"]].pop(name, None)
            del self._batches[batch]
            self._write()
            return result

    def notifications_muted(self) -> bool:
        return self._data.get("quiet_until", 0) > time.time()

    def _quiet(self, minutes: int) -> str:
        with self._lock:
            self._data["quiet_until"] = time.time() + 60 * _integer(minutes, 0, 1440)
            self._write()
        return f"Zyros bildirimleri {minutes} dakika sessizde." if minutes else "Zyros bildirimleri açıldı."

    def _notify(self, message: str) -> str:
        self.notify("Otomasyon", _text(message, "Bildirim metni", 500))
        return "Bildirim kayda geçti." if self.notifications_muted() else "Bildirim gösterildi."

    def set_learning(self, enabled: bool) -> bool:
        with self._lock:
            self._data["learning"] = bool(enabled)
            if not enabled:
                self._data.pop("patterns", None)
                self._previous = None
            self._write()
            return True

    def observe(self, name: str, args: dict):
        """Yalnızca izinli, başarılı işlemlerin sıklığını say. Tam çağrı geçmişi tutma."""
        if not self._data.get("learning"):
            return
        with self._lock:
            previous, self._previous = self._previous, None
            if not self._data.get("learning"):
                return
            if name not in ("open_app", "set_volume", "skill_ekran_parlaklik",
                            "skill_pomodoro_odak", "skill_gunluk_brifing_rutin"):
                return
            if name == "skill_gunluk_brifing_rutin" and args.get("action") == "mode":
                args = {"action": "run_routine", "name": args.get("mode_name")}
            try:
                step = _step({"tool": name, "args": args}, "manual")
            except ValueError:
                return
            if name == "open_app" and step["args"]["name"] not in KNOWN_APPS:
                return
            if name == "skill_gunluk_brifing_rutin" and step["args"]["name"] not in PRESETS:
                return
            current = time.monotonic()
            self._previous = (current, step)
            candidates = [[step]]
            if previous and current - previous[0] <= 120 and previous[1] != step:
                candidates.append([previous[1], step])
            patterns = self._data.setdefault("patterns", [])
            for steps in candidates:
                prior = next((p for p in patterns if p["steps"] == steps), None)
                if prior:
                    patterns.remove(prior)
                patterns.append({"steps": steps, "count": prior["count"] + 1 if prior else 1})
            del patterns[:-40]
            self._write()

    @property
    def learning_enabled(self):
        with self._lock:
            return bool(self._data.get("learning"))

    def status(self):
        with self._lock:
            suggestions = [p for p in reversed(self._data.get("patterns", []))
                           if p["count"] >= 3 and not any(p["steps"] == r["steps"] for r in self._rules.values())]
            suggestions.sort(key=lambda p: (len(p["steps"]), p["count"]), reverse=True)
            routines = _read_json(self.path.with_name("routines.json"), {})
            return deepcopy({"rules": list(self._rules.values()), "learning": self._data.get("learning", False),
                             "suggestions": suggestions[:4], "quiet_until": self._data.get("quiet_until", 0),
                             "routines": sorted(set(PRESETS).union(routines if isinstance(routines, dict) else {}))})

    def register(self, reg: Registry):
        def manage(action="list", rule_id="", name="", trigger=None, conditions=None, steps=None):
            if action == "list":
                return self.status()["rules"]
            if action == "save":
                return self.save(dict(id=rule_id, name=name, trigger=trigger, conditions=conditions or {}, steps=steps))
            if action == "run":
                return f"Görev kuyruğuna alındı ({self.run(rule_id)})."
            if action == "toggle":
                return self.toggle(rule_id)
            if action == "delete":
                return self.delete(rule_id)
            raise ValueError("Geçersiz otomasyon işlemi.")

        text = {"type": "string"}
        reg.add(Tool("automation_notify", "Zyros bildirimi gösterir.", schema({"message": text}), self._notify))
        reg.add(Tool("automation_quiet", "Zyros bildirimlerini sessize alır. 0 dakika ile yeniden açar.",
                     schema({"minutes": {"type": "integer"}}), self._quiet, mutating=True))
        reg.add(Tool("automation_organize", "Yalnızca yeni dosya tetikleyicisinin verdiği grubu tarihine göre taşır.",
                     schema({"batch": text}), self._organize, mutating=True))
        reg.add(Tool(
            "manage_automations",
            "Otomasyonları yönetir. save için name, trigger, conditions ve steps gir. "
            "Adımlar: automation_notify(message), automation_quiet(minutes), automation_organize({} sadece "
            "folder_create), skill_akilli_yedek(action=backup,path,destination), "
            "skill_gunluk_brifing_rutin(action=run_routine,name), skill_pomodoro_odak(action=start,minutes), "
            "set_volume(percent), skill_ekran_parlaklik(brightness), open_app(name), wait(seconds).",
            schema({
                "action": {"type": "string", "enum": ["list", "save", "run", "toggle", "delete"]},
                "rule_id": text, "name": text,
                "trigger": schema({"kind": {"type": "string", "enum": list(TRIGGERS)}, "folder": text,
                                   "time": {"type": "string", "description": "HH:MM"}, "app": text,
                                   "metric": {"type": "string", "enum": list(SYSTEM_METRICS)},
                                   "threshold": {"type": "integer"}}, ["kind"]),
                "conditions": schema({"ext": text, "contains": text, "start": text, "end": text,
                                      "days": {"type": "array", "items": {"type": "integer"},
                                               "description": "Pazartesi 0, pazar 6"}}, []),
                "steps": {"type": "array", "items": schema({"tool": text, "args": {"type": "object"}})},
            }, ["action"]), manage, mutating=True))


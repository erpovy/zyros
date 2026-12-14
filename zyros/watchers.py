"""Proaktif arka plan gözcüleri: klasör izleme, sistem eşikleri, fiyat alarmı ve sabah brifingi."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from zyros.tools.registry import Registry, Tool, schema

log = logging.getLogger(__name__)

WATCHER_KINDS = ("folder_watch", "system_threshold", "price_alert", "morning_briefing")
SYSTEM_METRICS = ("cpu", "ram", "battery_low", "disk_high", "gpu_temp")

_AUTO_SORT_BUCKETS = {
    "Belgeler": {".pdf", ".doc", ".docx", ".txt", ".md", ".xlsx", ".csv", ".pptx", ".odt", ".rtf"},
    "Gorseller": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"},
    "Arsivler": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Kurulumlar": {".exe", ".msi", ".msix"},
    "Medya": {".mp3", ".wav", ".mp4", ".mkv", ".mov", ".flac"},
}


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _default_price_fetcher(symbol: str) -> float | None:
    import httpx
    sym = symbol.strip().upper()
    if sym in ("BTC", "ETH", "SOL", "BNB", "XRP", "DOGE"):
        pair = f"{sym}USDT"
        r = httpx.get(f"https://api.binance.com/api/v3/ticker/price?symbol={pair}", timeout=6)
        r.raise_for_status()
        return float(r.json()["price"])
    if sym in ("USD", "EUR", "GBP"):
        r = httpx.get(f"https://open.er-api.com/v6/latest/{sym}", timeout=6)
        r.raise_for_status()
        rates = r.json().get("rates") or {}
        if "TRY" in rates:
            return float(rates["TRY"])
    return None


def _default_system_metrics() -> dict[str, float | None]:
    out: dict[str, float | None] = {"cpu": None, "ram": None, "battery_low": None, "disk_high": None, "gpu_temp": None}
    try:
        import psutil
        out["cpu"] = float(psutil.cpu_percent(interval=0.0))
        out["ram"] = float(psutil.virtual_memory().percent)
        try:
            bat = psutil.sensors_battery()
            if bat is not None:
                out["battery_low"] = float(bat.percent)
        except Exception:
            pass
        try:
            root = os.environ.get("SystemDrive", "C:") + "\\"
            out["disk_high"] = float(psutil.disk_usage(root).percent)
        except Exception:
            pass
    except Exception:
        pass
    try:
        from zyros import telemetry
        gpu = telemetry._gpu()
        if gpu and gpu.get("temp") is not None:
            out["gpu_temp"] = float(gpu["temp"])
    except Exception:
        pass
    return out


class WatcherManager:
    def __init__(
        self,
        data_dir: Path,
        on_trigger: Callable[[str, str], None] | None = None,
        price_fetcher: Callable[[str], float | None] | None = None,
        metrics_provider: Callable[[], dict[str, float | None]] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.rules_path = self.data_dir / "watchers.json"
        self.state_path = self.data_dir / "watchers_state.json"
        self.on_trigger = on_trigger or (lambda _title, _msg: None)
        self.price_fetcher = price_fetcher or _default_price_fetcher
        self.metrics_provider = metrics_provider or _default_system_metrics

    def list_rules(self) -> list[dict[str, Any]]:
        raw = _read_json(self.rules_path, [])
        return raw if isinstance(raw, list) else []

    def _save_rules(self, rules: list[dict[str, Any]]) -> None:
        _atomic_write_json(self.rules_path, rules)

    def _load_state(self) -> dict[str, Any]:
        raw = _read_json(self.state_path, {})
        return raw if isinstance(raw, dict) else {}

    def _save_state(self, state: dict[str, Any]) -> None:
        _atomic_write_json(self.state_path, state)

    def add_rule(
        self,
        kind: str,
        *,
        folder: str = "",
        ext: str = "",
        auto_sort: bool = False,
        metric: str = "",
        threshold: float | None = None,
        symbol: str = "",
        direction: str = "above",
        target: float | None = None,
        cooldown_min: int = 15,
        message: str = "",
    ) -> dict[str, Any]:
        k = kind.strip().lower()
        if k not in WATCHER_KINDS:
            raise ValueError(f"Desteklenmeyen gözcü türü: {kind}")
        rule: dict[str, Any] = {
            "id": uuid.uuid4().hex[:8],
            "kind": k,
            "enabled": True,
            "cooldown_min": max(1, int(cooldown_min or 15)),
            "last_triggered": 0.0,
            "message": str(message or "").strip(),
        }
        if k == "folder_watch":
            target_dir = Path(folder).expanduser() if folder.strip() else (Path.home() / "Downloads")
            rule["folder"] = str(target_dir)
            rule["ext"] = str(ext or "").strip().lower()
            rule["auto_sort"] = bool(auto_sort)
        elif k == "system_threshold":
            m = metric.strip().lower()
            if m not in SYSTEM_METRICS:
                raise ValueError(f"Geçersiz metrik: {metric}")
            if threshold is None:
                raise ValueError("Eşik (threshold) değeri gerekli.")
            rule["metric"] = m
            rule["threshold"] = float(threshold)
        elif k == "price_alert":
            if not symbol.strip() or target is None:
                raise ValueError("Fiyat alarmı için sembol ve hedef değer gerekli.")
            rule["symbol"] = symbol.strip().upper()
            rule["direction"] = "below" if str(direction).strip().lower() == "below" else "above"
            rule["target"] = float(target)
        rules = self.list_rules()
        rules.append(rule)
        self._save_rules(rules)
        return rule

    def remove_rule(self, rule_id: str) -> bool:
        rid = str(rule_id or "").strip()
        rules = self.list_rules()
        kept = [r for r in rules if r.get("id") != rid]
        if len(kept) == len(rules):
            return False
        self._save_rules(kept)
        return True

    def toggle_rule(self, rule_id: str, enabled: bool | None = None) -> dict[str, Any] | None:
        rid = str(rule_id or "").strip()
        rules = self.list_rules()
        target = None
        for r in rules:
            if r.get("id") == rid:
                r["enabled"] = (not bool(r.get("enabled", True))) if enabled is None else bool(enabled)
                target = r
                break
        if target is not None:
            self._save_rules(rules)
        return target

    def _auto_sort_file(self, folder: Path, file_path: Path) -> str:
        ext = file_path.suffix.lower()
        bucket = next((b for b, exts in _AUTO_SORT_BUCKETS.items() if ext in exts), "Diger")
        dest_dir = folder / bucket
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / file_path.name
        if dest.exists():
            dest = dest_dir / f"{file_path.stem}_{int(time.time())}{file_path.suffix}"
        shutil.move(str(file_path), str(dest))
        return f"{bucket}/{dest.name}"

    def _build_morning_briefing(self, metrics: dict[str, float | None]) -> str:
        today = dt.date.today()
        parts = [f"Günaydın! {today.strftime('%d.%m.%Y')} günlük özeti:"]
        rem_path = self.data_dir / "reminders.json"
        rems = _read_json(rem_path, [])
        if isinstance(rems, list) and rems:
            parts.append(f"{len(rems)} aktif hatırlatıcı var.")
        cal_path = self.data_dir / "calendar.json"
        events = _read_json(cal_path, [])
        if isinstance(events, list):
            today_str = today.isoformat()
            todays = [e for e in events if isinstance(e, dict) and str(e.get("date") or "").startswith(today_str)]
            if todays:
                titles = ", ".join(str(e.get("title") or "Etkinlik") for e in todays[:3])
                parts.append(f"Bugünkü takvim ({len(todays)}): {titles}.")
        bat = metrics.get("battery_low")
        if bat is not None and bat <= 25:
            parts.append(f"Pil seviyesi düşük (%{int(bat)}).")
        return " ".join(parts)

    def check_once(self, now: float | None = None) -> list[dict[str, Any]]:
        rules = self.list_rules()
        if not rules:
            return []
        ts = time.time() if now is None else float(now)
        state = self._load_state()
        seen_folders: dict[str, list[str]] = state.setdefault("seen_folders", {})
        last_price_poll = float(state.get("last_price_poll", 0.0) or 0.0)
        triggered: list[dict[str, Any]] = []
        rules_dirty = False
        state_dirty = False

        needs_metrics = any(r.get("enabled") and r.get("kind") in ("system_threshold", "morning_briefing") for r in rules)
        metrics = self.metrics_provider() if needs_metrics else {}

        has_price_rule = any(r.get("enabled") and r.get("kind") == "price_alert" for r in rules)
        poll_price_now = has_price_rule and (ts - last_price_poll >= 180.0)
        price_cache: dict[str, float | None] = {}
        if poll_price_now:
            state["last_price_poll"] = ts
            state_dirty = True

        for rule in rules:
            if not rule.get("enabled", True):
                continue
            rid = str(rule.get("id") or "")
            kind = rule.get("kind")
            cooldown_sec = max(60.0, float(rule.get("cooldown_min", 15)) * 60.0)
            last_trig = float(rule.get("last_triggered", 0.0) or 0.0)

            if kind == "folder_watch":
                folder = Path(str(rule.get("folder") or ""))
                if not folder.is_dir():
                    continue
                exts = {e.strip().lower() for e in str(rule.get("ext") or "").split(",") if e.strip()}
                current = sorted(
                    p.name for p in folder.iterdir()
                    if p.is_file() and (not exts or p.suffix.lower() in exts)
                )
                prev = seen_folders.get(rid)
                if prev is None:
                    seen_folders[rid] = current[-200:]
                    state_dirty = True
                    continue
                new_files = [n for n in current if n not in set(prev)]
                if new_files:
                    moved: list[str] = []
                    if rule.get("auto_sort"):
                        for fn in new_files[:5]:
                            try:
                                moved.append(self._auto_sort_file(folder, folder / fn))
                            except Exception:
                                pass
                    seen_folders[rid] = [n for n in current if n not in set(new_files) or not rule.get("auto_sort")][-200:]
                    state_dirty = True
                    custom = str(rule.get("message") or "").strip()
                    detail = f"{folder.name} klasörüne yeni dosya: {', '.join(new_files[:3])}"
                    if moved:
                        detail += f" (taşındı: {', '.join(moved[:3])})"
                    msg = f"{custom} — {detail}" if custom else detail
                    rule["last_triggered"] = ts
                    rules_dirty = True
                    triggered.append({"id": rid, "kind": kind, "message": msg})
                    self.on_trigger("Klasör Gözcüsü", msg)

            elif kind == "system_threshold":
                if ts - last_trig < cooldown_sec:
                    continue
                metric = str(rule.get("metric") or "")
                thresh = float(rule.get("threshold", 0))
                val = metrics.get(metric)
                if val is None:
                    continue
                hit = (val <= thresh) if metric == "battery_low" else (val >= thresh)
                if hit:
                    custom = str(rule.get("message") or "").strip()
                    msg = custom or f"Sistem uyarısı ({metric}): %{val:.0f} (eşik: {thresh:.0f})."
                    if metric == "gpu_temp" and not custom:
                        msg = f"GPU sıcaklığı {val:.0f}°C seviyesine ulaştı (eşik: {thresh:.0f}°C)."
                    rule["last_triggered"] = ts
                    rules_dirty = True
                    triggered.append({"id": rid, "kind": kind, "message": msg})
                    self.on_trigger("Sistem Gözcüsü", msg)

            elif kind == "price_alert":
                if not poll_price_now or (ts - last_trig < cooldown_sec):
                    continue
                sym = str(rule.get("symbol") or "").upper()
                if sym not in price_cache:
                    try:
                        price_cache[sym] = self.price_fetcher(sym)
                    except Exception as exc:
                        log.debug("Fiyat gözcüsü hatası (%s): %s", sym, exc)
                        price_cache[sym] = None
                price = price_cache[sym]
                if price is None:
                    continue
                target = float(rule.get("target", 0))
                direction = str(rule.get("direction") or "above")
                hit = (price >= target) if direction == "above" else (price <= target)
                if hit:
                    custom = str(rule.get("message") or "").strip()
                    msg = custom or f"Fiyat alarmı: {sym} şu an {price:.2f} (hedef {direction}: {target:.2f})."
                    rule["last_triggered"] = ts
                    rules_dirty = True
                    triggered.append({"id": rid, "kind": kind, "message": msg})
                    self.on_trigger("Fiyat Alarmı", msg)

            elif kind == "morning_briefing":
                today_key = dt.date.fromtimestamp(ts).isoformat()
                if state.get("last_briefing_day") == today_key:
                    continue
                state["last_briefing_day"] = today_key
                state_dirty = True
                msg = self._build_morning_briefing(metrics)
                rule["last_triggered"] = ts
                rules_dirty = True
                triggered.append({"id": rid, "kind": kind, "message": msg})
                self.on_trigger("Sabah Brifingi", msg)

        if rules_dirty:
            self._save_rules(rules)
        if state_dirty:
            self._save_state(state)
        return triggered

    def register(self, reg: Registry) -> None:
        str_ = {"type": "string"}
        num_ = {"type": "number"}

        def _manage(
            action: str = "list",
            kind: str = "",
            rule_id: str = "",
            folder: str = "",
            ext: str = "",
            auto_sort: bool = False,
            metric: str = "",
            threshold: float | None = None,
            symbol: str = "",
            direction: str = "above",
            target: float | None = None,
            cooldown_min: int = 15,
            message: str = "",
        ) -> Any:
            act = (action or "list").strip().lower()
            if act == "list":
                return self.list_rules() or "Kayıtlı proaktif gözcü yok."
            if act == "add":
                rule = self.add_rule(
                    kind,
                    folder=folder,
                    ext=ext,
                    auto_sort=auto_sort,
                    metric=metric,
                    threshold=threshold,
                    symbol=symbol,
                    direction=direction,
                    target=target,
                    cooldown_min=cooldown_min,
                    message=message,
                )
                return f"Gözcü eklendi (#{rule['id']}): {rule['kind']}"
            if act == "remove":
                return "Gözcü silindi." if self.remove_rule(rule_id) else "Bu ID ile gözcü bulunamadı."
            if act == "toggle":
                res = self.toggle_rule(rule_id)
                return f"Gözcü {'açıldı' if res['enabled'] else 'kapatıldı'}." if res else "Gözcü bulunamadı."
            return "HATA: geçersiz action (list|add|remove|toggle)."

        reg.add(Tool(
            "manage_watchers",
            "Arka plan gözcü kurallarını (klasör, sistem, fiyat, brifing) yönetir.",
            schema({
                "action": {"type": "string", "enum": ["list", "add", "remove", "toggle"]},
                "kind": {"type": "string", "enum": list(WATCHER_KINDS)},
                "rule_id": str_,
                "folder": str_,
                "ext": str_,
                "auto_sort": {"type": "boolean"},
                "metric": {"type": "string", "enum": list(SYSTEM_METRICS)},
                "threshold": num_,
                "symbol": str_,
                "direction": {"type": "string", "enum": ["above", "below"]},
                "target": num_,
                "message": str_,
            }, ["action"]),
            _manage,
            mutating=True,
        ))

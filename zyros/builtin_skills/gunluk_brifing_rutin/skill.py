"""Günlük brifing (not, takvim, hatırlatıcı, Pomodoro, sistem, hava, kur) ve masaüstü sahne/rutin motoru."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import time
import xml.etree.ElementTree as ET

import httpx
import psutil

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PRESET_MODES = {
    "calisma": {"theme": "dark", "brightness": 75, "volume": 40, "pomodoro_min": 0},
    "odak": {"theme": "dark", "brightness": 65, "volume": 25, "pomodoro_min": 25},
    "gece": {"theme": "dark", "brightness": 20, "volume": 15, "pomodoro_min": 0},
    "sunum": {"theme": "light", "brightness": 90, "volume": 70, "pomodoro_min": 0},
    "oyun": {"theme": "dark", "brightness": 85, "volume": 65, "pomodoro_min": 0},
}


def _data_dir() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _routines_path() -> Path:
    return _data_dir() / "routines.json"


def _load_routines() -> dict[str, dict]:
    p = _routines_path()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_routines(data: dict[str, dict]) -> None:
    p = _routines_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _set_theme(theme: str) -> str:
    val = 0 if theme == "dark" else 1
    cmd = (
        "$p = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize'; "
        f"Set-ItemProperty -Path $p -Name AppsUseLightTheme -Value {val} -ErrorAction SilentlyContinue; "
        f"Set-ItemProperty -Path $p -Name SystemUsesLightTheme -Value {val} -ErrorAction SilentlyContinue"
    )
    proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                          capture_output=True, timeout=10, creationflags=NO_WINDOW)
    return f"tema={theme}" if proc.returncode == 0 else "tema atlandı"


def _set_brightness(pct: int) -> str:
    b = max(0, min(int(pct), 100))
    cmd = (
        "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | Select-Object -First 1; "
        f"Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={b}}} | Out-Null; 'OK'"
    )
    proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                          capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW)
    return f"parlaklık=%{b}" if proc.returncode == 0 and "OK" in (proc.stdout or "") else "parlaklık desteklenmiyor"


def _set_volume(pct: int) -> str:
    try:
        import comtypes
        from pycaw.pycaw import AudioUtilities

        comtypes.CoInitialize()
        try:
            lvl = max(0, min(int(pct), 100)) / 100.0
            AudioUtilities.GetSpeakers().EndpointVolume.SetMasterVolumeLevelScalar(lvl, None)
            return f"ses=%{int(lvl * 100)}"
        finally:
            comtypes.CoUninitialize()
    except Exception:
        return "ses ayarlanamadı"


def _start_pomodoro(mins: int, label: str = "Odak rutini") -> str:
    data_dir = _data_dir()
    pomo_p = data_dir / "pomodoro.json"
    rem_p = data_dir / "reminders.json"
    now = time.time()
    due_ts = now + mins * 60
    try:
        st = json.loads(pomo_p.read_text(encoding="utf-8")) if pomo_p.is_file() else {}
        if not isinstance(st, dict):
            st = {}
    except Exception:
        st = {}
    st["active"] = {"kind": "focus", "task": label, "minutes": mins, "due_ts": due_ts}
    tmp = pomo_p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, pomo_p)

    try:
        rems = json.loads(rem_p.read_text(encoding="utf-8")) if rem_p.is_file() else []
        if not isinstance(rems, list):
            rems = []
    except Exception:
        rems = []
    rems = [r for r in rems if isinstance(r, dict) and r.get("source") != "pomodoro" and float(r.get("due_ts", 0)) > now]
    rid = max((int(r.get("id", 0) or 0) for r in rems), default=0) + 1
    rems.append({"id": rid, "message": f"Pomodoro tamamlandı: {label}.", "due_ts": due_ts, "source": "pomodoro"})
    tmp_r = rem_p.with_suffix(".tmp")
    tmp_r.write_text(json.dumps(rems[-50:], ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_r, rem_p)
    return f"pomodoro={mins} dk"


def _apply_routine(name: str, cfg: dict) -> str:
    applied: list[str] = []
    if cfg.get("theme") in ("dark", "light"):
        applied.append(_set_theme(cfg["theme"]))
    if cfg.get("brightness") is not None and int(cfg["brightness"]) >= 0:
        applied.append(_set_brightness(int(cfg["brightness"])))
    if cfg.get("volume") is not None and int(cfg["volume"]) >= 0:
        applied.append(_set_volume(int(cfg["volume"])))
    if cfg.get("pomodoro_min") and int(cfg["pomodoro_min"]) > 0:
        applied.append(_start_pomodoro(int(cfg["pomodoro_min"]), f"{name} modu"))
    apps_raw = str(cfg.get("apps") or "").strip()
    if apps_raw:
        opened = 0
        for target in [a.strip() for a in apps_raw.split(",") if a.strip()][:6]:
            try:
                os.startfile(target)
                opened += 1
            except Exception:
                pass
        if opened:
            applied.append(f"{opened} uygulama açıldı")
    return f"'{name}' rutini çalıştırıldı: " + (", ".join(applied) if applied else "tamam")


def _build_briefing(city: str, include_fx: bool) -> str:
    data_dir = _data_dir()
    now = dt.datetime.now()
    today_iso = now.date().isoformat()
    gunler = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
    lines = [f"Günlük Brifing — {now:%d.%m.%Y %H:%M} ({gunler[now.weekday()]})"]

    # Açık yapılacaklar ve bugünkü notlar
    notes_dir = data_dir / "notes"
    open_todos: list[str] = []
    if notes_dir.is_dir():
        for p in sorted(notes_dir.glob("*.md"), reverse=True)[:14]:
            for ln in p.read_text(encoding="utf-8").splitlines():
                if ln.startswith("- [ ] "):
                    open_todos.append(f"[{p.stem}] {ln[6:]}")
    lines.append(f"Açık Görevler: {len(open_todos)} adet" + (" -> " + "; ".join(open_todos[:5]) if open_todos else ""))

    # Takvim
    cal_p = data_dir / "calendar.json"
    if cal_p.is_file():
        try:
            evs = [e for e in json.loads(cal_p.read_text(encoding="utf-8")) if str(e.get("date", "")) == today_iso]
            if evs:
                lines.append("Bugünkü Takvim: " + ", ".join(f"{e['time']} {e['title']}" for e in evs[:5]))
            else:
                lines.append("Bugünkü Takvim: Etkinlik yok.")
        except Exception:
            pass

    # Hatırlatıcılar
    rem_p = data_dir / "reminders.json"
    if rem_p.is_file():
        try:
            now_ts = time.time()
            rems = [r for r in json.loads(rem_p.read_text(encoding="utf-8")) if float(r.get("due_ts", 0)) > now_ts]
            if rems:
                lines.append(f"Aktif Hatırlatıcılar: {len(rems)} adet")
        except Exception:
            pass

    # Sistem sağlığı
    cpu = psutil.cpu_percent(interval=0.1)
    vm = psutil.virtual_memory()
    bat = psutil.sensors_battery()
    bat_s = f" | Pil %{bat.percent:.0f}" if bat else ""
    lines.append(f"Sistem: CPU %{cpu:.0f} | RAM %{vm.percent:.0f}{bat_s}")

    # Opsiyonel hava durumu
    if city and city.strip():
        try:
            geo = httpx.get("https://geocoding-api.open-meteo.com/v1/search",
                            params={"name": city.strip(), "count": 1, "language": "tr", "format": "json"}, timeout=6)
            places = geo.json().get("results") or []
            if places:
                p = places[0]
                fc = httpx.get("https://api.open-meteo.com/v1/forecast",
                               params={"latitude": p["latitude"], "longitude": p["longitude"], "current": "temperature_2m,wind_speed_10m"}, timeout=6)
                cur = fc.json().get("current") or {}
                lines.append(f"Hava ({p.get('name', city)}): {cur.get('temperature_2m')}°C, rüzgar {cur.get('wind_speed_10m')} km/s")
        except Exception:
            pass

    # Opsiyonel döviz
    if include_fx:
        try:
            r = httpx.get("https://www.tcmb.gov.tr/kurlar/today.xml", timeout=6)
            root = ET.fromstring(r.text)
            fx_bits: list[str] = []
            for cur in root.findall("Currency"):
                code = cur.attrib.get("CurrencyCode", "")
                if code in ("USD", "EUR"):
                    fx_bits.append(f"{code} {cur.findtext('ForexSelling')}")
            if fx_bits:
                lines.append("TCMB: " + " | ".join(fx_bits))
        except Exception:
            pass

    return "\n".join(lines)


def run(
    action: str = "briefing",
    mode_name: str = "calisma",
    city: str = "",
    include_fx: bool = False,
    name: str = "",
    theme: str | None = None,
    brightness: int | None = None,
    volume: int | None = None,
    apps: str = "",
    pomodoro_min: int = 0,
) -> str:
    act = (action or "briefing").strip().lower()
    if act == "briefing":
        return _build_briefing(city, include_fx)

    if act == "mode":
        m = (mode_name or "calisma").strip().lower()
        if m not in PRESET_MODES:
            return f"HATA: Geçersiz mode_name. Seçenekler: {', '.join(PRESET_MODES)}."
        return _apply_routine(m, PRESET_MODES[m])

    if act == "save_routine":
        rname = (name or "").strip().lower()
        if not rname:
            return "HATA: Kaydedilecek rutin adı (name) belirtilmelidir."
        routines = _load_routines()
        routines[rname] = {
            "theme": theme,
            "brightness": brightness,
            "volume": volume,
            "apps": apps,
            "pomodoro_min": pomodoro_min,
        }
        _save_routines(routines)
        return f"'{rname}' rutini kaydedildi."

    if act == "run_routine":
        rname = (name or mode_name or "").strip().lower()
        routines = _load_routines()
        if rname in routines:
            return _apply_routine(rname, routines[rname])
        if rname in PRESET_MODES:
            return _apply_routine(rname, PRESET_MODES[rname])
        return f"HATA: '{rname}' adlı rutin bulunamadı."

    if act == "list_routines":
        routines = _load_routines()
        lines = ["Hazır modlar: " + ", ".join(PRESET_MODES)]
        if routines:
            lines.append("Özel rutinler: " + ", ".join(sorted(routines)))
        return "\n".join(lines)

    if act == "delete_routine":
        rname = (name or "").strip().lower()
        routines = _load_routines()
        if rname not in routines:
            return f"HATA: '{rname}' adlı özel rutin bulunamadı."
        del routines[rname]
        _save_routines(routines)
        return f"'{rname}' rutini silindi."

    return "HATA: Geçersiz action."

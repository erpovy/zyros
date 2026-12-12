"""Bilgisayar kontrol araçları: komut, uygulama, dosya, web, masaüstü."""
from __future__ import annotations

import datetime as dt
import html
import os
import re
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any

import httpx

from zyros import safety
from zyros.config import settings
from zyros.tools.registry import Registry, Tool, schema

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_FETCH_BYTES = 2 * 1024 * 1024


def _ps(command: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, creationflags=NO_WINDOW,
    )


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


# --- komut ve kod ---------------------------------------------------------

def run_powershell(command: str, timeout: int = 60) -> str:
    timeout = max(1, min(int(timeout), 600))
    proc = _ps(f"[Console]::OutputEncoding=[Text.Encoding]::UTF8; {command}", timeout)
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    return f"çıkış kodu {proc.returncode}\n{out}" + (f"\nHATA ÇIKTISI:\n{err}" if err else "")


def run_python(code: str, timeout: int = 120) -> str:
    timeout = max(1, min(int(timeout), 600))
    proc = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "-c", code], capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout, creationflags=NO_WINDOW, cwd=str(settings.data_dir),
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    return f"çıkış kodu {proc.returncode}\n{proc.stdout.strip()}" + (f"\nHATA:\n{proc.stderr.strip()}" if proc.stderr.strip() else "")


# --- uygulamalar ve web ----------------------------------------------------

def _start_menu_shortcuts() -> list[Path]:
    roots = [Path(os.environ.get("ProgramData", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
             Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
             Path.home() / "Desktop", Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop"]
    found: list[Path] = []
    for root in roots:
        if root.exists():
            found += [p for p in root.rglob("*") if p.suffix.lower() in (".lnk", ".url", ".appref-ms")]
    return found


def open_app(name: str) -> str:
    query = name.lower().strip()
    matches = [p for p in _start_menu_shortcuts() if query in p.stem.lower()]
    if matches:
        best = min(matches, key=lambda p: len(p.stem))
        os.startfile(str(best))
        return f"Açıldı: {best.stem}"
    proc = _ps(f"Start-Process {_ps_quote(name)}", 20)
    if proc.returncode == 0:
        return f"Başlatıldı: {name}"
    return f"'{name}' bulunamadı. Başlat menüsünde eşleşen kısayol yok. Hata: {proc.stderr.strip()[:300]}"


def open_url(url: str) -> str:
    if not re.match(r"^https?://", url):
        url = "https://" + url
    webbrowser.open(url)
    return f"Tarayıcıda açıldı: {url}"


def web_search(query: str, max_results: int = 6) -> list[dict[str, Any]] | str:
    from ddgs import DDGS
    from ddgs.exceptions import DDGSException
    try:
        results = DDGS().text(query, region="tr-tr", max_results=max(1, min(int(max_results), 15)))
    except DDGSException:
        return "Arama sonucu bulunamadı; farklı anahtar kelimelerle tekrar dene."
    return [{"title": r.get("title"), "url": r.get("href"), "snippet": r.get("body")} for r in results]


def fetch_page(url: str) -> str:
    if not re.match(r"^https?://", url):
        url = "https://" + url
    chunks: list[bytes] = []
    total = 0
    with httpx.stream("GET", url, follow_redirects=True, timeout=20,
                      headers={"User-Agent": "Mozilla/5.0 Zyros"}) as resp:
        resp.raise_for_status()
        for chunk in resp.iter_bytes():
            chunks.append(chunk)
            total += len(chunk)
            if total >= MAX_FETCH_BYTES:
                break
    raw = b"".join(chunks)[:MAX_FETCH_BYTES].decode("utf-8", errors="replace")
    text = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", raw)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


# --- dosyalar --------------------------------------------------------------

def list_dir(path: str) -> list[str]:
    p = Path(os.path.expandvars(os.path.expanduser(path)))
    items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
    return [f"{'[D] ' if i.is_dir() else ''}{i.name}" for i in items[:300]]


def read_file(path: str) -> str:
    return Path(os.path.expandvars(os.path.expanduser(path))).read_text(encoding="utf-8", errors="replace")


def write_file(path: str, content: str, append: bool = False) -> str:
    p = Path(os.path.expandvars(os.path.expanduser(path)))
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a" if append else "w", encoding="utf-8") as f:
        f.write(content)
    return f"Yazıldı: {p}"


def move_path(source: str, destination: str) -> str:
    import shutil
    src = os.path.expandvars(os.path.expanduser(source))
    dst = os.path.expandvars(os.path.expanduser(destination))
    dest = shutil.move(src, dst)
    return f"Taşındı: {dest}"


def delete_path(path: str) -> str:
    """Geri dönüşüm kutusuna gönderir (kalıcı silmez)."""
    p = Path(os.path.expandvars(os.path.expanduser(path))).resolve()
    if not p.exists():
        return f"Bulunamadı: {p}"
    method = "DeleteDirectory" if p.is_dir() else "DeleteFile"
    proc = _ps("Add-Type -AssemblyName Microsoft.VisualBasic; "
               f"[Microsoft.VisualBasic.FileIO.FileSystem]::{method}({_ps_quote(str(p))}, 'OnlyErrorDialogs', 'SendToRecycleBin')")
    return f"Geri dönüşüm kutusuna gönderildi: {p}" if proc.returncode == 0 else f"Silinemedi: {proc.stderr.strip()[:300]}"


# --- masaüstü --------------------------------------------------------------

def screenshot() -> str:
    import pyautogui
    folder = settings.data_dir / "screens"
    folder.mkdir(exist_ok=True)
    path = folder / f"ekran-{dt.datetime.now():%Y%m%d-%H%M%S}.png"
    pyautogui.screenshot().save(path)
    return f"Ekran görüntüsü kaydedildi: {path}"


def type_text(text: str) -> str:
    import pyperclip
    import pyautogui
    prev = None
    try:
        prev = pyperclip.paste()
    except Exception:
        pass
    pyperclip.copy(text)  # Türkçe karakterler için yapıştırma
    pyautogui.hotkey("ctrl", "v")
    if prev is not None:
        time.sleep(0.05)
        try:
            pyperclip.copy(prev)
        except Exception:
            pass
    return "Metin yazıldı."


def press_keys(keys: str) -> str:
    import pyautogui
    parts = [k.strip().lower() for k in keys.split("+") if k.strip()]
    pyautogui.hotkey(*parts)
    return f"Basıldı: {'+'.join(parts)}"


def mouse_click(x: int, y: int, button: str = "left", clicks: int = 1) -> str:
    import pyautogui
    pyautogui.click(int(x), int(y), clicks=int(clicks), button=button)
    return f"Tıklandı: ({x}, {y})"


def set_volume(percent: int) -> str:
    from pycaw.pycaw import AudioUtilities
    level = max(0, min(int(percent), 100)) / 100
    AudioUtilities.GetSpeakers().EndpointVolume.SetMasterVolumeLevelScalar(level, None)
    return f"Ses seviyesi %{int(level * 100)}"


def media_key(action: str) -> str:
    import pyautogui
    keys = {"oynat": "playpause", "duraklat": "playpause", "sonraki": "nexttrack",
            "önceki": "prevtrack", "sessiz": "volumemute"}
    key = keys.get(action.lower(), action.lower())
    pyautogui.press(key)
    return f"Medya tuşu: {key}"


def list_windows() -> list[str]:
    import pygetwindow
    return [t for t in pygetwindow.getAllTitles() if t.strip()]


def focus_window(title: str) -> str:
    import pygetwindow
    wins = [w for w in pygetwindow.getAllWindows() if title.lower() in w.title.lower()]
    if not wins:
        return f"'{title}' içeren pencere yok."
    win = wins[0]
    if win.isMinimized:
        win.restore()
    win.activate()
    return f"Öne getirildi: {win.title}"


def clipboard(text: str | None = None) -> str:
    import pyperclip
    if text is None:
        return pyperclip.paste()
    pyperclip.copy(text)
    return "Panoya kopyalandı."


def system_info() -> dict[str, Any]:
    import psutil
    battery = psutil.sensors_battery()
    return {
        "cpu_yüzde": psutil.cpu_percent(interval=0.5),
        "ram_yüzde": psutil.virtual_memory().percent,
        "diskler": {p.device: psutil.disk_usage(p.mountpoint).percent for p in psutil.disk_partitions() if "cdrom" not in p.opts},
        "pil": None if battery is None else {"yüzde": battery.percent, "şarjda": battery.power_plugged},
    }


def get_datetime() -> str:
    gunler = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
    now = dt.datetime.now()
    return f"{now:%d.%m.%Y %H:%M}, {gunler[now.weekday()]}"


def lock_screen() -> str:
    import ctypes
    ctypes.windll.user32.LockWorkStation()
    return "Ekran kilitlendi."


# --- argümana bağlı riskler -------------------------------------------------

def _overwrite_risk(args: dict[str, Any]) -> set[str]:
    """Var olan dosyanın üzerine yazmak, eski içeriği siler."""
    p = Path(os.path.expandvars(os.path.expanduser(str(args.get("path", "")))))
    return {"delete"} if p.is_file() and not args.get("append") else set()


def _move_risk(args: dict[str, Any]) -> set[str]:
    dest = Path(os.path.expandvars(os.path.expanduser(str(args.get("destination", "")))))
    return {"delete"} if dest.is_file() else set()


def _active_window_risk(_args: dict[str, Any]) -> set[str]:
    """Ödeme sayfasında tıklama/tuş/yazma, ödemeyi tamamlayabilir."""
    import pygetwindow
    win = pygetwindow.getActiveWindow()
    title = win.title if win else ""
    return safety.classify_text(title) & {"payment"}


def register(reg: Registry) -> None:
    s, str_, int_ = schema, {"type": "string"}, {"type": "integer"}
    tools = [
        Tool("run_powershell", "Windows PowerShell komutu çalıştırır ve çıktısını döndürür. Sistem ayarları, süreçler, ağ, kurulum gibi her iş için kullan.",
             s({"command": str_, "timeout": int_}, ["command"]), run_powershell, scan_args=True),
        Tool("run_python", "Python kodu çalıştırır (geçici iş, hesaplama, veri işleme). print ile çıktı ver.",
             s({"code": str_, "timeout": int_}, ["code"]), run_python, scan_args=True),
        Tool("open_app", "Bir uygulamayı adıyla açar (Başlat menüsü kısayollarında arar). Örn: 'chrome', 'spotify', 'not defteri' için 'notepad'.",
             s({"name": str_}), open_app, scan_args=True, uses_input=True),
        Tool("open_url", "Varsayılan tarayıcıda bir web adresi açar. YouTube araması için https://www.youtube.com/results?search_query=... kullan.",
             s({"url": str_}), open_url, scan_args=True, uses_input=True),
        Tool("web_search", "İnternette arama yapar; başlık, adres ve özet döndürür.",
             s({"query": str_, "max_results": int_}, ["query"]), web_search),
        Tool("fetch_page", "Bir web sayfasının düz metnini getirir.", s({"url": str_}), fetch_page),
        Tool("list_dir", "Klasör içeriğini listeler.", s({"path": str_}), list_dir),
        Tool("read_file", "Metin dosyası okur.", s({"path": str_}), read_file),
        Tool("write_file", "Metin dosyası yazar veya sonuna ekler.",
             s({"path": str_, "content": str_, "append": {"type": "boolean"}}, ["path", "content"]), write_file,
             dynamic_risks=_overwrite_risk),
        Tool("move_path", "Dosya/klasör taşır veya yeniden adlandırır.", s({"source": str_, "destination": str_}), move_path,
             dynamic_risks=_move_risk),
        Tool("delete_path", "Dosya/klasörü geri dönüşüm kutusuna gönderir.", s({"path": str_}), delete_path, risks=frozenset({"delete"})),
        Tool("screenshot", "Ekran görüntüsü alıp dosyaya kaydeder.", s({}), screenshot),
        Tool("type_text", "Etkin pencereye metin yazar.", s({"text": str_}), type_text, scan_args=True,
             dynamic_risks=_active_window_risk, uses_input=True),
        Tool("press_keys", "Klavye kısayolu basar. Örn: 'ctrl+c', 'alt+tab', 'win+d', 'enter'.", s({"keys": str_}), press_keys,
             dynamic_risks=_active_window_risk, uses_input=True),
        Tool("mouse_click", "Ekranda koordinata tıklar.",
             s({"x": int_, "y": int_, "button": str_, "clicks": int_}, ["x", "y"]), mouse_click,
             dynamic_risks=_active_window_risk, uses_input=True),
        Tool("set_volume", "Sistem ses seviyesini yüzde olarak ayarlar.", s({"percent": int_}), set_volume),
        Tool("media_key", "Medya tuşu: oynat, duraklat, sonraki, önceki, sessiz.", s({"action": str_}), media_key),
        Tool("list_windows", "Açık pencerelerin başlıklarını listeler.", s({}), list_windows),
        Tool("focus_window", "Başlığında verilen metni içeren pencereyi öne getirir.", s({"title": str_}), focus_window, uses_input=True),
        Tool("clipboard", "Panoyu okur (text verilmezse) veya panoya yazar.", s({"text": str_}, []), clipboard),
        Tool("system_info", "CPU, RAM, disk ve pil durumunu verir.", s({}), system_info),
        Tool("get_datetime", "Şu anki tarih ve saati verir.", s({}), get_datetime),
        Tool("lock_screen", "Bilgisayarı kilitler.", s({}), lock_screen),
    ]
    for tool in tools:
        reg.add(tool)

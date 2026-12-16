"""Harici bağımlılık denetimi ve kurulum ekranı yöneticisi (EXE paketine gömülmez)."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from typing import Any, Callable
import winreg

import httpx

from zyros import downloads, prefs, language
from zyros.config import settings

log = logging.getLogger(__name__)

WEBVIEW2_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_BOOTSTRAPPER_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
VCREDIST_X64_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def is_webview2_installed() -> bool:
    """Sistemde Microsoft Edge WebView2 Runtime kurulu mu kontrol eder."""
    subkeys = (
        rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}",
        rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}",
    )
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for subkey in subkeys:
            try:
                with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
                    pv, _ = winreg.QueryValueEx(key, "pv")
                    if str(pv or "").strip():
                        return True
            except OSError:
                continue
    return False


def is_vcredist_installed() -> bool:
    """Visual C++ 2015-2022 Redistributable (x64) kurulu mu kontrol eder."""
    sys_dir = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32"
    if (sys_dir / "vcruntime140_1.dll").is_file():
        return True
    for subkey in (
        r"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64",
        r"SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x64",
    ):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_READ) as key:
                installed, _ = winreg.QueryValueEx(key, "Installed")
                if int(installed or 0) == 1:
                    return True
        except OSError:
            continue
    return False


def _run_winget_install(pkg_id: str) -> bool:
    try:
        proc = subprocess.run(
            [
                "winget",
                "install",
                "-e",
                "--id",
                pkg_id,
                "--accept-package-agreements",
                "--accept-source-agreements",
                "--silent",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            creationflags=NO_WINDOW,
        )
        return proc.returncode == 0
    except Exception:
        return False


def install_system_dep(
    dep_id: str,
    on_progress: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> str:
    """Resmi Microsoft yükleyicisini indirip sessizce kurar (gerekirse winget yedeğiyle)."""
    did = dep_id.strip().lower()
    if did == "webview2":
        label = "Microsoft Edge WebView2 Runtime"
        url = WEBVIEW2_BOOTSTRAPPER_URL
        fname = "MicrosoftEdgeWebView2Setup.exe"
        args = ["/silent", "/install"]
        winget_id = "Microsoft.EdgeWebView2Runtime"
        check_fn = is_webview2_installed
    elif did == "vcredist":
        label = "Visual C++ Redistributable (x64)"
        url = VCREDIST_X64_URL
        fname = "vc_redist.x64.exe"
        args = ["/install", "/passive", "/norestart"]
        winget_id = "Microsoft.VCRedist.2015+.x64"
        check_fn = is_vcredist_installed
    else:
        raise ValueError(f"Bilinmeyen sistem bağımlılığı: {dep_id}")

    if check_fn():
        if on_progress:
            on_progress(100, f"{label} zaten kurulu.")
        return f"{label} zaten kurulu."

    if on_progress:
        on_progress(5, f"{label} indiriliyor…")

    tmp_dir = Path(tempfile.mkdtemp(prefix="zyros-dep-"))
    installer_path = tmp_dir / fname
    part_path = tmp_dir / (fname + ".part")
    installed_via_winget = False
    try:
        try:
            timeout = httpx.Timeout(connect=15.0, read=120.0, write=30.0, pool=15.0)
            with httpx.Client(follow_redirects=True, timeout=timeout, headers={"User-Agent": "Zyros"}) as client:
                def on_bytes(done: int, total: int) -> None:
                    if not on_progress:
                        return
                    pct = 10 + int((done / total) * 55) if total > 0 else 35
                    on_progress(min(65, pct), f"{label} indiriliyor…")

                downloads._stream_to_part(
                    client, url, part_path,
                    on_bytes=on_bytes, cancel_event=cancel_event, allow_resume=False, expect_binary=True,
                )
            os.replace(part_path, installer_path)
            if on_progress:
                on_progress(75, f"{label} kuruluyor…")
            proc = subprocess.run(
                [str(installer_path), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                creationflags=NO_WINDOW,
            )
            if proc.returncode not in (0, 3010) and not check_fn():
                raise RuntimeError(f"Kurulum çıkış kodu {proc.returncode}")
        except Exception as exc:
            if cancel_event and cancel_event.is_set():
                raise
            log.warning("Doğrudan %s kurulumu başarısız (%s); winget deneniyor.", did, exc)
            if on_progress:
                on_progress(75, f"{label} winget ile kuruluyor…")
            installed_via_winget = _run_winget_install(winget_id)
            if not installed_via_winget and not check_fn():
                raise RuntimeError(f"{label} kurulamadı: {exc}") from exc
    finally:
        for p in (part_path, installer_path):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            tmp_dir.rmdir()
        except OSError:
            pass

    if not check_fn() and not installed_via_winget:
        raise RuntimeError(f"{label} doğrulaması başarısız.")
    if on_progress:
        on_progress(100, f"{label} kuruldu.")
    return f"{label} kuruldu."


def ensure_webview2_before_hud() -> bool:
    """HUD penceresi açılmadan önce WebView2 yoksa kullanıcıya sorup kurar."""
    if is_webview2_installed():
        return True
    try:
        import ctypes
        MB_YESNO = 0x04
        MB_ICONQUESTION = 0x20
        IDYES = 6
        ans = ctypes.windll.user32.MessageBoxW(
            0,
            "Zyros arayüzü için Microsoft Edge WebView2 Runtime gerekli ancak sistemde bulunamadı.\n\n"
            "Şimdi otomatik indirilip kurulsun mu?",
            "Zyros Kurulum",
            MB_YESNO | MB_ICONQUESTION,
        )
        if ans == IDYES:
            install_system_dep("webview2")
            return is_webview2_installed()
    except Exception:
        log.warning("WebView2 ön kurulumu tamamlanamadı.", exc_info=True)
    return is_webview2_installed()


def dependency_status() -> list[dict[str, Any]]:
    """Harici bağımlılıkların (sistem bileşenleri + AI/ses paketleri) durumunu döndürür."""
    from zyros.brain.local import current_llama_server, find_models
    from zyros.voice.speech import find_asr_models, find_piper_voices

    wv2 = is_webview2_installed()
    vcr = is_vcredist_installed()
    srv_ok = current_llama_server().is_file()
    models = find_models()
    asr_ok = bool(find_asr_models())
    tts_ok = any(Path(v["path"]).name.lower().startswith(language.ACTIVE + "_")
                 and Path(v["path"] + ".json").is_file() for v in find_piper_voices())

    items = [
        {
            "id": "webview2",
            "name": "Microsoft Edge WebView2 Runtime",
            "category": "Sistem · Zorunlu",
            "required": True,
            "installed": wv2,
            "size": "~150 MB",
            "description": "Zyros masaüstü arayüz penceresi için gerekli sistem bileşeni.",
            "action_kind": "system",
        },
        {
            "id": "vcredist",
            "name": "Visual C++ Redistributable (x64)",
            "category": "Sistem · Zorunlu",
            "required": True,
            "installed": vcr,
            "size": "~25 MB",
            "description": "Yerel konuşma tanıma ve yapay zekâ motorlarının çalışması için gerekli.",
            "action_kind": "system",
        },
        {
            "id": "llama_server",
            "name": "llama-server (llama.cpp)",
            "category": "Yerel Yapay Zekâ · İsteğe bağlı",
            "required": False,
            "installed": srv_ok,
            "size": "~390 MB",
            "description": "Yerel GGUF yapay zekâ modellerini çevrimdışı çalıştıran sunucu.",
            "action_kind": "llama_server",
        },
        {
            "id": "gemma4_e4b",
            "name": "Gemma 4 E4B + Görsel (GGUF)",
            "category": "Yerel Yapay Zekâ · İsteğe bağlı",
            "required": False,
            "installed": bool(models),
            "size": "~5.1 GB",
            "description": "Çevrimdışı sohbet ve ekran anlama modeli (Gemini anahtarı kullanacaksan gerekmez).",
            "action_kind": "local_model",
        },
        {
            "id": "whisper_small",
            "name": "Whisper Small (Türkçe Ses Tanıma)",
            "category": "Ses · Önerilen",
            "required": False,
            "installed": asr_ok,
            "size": "~490 MB",
            "description": "Mikrofonundan Türkçe sesli komutları yerel olarak algılar.",
            "action_kind": "asr",
        },
        {
            "id": "fahrettin",
            "name": "Piper Fahrettin (Türkçe Seslendirme)",
            "category": "Ses · Önerilen",
            "required": False,
            "installed": tts_ok,
            "size": "~63 MB",
            "description": "Zyros'un yanıtlarını çevrimdışı Türkçe sesle okur.",
            "action_kind": "tts",
        },
    ]
    if language.ENGLISH:
        labels = {
            "webview2": ("System · Required", "Displays the desktop interface."),
            "vcredist": ("System · Required", "Required by the local speech and inference engines."),
            "llama_server": ("Local AI · Optional", "Runs GGUF models offline."),
            "gemma4_e4b": ("Local AI · Optional", "Local chat and vision. Skip if using Gemini."),
            "whisper_small": ("Speech · Recommended", "Recognizes voice commands on this device."),
            "lessac": ("Speech · Recommended", "Reads replies aloud in English on this device."),
        }
        for item in items:
            if item["id"] == "fahrettin":
                item.update(id="lessac", name="Piper Lessac (English)")
            elif item["id"] == "gemma4_e4b":
                item["name"] = "Gemma 4 E4B + Vision (GGUF)"
            elif item["id"] == "whisper_small":
                item["name"] = "Whisper Small (multilingual)"
            item["category"], item["description"] = labels[item["id"]]
    return items


def needs_setup(deps: list[dict[str, Any]] | None = None) -> bool:
    """İlk açılışta veya eksik zorunlu/temel bileşen varsa kurulum ekranını önerir."""
    if prefs.load().get("setup_completed"):
        return False
    items = deps if deps is not None else dependency_status()
    by_id = {d["id"]: bool(d.get("installed")) for d in items}
    if any(d.get("required") and not d.get("installed") for d in items):
        return True
    has_gemini = False
    try:
        from zyros.brain.gemini import has_key
        has_gemini = has_key()
    except Exception:
        has_gemini = bool(os.environ.get("GEMINI_API_KEY", "").strip())
    has_brain = has_gemini or (by_id.get("llama_server", False) and by_id.get("gemma4_e4b", False))
    if not has_brain or not by_id.get("whisper_small", False) or not by_id.get("lessac" if language.ENGLISH else "fahrettin", False):
        return True
    return False

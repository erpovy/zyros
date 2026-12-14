"""Zyros'u başlatır.

  python -m zyros          HUD penceresi + ses
  python -m zyros --text   yalnız terminal, yazılı sohbet (ses/arayüz yok)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from zyros.config import BUNDLE_DIR, IS_FROZEN, settings
from zyros.version import __version__

LEVEL_INTERVAL = 1 / 15   # mikrofon/ses seviyesi HUD'a en fazla 15 kez/sn gider


def setup_logging() -> None:
    handlers: list[logging.Handler] = [logging.FileHandler(settings.data_dir / "zyros.log", encoding="utf-8")]
    if sys.stderr:  # pythonw ile konsol yok
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
    for noisy in ("httpx", "httpcore", "anthropic", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def run_text() -> None:
    from zyros.app import Zyros

    def ui(event: str, data: dict[str, Any]) -> None:
        if event == "reply":
            print(f"\nZYROS: {data['text']}\n")
        elif event == "tool":
            print(f"  ▸ {data['name']} {json.dumps(data['args'], ensure_ascii=False)[:160]}")
        elif event == "brain":
            print(f"[beyin: {data['label']}]")

    zyros = Zyros(ui, voice=False)
    zyros.confirm = lambda q: input(f"\n⚠ {q} (evet/hayır): ").strip().lower() in ("e", "evet")  # type: ignore[method-assign]
    zyros.boot()
    try:
        while True:
            text = input("SEN: ").strip()
            if text.lower() in ("çık", "exit", "quit"):
                break
            if text:
                if zyros.is_reset(text):
                    if zyros.brain:
                        zyros.brain.reset()
                    zyros.say("Yeni bir sayfa açtım.")
                    continue
                zyros.busy.acquire()  # _run kilidi kendisi bırakır; terminalde eşzamanlı çalıştırılır
                zyros._run(text)
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        zyros.shutdown()


class HudApi:
    """HUD'daki JavaScript'in çağırdığı yöntemler (pywebview js_api)."""

    def __init__(self) -> None:
        self._zyros = None
        self._window = None

    def send_text(self, text: str) -> None:
        if self._zyros and self._zyros.brain:
            self._zyros.submit(str(text)[:4000])

    def cancel_queued(self, index: int = -1) -> list[str]:
        return self._zyros.cancel_queued(int(index)) if self._zyros else []

    def cancel_task(self) -> bool:
        return self._zyros.cancel_task(clear_queue=False) if self._zyros else False

    def confirm(self, approved: bool) -> None:
        if self._zyros:
            self._zyros.answer_confirmation(bool(approved))

    def brain_info(self) -> dict[str, Any]:
        if not self._zyros:
            return {"choice": "", "gemini_key": False}
        return self._zyros.brain_info()

    def set_brain(self, choice: str, api_key: str = "", local_model: str = "") -> str:
        if not self._zyros:
            return "Zyros henüz hazır değil."
        return self._zyros.set_brain(str(choice), str(api_key or "")[:512], str(local_model or "")[:1024])

    def set_tts(self, engine: str, voice_path: str = "") -> str:
        if not self._zyros:
            return "Zyros henüz hazır değil."
        return self._zyros.set_tts(str(engine or "piper"), str(voice_path or "")[:1024])

    def download_piper_voice(self, voice_id: str = "fettah") -> dict[str, Any]:
        if not self._zyros:
            return {"ok": False, "message": "Zyros henüz hazır değil."}
        return self._zyros.download_piper_voice(str(voice_id or "fettah")[:40])

    def download_llama_server(self) -> dict[str, Any]:
        if not self._zyros:
            return {"ok": False, "message": "Zyros henüz hazır değil."}
        return self._zyros.download_llama_server()

    def download_local_model(self, model_id: str = "gemma4_e4b") -> dict[str, Any]:
        if not self._zyros:
            return {"ok": False, "message": "Zyros henüz hazır değil."}
        return self._zyros.download_local_model(str(model_id or "gemma4_e4b")[:40])

    def download_asr_model(self, model_id: str = "whisper_small") -> dict[str, Any]:
        if not self._zyros:
            return {"ok": False, "message": "Zyros henüz hazır değil."}
        return self._zyros.download_asr_model(str(model_id or "whisper_small")[:40])

    def cancel_asset_download(self) -> bool:
        return self._zyros.cancel_asset_download() if self._zyros else False

    def set_asr(
        self,
        model_dir: str = "",
        mic_device: str = "",
        pause_on_media: bool | None = None,
        smart_vad: bool | None = None,
    ) -> str:
        if not self._zyros:
            return "Zyros henüz hazır değil."
        return self._zyros.set_asr(
            str(model_dir or "")[:1024],
            str(mic_device or "")[:256],
            pause_on_media=None if pause_on_media is None else bool(pause_on_media),
            smart_vad=None if smart_vad is None else bool(smart_vad),
        )

    def set_system_prefs(self, minimize_to_tray: bool, autostart: bool) -> str:
        if not self._zyros:
            return "Zyros henüz hazır değil."
        return self._zyros.set_system_prefs(bool(minimize_to_tray), bool(autostart))

    def open_external(self, url: str) -> bool:
        """İndirme/dokümantasyon bağlantılarını yalnızca https:// olarak varsayılan tarayıcıda açar."""
        raw = str(url or "").strip()
        if not raw.startswith("https://"):
            return False
        try:
            return bool(webbrowser.open(raw))
        except Exception:
            return False

    def pick_model(self) -> str:
        """Windows dosya seçme penceresiyle bir .gguf model seçtirir."""
        import webview
        if not self._window:
            return ""
        picked = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=("GGUF modelleri (*.gguf)",))
        return picked[0] if picked else ""

    def set_mic_paused(self, paused: bool) -> None:
        if self._zyros:
            self._zyros.set_mic_paused(bool(paused))

    def stop_speaking(self) -> None:
        if self._zyros and self._zyros.speaker:
            self._zyros.speaker.stop()

    def wake(self) -> None:
        if self._zyros:
            self._zyros.wake()

    def set_tts_muted(self, muted: bool) -> None:
        if self._zyros:
            self._zyros.set_tts_muted(bool(muted))

    def set_on_top(self, enabled: bool) -> bool:
        if not self._window:
            return False
        try:
            self._window.on_top = bool(enabled)
            return bool(self._window.on_top)
        except Exception:
            return False

    def memory_list(self) -> list[dict[str, Any]]:
        return self._zyros.memory_list() if self._zyros else []

    def memory_add(self, text: str) -> list[dict[str, Any]]:
        return self._zyros.memory_add(str(text)[:500]) if self._zyros else []

    def memory_delete(self, fact_id: int) -> list[dict[str, Any]]:
        return self._zyros.memory_delete(int(fact_id)) if self._zyros else []

    def skills_list(self) -> list[dict[str, Any]]:
        return self._zyros.skills_list() if self._zyros else []

    def skills_disabled(self) -> list[dict[str, Any]]:
        return self._zyros.skills_disabled() if self._zyros else []

    def skill_code(self, name: str) -> str:
        return self._zyros.skill_code(str(name)[:80]) if self._zyros else ""

    def skill_delete(self, name: str) -> list[dict[str, Any]]:
        return self._zyros.skill_delete(str(name)[:80]) if self._zyros else []

    def skill_enable(self, name: str) -> list[dict[str, Any]]:
        return self._zyros.skill_enable(str(name)[:80]) if self._zyros else []

    def history(self) -> list[dict[str, Any]]:
        return self._zyros.recent_messages(24) if self._zyros else []

    def set_mode(self, mode: str) -> str:
        return self._zyros.set_mode(str(mode)) if self._zyros else "approval"

    def create_shortcut(self) -> str:
        from zyros import tray
        return tray.create_desktop_shortcut()

    def dependency_status(self) -> list[dict[str, Any]]:
        if self._zyros:
            return self._zyros.dependency_status()
        from zyros import setup_deps
        return setup_deps.dependency_status()

    def install_dependency(self, dep_id: str) -> dict[str, Any]:
        if not self._zyros:
            return {"ok": False, "message": "Zyros henüz hazır değil."}
        return self._zyros.install_dependency(str(dep_id or "")[:64])

    def complete_setup(self) -> dict[str, Any]:
        if not self._zyros:
            return {"ok": False}
        return self._zyros.complete_setup()

    def check_updates(self) -> dict[str, Any]:
        if self._zyros:
            return self._zyros.check_updates()
        from zyros import updater
        return updater.check_for_update()

    def install_update(self) -> dict[str, Any]:
        if not self._zyros:
            return {"ok": False, "message": "Zyros henüz hazır değil."}
        res = self._zyros.install_update()
        if res.get("ok") and res.get("restart") and getattr(self, "_quit_cb", None):
            threading.Timer(0.6, self._quit_cb).start()
        return res


def run_hud(voice: bool, force_setup: bool = False) -> None:
    import webview
    from zyros import setup_deps
    from zyros.app import Zyros, saved_minimize_to_tray
    from zyros.tray import TrayController

    setup_deps.ensure_webview2_before_hud()

    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Artovy.Zyros.Assistant")
    except Exception:
        pass

    hud_dir = (BUNDLE_DIR / "zyros" / "hud") if IS_FROZEN else (Path(__file__).parent / "hud")
    if not (hud_dir / "index.html").is_file():
        hud_dir = Path(__file__).parent / "hud"

    api = HudApi()
    window = webview.create_window(settings.name, str(hud_dir / "index.html"), js_api=api,
                                   width=1320, height=820, min_size=(760, 560), background_color="#070709")
    api._window = window
    last_level = {"mic": 0.0, "voice": 0.0}
    closing = threading.Event()
    force_quit = threading.Event()
    ui_lock = threading.Lock()

    def ui(event: str, data: dict[str, Any]) -> None:
        with ui_lock:
            if closing.is_set():
                return
            if event in last_level:
                now = time.monotonic()
                if now - last_level[event] < LEVEL_INTERVAL:
                    return
                last_level[event] = now
            try:
                window.evaluate_js(f"window.zyros && window.zyros.on({json.dumps(event)}, {json.dumps(data, ensure_ascii=False, default=str)})")
            except Exception:
                logging.getLogger(__name__).debug("HUD olayı gönderilemedi: %s", event)

    def show_window() -> None:
        try:
            window.show()
            window.restore()
        except Exception:
            logging.getLogger(__name__).debug("Pencere gösterilemedi", exc_info=True)

    tray_ctrl: TrayController | None = None

    def teardown() -> None:
        with ui_lock:
            if not closing.is_set():
                closing.set()
                logging.getLogger("pywebview").setLevel(logging.CRITICAL)
        if tray_ctrl:
            tray_ctrl.stop()
        if api._zyros:
            api._zyros.shutdown()

    def quit_app() -> None:
        force_quit.set()
        teardown()
        try:
            window.destroy()
        except Exception:
            pass

    api._quit_cb = quit_app

    tray_ctrl = TrayController(
        settings.name,
        on_show=show_window,
        on_wake=lambda: api._zyros.wake() if api._zyros else None,
        on_toggle_mic=lambda: api._zyros.set_mic_paused(not api._zyros.mic_paused) if api._zyros else None,
        on_quit=quit_app,
    )

    def on_closing():
        if not force_quit.is_set() and saved_minimize_to_tray() and tray_ctrl.active:
            try:
                window.hide()
                return False
            except Exception:
                pass
        teardown()
        return True

    def start() -> None:
        threading.Thread(target=tray_ctrl.start, name="tray-init", daemon=True).start()
        zyros = Zyros(ui, voice=voice, force_setup=force_setup)
        api._zyros = zyros
        try:
            zyros.boot()
        except Exception as exc:
            logging.getLogger(__name__).exception("Başlatma hatası")
            ui("boot_progress", {"value": 100, "label": "başlatma hatası", "detail": str(exc), "error": True})
            ui("state", {"state": "confirm", "text": f"Başlatılamadı: {exc}"})

    window.events.closing += on_closing
    window.events.closed += teardown
    window.events.loaded += lambda: threading.Thread(target=start, name="boot", daemon=True).start()
    ico_path = hud_dir / "zyros.ico"
    webview.start(icon=str(ico_path) if ico_path.is_file() else None)
    teardown()


def _exec_python_stdin() -> None:
    code = sys.stdin.read()
    exec(compile(code, "<zyros-exec>", "exec"), {"__name__": "__main__"})


def main() -> None:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if len(sys.argv) >= 4 and sys.argv[1] == "--run-skill":
        from zyros import skill_runner
        sys.argv = [sys.argv[0], sys.argv[2], sys.argv[3]]
        skill_runner.main()
        return
    if len(sys.argv) >= 2 and sys.argv[1] == "--exec-python":
        _exec_python_stdin()
        return
    if "--version" in sys.argv:
        print(f"Zyros {__version__}")
        return
    if "--check-deps" in sys.argv:
        from zyros import setup_deps
        print(json.dumps(setup_deps.dependency_status(), ensure_ascii=False, indent=2))
        return

    parser = argparse.ArgumentParser(prog="zyros")
    parser.add_argument("--text", action="store_true", help="terminalde yazılı sohbet")
    parser.add_argument("--no-voice", action="store_true", help="arayüz açılır, mikrofon/ses kapalı")
    parser.add_argument("--setup", action="store_true", help="bağımlılık kurulum ekranını aç")
    args = parser.parse_args()
    setup_logging()
    from zyros.vision import ensure_dpi_aware
    ensure_dpi_aware()
    if args.text:
        run_text()
    else:
        run_hud(voice=not args.no_voice, force_setup=args.setup)


if __name__ == "__main__":
    main()

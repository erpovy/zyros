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
from pathlib import Path
from typing import Any

from zyros.config import settings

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

    def confirm(self, approved: bool) -> None:
        if self._zyros:
            self._zyros.answer_confirmation(bool(approved))

    def brain_info(self) -> dict[str, Any]:
        if not (self._zyros and self._zyros.brain):
            return {"choice": "", "gemini_key": False}
        return self._zyros.brain_info()

    def set_brain(self, choice: str, api_key: str = "", local_model: str = "") -> str:
        if not (self._zyros and self._zyros.brain):
            return "Zyros henüz hazır değil."
        return self._zyros.set_brain(str(choice), str(api_key or "")[:512], str(local_model or "")[:1024])

    def set_tts(self, engine: str, voice_path: str = "") -> str:
        if not self._zyros:
            return "Zyros henüz hazır değil."
        return self._zyros.set_tts(str(engine or "piper"), str(voice_path or "")[:1024])

    def set_asr(self, model_dir: str = "", mic_device: str = "") -> str:
        if not self._zyros:
            return "Zyros henüz hazır değil."
        return self._zyros.set_asr(str(model_dir or "")[:1024], str(mic_device or "")[:256])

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

    def skill_code(self, name: str) -> str:
        return self._zyros.skill_code(str(name)[:80]) if self._zyros else ""

    def skill_delete(self, name: str) -> list[dict[str, Any]]:
        return self._zyros.skill_delete(str(name)[:80]) if self._zyros else []

    def history(self) -> list[dict[str, Any]]:
        return self._zyros.recent_messages(24) if self._zyros else []

    def set_mode(self, mode: str) -> str:
        return self._zyros.set_mode(str(mode)) if self._zyros else "approval"


def run_hud(voice: bool) -> None:
    import webview
    from zyros.app import Zyros

    api = HudApi()
    window = webview.create_window(settings.name, str(Path(__file__).parent / "hud" / "index.html"), js_api=api,
                                   width=1320, height=820, min_size=(760, 560), background_color="#070709")
    api._window = window
    last_level = {"mic": 0.0, "voice": 0.0}
    closing = threading.Event()

    def ui(event: str, data: dict[str, Any]) -> None:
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

    def on_closing() -> None:
        if not closing.is_set():
            closing.set()
            logging.getLogger("pywebview").setLevel(logging.CRITICAL)
        if api._zyros:
            api._zyros.shutdown()

    def start() -> None:
        zyros = Zyros(ui, voice=voice)
        api._zyros = zyros
        try:
            zyros.boot()
        except Exception as exc:
            logging.getLogger(__name__).exception("Başlatma hatası")
            ui("boot_progress", {"value": 100, "label": "başlatma hatası", "detail": str(exc), "error": True})
            ui("state", {"state": "confirm", "text": f"Başlatılamadı: {exc}"})

    window.events.closing += on_closing
    window.events.closed += on_closing
    window.events.loaded += lambda: threading.Thread(target=start, name="boot", daemon=True).start()
    webview.start()
    on_closing()


def main() -> None:
    parser = argparse.ArgumentParser(prog="zyros")
    parser.add_argument("--text", action="store_true", help="terminalde yazılı sohbet")
    parser.add_argument("--no-voice", action="store_true", help="arayüz açılır, mikrofon/ses kapalı")
    args = parser.parse_args()
    setup_logging()
    from zyros.vision import ensure_dpi_aware
    ensure_dpi_aware()
    if args.text:
        run_text()
    else:
        run_hud(voice=not args.no_voice)


if __name__ == "__main__":
    main()

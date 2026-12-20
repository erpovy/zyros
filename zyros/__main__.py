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


def _text_input(prompt: str) -> str:
    """Read piped UTF-8 even when the Windows console uses a legacy code page."""
    stream = sys.stdin
    if not hasattr(stream, "buffer") or stream.isatty():
        return input(prompt)
    print(prompt, end="", flush=True)
    raw = stream.buffer.readline()
    if not raw:
        raise EOFError
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        encoding = stream.encoding or "utf-8"
        if sys.platform == "win32" and encoding.lower() in {"utf-8", "utf8"}:
            encoding = "cp1254"
        return raw.decode(encoding, errors="replace")


def run_text() -> None:
    from zyros.app import Zyros

    def ui(event: str, data: dict[str, Any]) -> None:
        if event in {"reply", "reply_sentence"}:
            print(f"\nZYROS: {data['text']}\n")
        elif event == "tool":
            print(f"  ▸ {data['name']} {json.dumps(data['args'], ensure_ascii=False)[:160]}")
        elif event == "brain":
            print(f"[beyin: {data['label']}]")

    zyros = Zyros(ui, voice=False)
    zyros.confirm = lambda q: _text_input(f"\n⚠ {q} (evet/hayır): ").strip().lower() in ("e", "evet")  # type: ignore[method-assign]
    zyros.boot()
    try:
        while True:
            text = _text_input("SEN: ").strip()
            if text.lower() in ("çık", "exit", "quit"):
                break
            if text:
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
        self._ui_cb = None
        self._compact = False
        self._normal_size = (1320, 820)
        self._pinned_before_compact = False

    def interface_language(self, choice=None):
        from zyros import language, prefs
        if choice is not None:
            return language.save(choice)
        return {"active": language.ACTIVE, "choice": prefs.load().get("language", "auto")}

    def send_text(self, text: str, attachments: list[dict[str, Any]] | None = None) -> None:
        if self._zyros and self._zyros.brain:
            self._zyros.submit(str(text)[:4000], attachments=attachments)

    def cancel_queued(self, index: int = -1) -> list[str]:
        return self._zyros.cancel_queued(int(index)) if self._zyros else []

    def cancel_task(self) -> bool:
        return self._zyros.cancel_task(clear_queue=False) if self._zyros else False

    def task_action(self, action, task_id="", event_id=0):
        return self._zyros.task_action(action, task_id, int(event_id))

    def studio_pick(self):
        picked = self.pick_attachments()
        return self._zyros.studio.select([f["path"] for f in picked]) if picked else None

    def studio_export(self, title, content):
        import webview
        chosen = self._window.create_file_dialog(webview.FileDialog.SAVE, save_filename="Zyros.docx",
                                                 file_types=("Word (*.docx)",))
        if not chosen:
            return None
        filename = chosen if isinstance(chosen, str) else chosen[0]
        return self._zyros.dispatch("Word raporu", [{"tool": "skill_word_belge", "args": {
            "action": "create", "destination": filename, "title": str(title)[:120], "text": str(content)[:60000]}}])

    def studio_action(self, action, payload=None):
        return self._zyros.studio.action(action, payload or {})

    def diagnostics(self):
        """Yalnızca yerel ölçümler. Günlük, dosya yolu veya görev metni aktarılmaz."""
        import shutil
        import psutil
        from zyros import updater

        process = psutil.Process()
        counts = {}
        for row in self._zyros.task_action("list"):
            state = row["status"]
            counts[state] = counts.get(state, 0) + 1
        return {
            "startup": self._zyros.startup.snapshot(),
            "voice": self._zyros.voice_diagnostics(),
            "version": __version__, "packaged": IS_FROZEN, "tasks": counts,
            "memory_mb": round(process.memory_info().rss / 2**20),
            "ram_percent": psutil.virtual_memory().percent,
            "free_gb": round(shutil.disk_usage(settings.data_dir).free / 2**30, 1),
            "rollback": updater.rollback_info()["message"],
        }

    def permissions_view(self):
        return self._zyros.permissions.view(self._zyros.registry)

    def permission_set(self, key, mode):
        return self._zyros.permissions.set(self._zyros.registry, key, mode)

    def pick_folder(self):
        import webview
        selected = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        return str(selected[0]) if selected else ""

    def knowledge_status(self):
        return self._zyros.knowledge.status()

    def knowledge_add(self):
        folder = self.pick_folder()
        return self._zyros.knowledge.add_folder(folder) if folder else {"cancelled": True}

    def knowledge_remove(self, path):
        return self._zyros.knowledge.remove_folder(path)

    def knowledge_reindex(self):
        return self._zyros.knowledge.reindex()

    def knowledge_search(self, query):
        return self._zyros.knowledge.search(query)

    def automation_status(self):
        return self._zyros.automation.status()

    def automation_save(self, payload):
        return self._zyros.automation.save(payload)

    def automation_delete(self, rule_id):
        return self._zyros.automation.delete(rule_id)

    def automation_toggle(self, rule_id):
        return self._zyros.automation.toggle(rule_id)

    def automation_run(self, rule_id):
        return self._zyros.automation.run(rule_id)

    def automation_learning(self, enabled):
        return self._zyros.automation.set_learning(bool(enabled))

    def watcher_undo(self):
        return self._zyros.watchers.undo()

    def watcher_undo_count(self):
        return self._zyros.watchers.undo_count()

    def routing_action(self, action, payload=None):
        return self._zyros.routing.action(action, payload or {})

    def awareness_action(self, action, payload=None):
        hide = action == "select" and self._window is not None
        if hide:
            self._window.hide()
        try:
            return self._zyros.awareness.action(action, payload or {})
        finally:
            if hide:
                self._window.show()

    def mobile_action(self, action, payload=None):
        if action == "start" and isinstance(payload, dict):
            from zyros.browser_certificate import read_certificate
            return self._zyros.mobile.start_checked(
                payload.get("host"), lambda url: read_certificate(self._window, url)
            )
        return self._zyros.mobile.action(action, payload or {})

    def store_action(self, action, payload=None):
        if action == "pick":
            import webview
            picked = self._window.create_file_dialog(webview.FileDialog.OPEN,
                                                     file_types=("Zyros yetenek paketi (*.zip)",))
            if not picked:
                return {"cancelled": True}
            action, payload = "preview", {"path": str(picked[0])}
        return self._zyros.store.action(action, payload or {})

    def rollback_info(self):
        from zyros import updater
        return updater.rollback_info()

    def rollback_update(self):
        from zyros import updater
        z = self._zyros
        if not z or not getattr(self, "_quit_cb", None):
            return {"ok": False, "message": "Uygulama henüz hazır değil."}
        if not z._asset_dl_lock.acquire(blocking=False):
            return {"ok": False, "message": "Önce indirme işleminin bitmesini bekleyin."}
        try:
            with z._queue_lock:
                if z._restarting:
                    return {"ok": False, "message": "Zyros yeniden başlatılıyor."}
                if z.busy.locked() or z._queue:
                    return {"ok": False, "message": "Önce görevlerin bitmesini bekleyin."}
                message = updater.rollback_update()
                z._restarting = True
            threading.Timer(0.6, self._quit_cb).start()
            return {"ok": True, "message": message}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}
        finally:
            z._asset_dl_lock.release()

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
        barge_in: bool | None = None,
    ) -> str:
        if not self._zyros:
            return "Zyros henüz hazır değil."
        return self._zyros.set_asr(
            str(model_dir or "")[:1024],
            str(mic_device or "")[:256],
            pause_on_media=None if pause_on_media is None else bool(pause_on_media),
            smart_vad=None if smart_vad is None else bool(smart_vad),
            barge_in=None if barge_in is None else bool(barge_in),
        )

    def test_microphone(self, duration: float = 2.5, device_name: str = "", playback: bool = True) -> dict[str, Any]:
        if not self._zyros:
            return {"ok": False, "status": "error", "advice": "Zyros henüz hazır değil."}
        return self._zyros.test_microphone(duration=float(duration), device_name=str(device_name or "")[:256], playback=bool(playback))

    def set_system_prefs(self, minimize_to_tray: bool, autostart: bool, select_hotkey_enabled: bool | None = None) -> str:
        if not self._zyros:
            return "Zyros henüz hazır değil."
        return self._zyros.set_system_prefs(
            bool(minimize_to_tray),
            bool(autostart),
            select_hotkey_enabled=None if select_hotkey_enabled is None else bool(select_hotkey_enabled),
        )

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

    def pick_attachments(self) -> list[dict[str, Any]]:
        """Kullanıcının görsel veya belge eklemesi için çoklu dosya seçici açar."""
        import webview
        if not self._window:
            return []
        picked = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=True,
            file_types=(
                "Desteklenen dosyalar (*.png;*.jpg;*.jpeg;*.webp;*.pdf;*.docx;*.xlsx;*.pptx;*.txt;*.md;*.py;*.json;*.csv)",
                "Tüm dosyalar (*.*)",
            ),
        )
        if not picked:
            return []
        return [{"name": Path(p).name, "path": str(p)} for p in picked[:6]]

    def set_compact_mode(self, enabled: bool) -> bool:
        target = bool(enabled)
        win = self._window
        if win is not None:
            try:
                if target and not self._compact:
                    w = int(getattr(win, "width", 1320) or 1320)
                    h = int(getattr(win, "height", 820) or 820)
                    if w >= 500 and h >= 350:
                        self._normal_size = (w, h)
                    self._pinned_before_compact = bool(getattr(win, "on_top", False))
                    win.on_top = True
                    win.resize(350, 235)
                elif not target and self._compact:
                    nw, nh = self._normal_size
                    win.on_top = self._pinned_before_compact
                    win.resize(max(760, nw), max(560, nh))
            except Exception:
                pass
        self._compact = target
        if callable(self._ui_cb):
            self._ui_cb("compact_mode", {"compact": self._compact})
        return self._compact

    def toggle_compact_mode(self) -> bool:
        return self.set_compact_mode(not self._compact)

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

    def memory_list(self, category: str = "", query: str = "") -> list[dict[str, Any]]:
        return self._zyros.memory_list(category=str(category or "")[:32], query=str(query or "")[:200]) if self._zyros else []

    def memory_add(self, text: str, category: str = "", key: str = "") -> list[dict[str, Any]]:
        return self._zyros.memory_add(str(text)[:500], category=str(category or "")[:32], key=str(key or "")[:64]) if self._zyros else []

    def memory_delete(self, fact_id: int) -> list[dict[str, Any]]:
        return self._zyros.memory_delete(int(fact_id)) if self._zyros else []

    def sessions_list(self, query: str = "") -> list[dict[str, Any]]:
        return self._zyros.sessions_list(query=str(query or "")[:120]) if self._zyros else []

    def session_new(self, title: str = "") -> dict[str, Any]:
        return self._zyros.session_new(title=str(title or "")[:60]) if self._zyros else {}

    def session_switch(self, session_id: int) -> dict[str, Any]:
        return self._zyros.session_switch(int(session_id)) if self._zyros else {}

    def session_rename(self, session_id: int, title: str) -> list[dict[str, Any]]:
        return self._zyros.session_rename(int(session_id), str(title or "")[:60]) if self._zyros else []

    def session_delete(self, session_id: int) -> dict[str, Any]:
        return self._zyros.session_delete(int(session_id)) if self._zyros else {}

    def messages_search(self, query: str) -> list[dict[str, Any]]:
        return self._zyros.messages_search(str(query or "")[:120]) if self._zyros else []

    def watchers_list(self) -> list[dict[str, Any]]:
        return self._zyros.watchers_list() if self._zyros else []

    def watcher_add(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        return self._zyros.watcher_add(payload) if self._zyros else []

    def watcher_delete(self, rule_id: str) -> list[dict[str, Any]]:
        return self._zyros.watcher_delete(str(rule_id or "")[:32]) if self._zyros else []

    def watcher_toggle(self, rule_id: str) -> list[dict[str, Any]]:
        return self._zyros.watcher_toggle(str(rule_id or "")[:32]) if self._zyros else []

    def mcp_list(self) -> list[dict[str, Any]]:
        return self._zyros.mcp_list() if self._zyros else []

    def mcp_add(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._zyros.mcp_add(payload) if self._zyros else {"servers": []}

    def mcp_delete(self, name: str) -> list[dict[str, Any]]:
        return self._zyros.mcp_delete(str(name or "")[:64]) if self._zyros else []

    def mcp_toggle(self, name: str) -> list[dict[str, Any]]:
        return self._zyros.mcp_toggle(str(name or "")[:64]) if self._zyros else []

    def mcp_reload(self) -> list[dict[str, Any]]:
        return self._zyros.mcp_reload() if self._zyros else []

    def replace_last_selection(self, text: str) -> str:
        return self._zyros.replace_last_selection(str(text or "")[:12000]) if self._zyros else "Zyros hazır değil."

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
                                   width=1320, height=820, min_size=(310, 205), background_color="#070709")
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

    api._ui_cb = ui
    api._quit_cb = quit_app

    tray_ctrl = TrayController(
        settings.name,
        on_show=show_window,
        on_wake=lambda: api._zyros.wake() if api._zyros else None,
        on_toggle_mic=lambda: api._zyros.set_mic_paused(not api._zyros.mic_paused) if api._zyros else None,
        on_quit=quit_app,
        on_toggle_compact=api.toggle_compact_mode,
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
        zyros.show_hud_cb = show_window
        api._zyros = zyros
        try:
            zyros.boot()
        except Exception as exc:
            zyros.startup.finish(failed=True)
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

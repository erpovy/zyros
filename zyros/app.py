"""Zyros orkestratörü: ses, beyin, araçlar, hafıza, yetenekler ve HUD'u birbirine bağlar."""
from __future__ import annotations

import collections
import concurrent.futures
import datetime as dt
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from zyros import prefs, vault
from zyros.brain.base import TASK_CANCELLED_REPLY, Brain, FailedReply, UnconfiguredBrain
from zyros.config import settings
from zyros.inputlock import ESC_PRESSES, InputLock
from zyros.memory import Memory, memory_context
from zyros.permissions import Permissions, READ_ACTIONS
from zyros.tasks import Job, TaskCenter, failure, register_workflow, validate_steps
from zyros.skills import BUILTIN_SKILLS_DIR, SkillManager
from zyros.tools import system as system_tools
from zyros.tools.registry import Registry, Tool
from zyros.fastpath import try_fastpath
from zyros.version import __version__
from zyros.voice.ducking import AudioDucker, MediaMonitor
from zyros import language
from zyros.voice.wake import is_yes, normalize, split_wake

log = logging.getLogger(__name__)

AWAKE_SECONDS = 15          # uyandıktan / yanıttan sonra uyandırma kelimesiz dinleme süresi
MAX_QUEUE = 16
CONFIRM_TIMEOUT = 45
TELEMETRY_SECONDS = 2
REMINDER_POLL_SECONDS = 1.0
STOP_WORDS = {"stop", "cancel", "stop talking", "dur", "sus", "yeter", "kes", "tamam dur", "sessiz ol", "iptal et", "dur dur"}
RESET_PHRASES = ("yeni konusma", "konuyu degistir", "sifirla")
_PLAN_APPROVE_WORDS = {"evet", "tamam", "olur", "uygula", "basla", "devam", "onayla", "yap", "hadi", "onayliyorum"}
_PLAN_REJECT_WORDS = {"hayir", "iptal", "dur", "vazgec", "yapma", "olmaz", "istemiyorum"}

UiSink = Callable[[str, dict[str, Any]], None]
BRAINS = ("local", "gemini", "claude")
MODES = ("approval", "live", "plan")


def saved_minimize_to_tray() -> bool:
    return bool(prefs.load().get("minimize_to_tray", False))


def is_plan_approval(command: str) -> bool:
    """Kullanıcının sunulan planı onaylayıp uygulamak istediğini algılar."""
    ans = is_yes(command)
    if ans is True:
        return True
    if ans is False:
        return False
    words = normalize(command).split()
    if not words or len(words) > 5:
        return False
    word_set = set(words)
    if word_set & _PLAN_REJECT_WORDS:
        return False
    return bool(word_set & _PLAN_APPROVE_WORDS)


def _is_mutating_call(tool: Tool, args: dict[str, Any]) -> bool:
    if tool.name == "clipboard":
        return bool(args.get("text"))
    act = (str(args.get("action") or "")).strip().lower()
    if tool.name in READ_ACTIONS:
        return act not in READ_ACTIONS[tool.name]
    if tool.name == "skill_hatirlatici_kur":
        return (act or "set") not in ("list", "history")
    if tool.name == "skill_gunluk_not":
        return act not in ("read", "list_days", "pending", "search", "summary", "tags")
    if tool.name == "skill_indirilenler_duzenle":
        return not bool(args.get("dry_run")) and act != "report"
    if tool.name == "skill_bluetooth_wifi":
        return (act or "status") not in ("status", "scan", "profiles", "bt_devices")
    if tool.name == "skill_ekran_parlaklik":
        return any(args.get(k) is not None for k in ("brightness", "delta", "theme", "preset")) or bool(args.get("night_light"))
    if tool.name == "skill_youtube_play":
        return not bool(args.get("list_only")) and act not in ("search", "info", "transcript")
    if tool.name == "skill_spotify_play":
        return (act or "play") != "now_playing"
    if tool.name == "skill_uygulama_yonet":
        return (act or "list") not in ("list", "find", "port", "ports", "tree", "installed", "services")
    if tool.name == "skill_pomodoro_odak":
        return (act or "start") not in ("status", "stats", "history")
    if tool.name == "skill_arsiv_islem":
        return act not in ("list", "verify", "read")
    if tool.name == "skill_pano_gecmisi":
        if act == "transform" and str(args.get("op") or "").strip().lower() == "word_count":
            return False
        return (act or "list") not in ("list", "search", "stats")
    if tool.name == "skill_guc_ve_zamanlayici":
        if act in ("battery", "uptime"):
            return False
        if act == "power_plan" and not str(args.get("plan") or "").strip():
            return False
        return True
    if tool.name == "skill_pencere_duzeni":
        return str(args.get("layout") or "").strip().lower() != "list"
    if tool.name == "skill_gorsel_islem":
        return act not in ("info", "color_palette")
    if tool.name == "skill_ses_ve_cihaz":
        a = act or "apps"
        if a in ("apps", "devices"):
            return False
        if a in ("master", "mic") and args.get("volume") is None and args.get("delta") is None and args.get("mute") is None:
            return False
        return True
    if tool.name == "skill_ekran_kayit_ocr":
        return act not in ("ocr_image", "ocr_clipboard", "pixel_color")
    if tool.name == "skill_veri_donusturucu":
        return bool(str(args.get("output_path") or "").strip())
    if tool.name == "skill_haber_rss_ozet":
        return (act or "headlines") in ("subscribe", "unsubscribe")
    if tool.name == "skill_takvim_etkinlik":
        return (act or "upcoming") not in ("today", "week", "upcoming", "search", "holidays", "countdown")
    if tool.name == "skill_gunluk_brifing_rutin":
        return (act or "briefing") not in ("briefing", "list_routines")
    if tool.name == "skill_kod_proje_araci":
        return (act or "analyze") in ("save_snippet", "delete_snippet")
    if tool.name == "skill_qr_kod":
        return (act or "create") == "ascii" and False or (act or "create") != "ascii"
    if tool.name in ("manage_watchers", "manage_mcp", "manage_automations"):
        return (act or "list") != "list"
    return bool(tool.mutating or tool.uses_input or tool.risks)


def saved_mode() -> str:
    """HUD'da seçilen çalışma modu (varsayılan: approval)."""
    mode = prefs.load().get("mode")
    return mode if mode in MODES else "approval"


def saved_brain() -> str:
    """HUD'da seçilen beyin; seçim yoksa ayarlardaki (varsayılan: local)."""
    choice = prefs.load().get("brain")
    return choice if choice in BRAINS else settings.brain


def save_brain(choice: str) -> None:
    prefs.save(brain=choice)


def build_brain(registry: Registry, memory: Memory, confirm, choice: str) -> Brain:
    if choice == "claude":
        from zyros.brain.claude import ClaudeBrain
        return ClaudeBrain(registry, memory.prompt_block, confirm)
    if choice == "gemini":
        from zyros.brain.gemini import GeminiBrain
        return GeminiBrain(registry, memory.prompt_block, confirm)
    from zyros.brain.local import LocalBrain
    return LocalBrain(registry, memory.prompt_block, confirm)


class StartupTimings:
    """Elapsed time between startup milestones for this process only."""

    def __init__(self):
        self._lock = threading.Lock()
        self._marks = [("initialization", time.monotonic())]
        self._end = None
        self._status = "running"

    def mark(self, stage: str):
        with self._lock:
            if self._end is None:
                self._marks.append((stage, time.monotonic()))

    def finish(self, *, failed=False):
        with self._lock:
            if self._end is None:
                self._end = time.monotonic()
                self._status = "failed" if failed else "ready"

    def snapshot(self):
        with self._lock:
            end = time.monotonic() if self._end is None else self._end
            marks = self._marks + [("", end)]
            stages = [{"stage": name, "ms": round((stop - start) * 1000)}
                      for (name, start), (_, stop) in zip(marks, marks[1:])]
            return {"status": self._status, "total_ms": round((end - marks[0][1]) * 1000),
                    "stages": stages}


class Zyros:
    def __init__(self, ui: UiSink, voice: bool = True, force_setup: bool = False) -> None:
        self.startup = StartupTimings()
        self.ui = ui
        self.voice_enabled = voice
        self.force_setup = bool(force_setup)
        self._pending_update: dict[str, Any] | None = None
        self._restarting = False
        self.registry = Registry()
        self.memory = Memory(settings.db_path)
        self.speaker = None
        self.listener = None
        self.brain: Brain | None = None
        self.brain_choice = ""
        self.awake_until = 0.0
        self.busy = threading.Lock()
        self._queue_lock = threading.Lock()
        self._tts_dl_lock = threading.Lock()
        self._asset_dl_lock = threading.Lock()
        self._asset_dl_cancel = threading.Event()
        self._queue: collections.deque[Job] = collections.deque(maxlen=MAX_QUEUE)
        self._active_job: Job | None = None
        self._confirm_event = threading.Event()
        self._confirm_result = False
        self._confirm_pending = False
        self._state = "booting"
        self.mic_paused = False
        self._last_spoken_reply = None
        self.tts_muted = False
        self.pause_on_media = bool(prefs.load().get("pause_on_media", True))
        self.smart_vad = bool(prefs.load().get("smart_vad", True))
        self.barge_in = bool(prefs.load().get("barge_in", False))
        self.select_hotkey_enabled = bool(prefs.load().get("select_hotkey_enabled", True))
        self.media_monitor: MediaMonitor | None = None
        self.mode = saved_mode()
        self.skills: SkillManager | None = None
        self._stopped = threading.Event()
        self._task_cancel = threading.Event()
        self._plan_pending = False
        self._plan_approved = False
        self._hotkey = None
        self._select_hotkey = None
        self._last_selection: dict[str, Any] = {}
        self.show_hud_cb: Callable[[], None] | None = None
        self.ducker = AudioDucker()
        self._ducked_state = False
        self.input_lock = InputLock(self._on_lock_change)
        self.registry.on_input = self.input_lock.acquire
        self.registry.policy_check = self._policy_check
        from zyros.mcp_client import McpManager
        from zyros.watchers import WatcherManager
        from zyros.automation import AutomationManager
        from zyros.context_assist import ContextAssist
        from zyros.knowledge import KnowledgeBase
        from zyros.mobile import MobileBridge
        from zyros.routing import RoutingManager
        self.watchers = WatcherManager(settings.data_dir, on_trigger=self._on_watcher_trigger)
        self.mcp = McpManager(settings.data_dir, self.registry)
        self.center = TaskCenter(settings.data_dir)
        from zyros.studio import Studio
        self.studio = Studio(self)
        self.permissions = Permissions(settings.data_dir)
        self.routing = RoutingManager(settings.data_dir)
        self.knowledge = KnowledgeBase(settings.data_dir)
        self.awareness = ContextAssist(settings.data_dir, self._on_watcher_trigger, lambda q: self.confirm(q))
        self.automation = AutomationManager(settings.data_dir, self.dispatch, self._on_watcher_trigger,
                                            watchers=self.watchers)
        self.memory.workflow_context = lambda sid: self.center.project_summary(sid, self.automation.learning_enabled)
        self.mobile = MobileBridge(settings.data_dir, self.submit, self.center.status)
        self.registry.before_tool = self._before_tool
        self.registry.after_tool = self._record_tool
        self.registry.cancelled = lambda: bool(self.center.current and self._task_cancel.is_set())

    # --- başlatma --------------------------------------------------------

    def _boot_step(self, value: int, label: str, detail: str = "", ceil: int | None = None) -> None:
        payload: dict[str, Any] = {"value": int(value), "label": label, "detail": detail}
        if ceil is not None:
            payload["ceil"] = int(ceil)
        self.ui("boot_progress", payload)

    def boot(self) -> None:
        self.startup.mark("tools")
        self._boot_step(6, "sistemler başlatılıyor", "Araçlar ve hafıza kaydediliyor", ceil=18)
        self.state("booting", "Sistemler başlatılıyor")
        from zyros import office, web
        web.register(self.registry, self._task_cancel)
        system_tools.register(self.registry)
        office.register(self.registry, self._task_cancel)
        self._register_vision()
        self._register_selection_tool()
        self.memory.register(self.registry)
        self.watchers.register(self.registry)
        self.mcp.register(self.registry)
        self.knowledge.register(self.registry)
        self.awareness.register(self.registry)
        self.automation.register(self.registry)
        register_workflow(self.registry, self.dispatch,
                          lambda job_id="": self.center.workflow_status(self.memory.current_session_id, job_id), center=self.center)
        skills = SkillManager(settings.skills_dir, self.registry, self.confirm, builtin_root=BUILTIN_SKILLS_DIR)
        self.skills = skills
        from zyros.store import SkillStore
        self.store = SkillStore(skills)
        skills.register_tools()
        learned = skills.load_all()
        self.ui("log", {"text": f"{len(self.registry.all())} araç hazır ({learned} öğrenilmiş yetenek)."})
        self._boot_step(22, "araçlar ve yetenekler hazır", f"{len(self.registry.all())} araç · {learned} yetenek", ceil=32)
        self.state("booting", "Modeller yükleniyor")
        self.startup.mark("model")
        self._boot_step(35, "model yükleniyor",
                        "Model ve ses motorları paralel hazırlanıyor…" if self.voice_enabled else "Yazılı mod", ceil=70)
        choice = saved_brain()

        def _load_brain():
            chosen = choice
            try:
                return build_brain(self.registry, self.memory, self.confirm, chosen), chosen, ""
            except Exception as exc:
                log.warning("Beyin başlatılamadı (%s): %s", chosen, exc)
                if chosen != "local":
                    try:
                        return build_brain(self.registry, self.memory, self.confirm, "local"), "local", f"{exc} Yerel modele geçiyorum."
                    except Exception as local_exc:
                        log.warning("Yerel yedek beyin de başlatılamadı: %s", local_exc)
                        return (
                            UnconfiguredBrain(self.registry, self.memory.prompt_block, self.confirm, str(local_exc)),
                            "local",
                            f"Model başlatılamadı ({local_exc}). Ayarlar'dan Gemini anahtarı gir veya yerel .gguf modeli seç.",
                        )
                return (
                    UnconfiguredBrain(self.registry, self.memory.prompt_block, self.confirm, str(exc)),
                    chosen,
                    f"Yerel model başlatılamadı ({exc}). Ayarlar'dan Gemini anahtarı gir veya yerel .gguf modeli seç.",
                )

        def _load_speaker():
            from zyros.voice.speech import Speaker
            try:
                return Speaker(), ""
            except Exception as exc:
                log.warning("Ses motoru yüklenemedi: %s", exc)
                return None, f"Ses motoru yüklenemedi ({exc}); yazılı modda devam ediliyor."

        def _load_listener():
            from zyros.voice.listener import Listener
            try:
                lst = Listener(
                    self.on_heard,
                    lambda v: self.ui("mic", {"level": v}),
                    self._is_listener_muted,
                    on_event=self._on_listener_event,
                    is_awake=self._is_awake_for_voice,
                    smart_vad=self.smart_vad,
                    is_tts_speaking=lambda: bool(self.speaker and self.speaker.speaking.is_set()),
                )
                return lst, ""
            except Exception as exc:
                log.warning("Konuşma tanıma yüklenemedi: %s", exc)
                return None, f"Konuşma tanıma yüklenemedi ({exc}); yazılı giriş aktif."

        with concurrent.futures.ThreadPoolExecutor(max_workers=3, thread_name_prefix="boot") as pool:
            brain_fut = pool.submit(_load_brain)
            spk_fut = pool.submit(_load_speaker) if self.voice_enabled else None
            lst_fut = pool.submit(_load_listener) if self.voice_enabled else None

            brain_obj, choice, brain_note = brain_fut.result()
            self.brain = brain_obj
            self.brain_choice = choice
            if brain_note:
                self.ui("log", {"text": brain_note})
            seed = getattr(self.brain, "seed_history", None)
            if seed:
                seed(self.memory.recent_log(12))
            if choice == "local" and not isinstance(self.brain, UnconfiguredBrain):
                model_path = getattr(self.brain, "model_path", None)
                if model_path and Path(model_path).is_file():
                    try:
                        from zyros.brain.local import _gpu_vram_gb
                        vram_gb = _gpu_vram_gb()
                        size_gb = Path(model_path).stat().st_size / (1024 ** 3)
                        if vram_gb and size_gb >= vram_gb * 0.80:
                            self.ui("log", {
                                "text": (
                                    f"Uyarı: {Path(model_path).stem} ({size_gb:.1f} GB) GPU belleğini ({vram_gb:.1f} GB) "
                                    "zorladığı için CPU'ya taşıp çok yavaş yanıt verebilir. Daha hızlı sesli sohbet için "
                                    "Ayarlar'dan gemma-4-E4B-it-Q4_K_M gibi daha küçük bir model seçebilirsin."
                                )
                            })
                    except Exception:
                        pass
                if getattr(self.brain, "mmproj", None) is None:
                    self.ui("log", {"text": "Bu yerel modelde görüntü projektörü (mmproj) yok; ekran okuma OCR/UIA ile çalışacak."})
            self.ui("brain", {
                "label": self.brain.label,
                "kind": choice,
                "configured": not isinstance(self.brain, UnconfiguredBrain),
            })
            self._boot_step(72, "beyin hazır", self.brain.label, ceil=74)

            if self.voice_enabled and spk_fut and lst_fut:
                self.startup.mark("speech")
                if not spk_fut.done():
                    self._boot_step(75, "ses motoru yükleniyor", "Konuşma sentezi hazırlanıyor…", ceil=82)
                spk_obj, spk_note = spk_fut.result()
                self.speaker = spk_obj
                if spk_obj:
                    self.ui("tts_label", {"label": spk_obj.label})
                else:
                    self.ui("tts_label", {"label": "Ses yok"})
                    if spk_note:
                        self.ui("log", {"text": spk_note})

                self.startup.mark("microphone")
                self._boot_step(84, "mikrofon hazırlanıyor", "Ses tanıma başlatılıyor…", ceil=94)
                lst_obj, lst_note = lst_fut.result()
                self.listener = lst_obj
                if lst_obj:
                    self.ui("asr_label", {"label": lst_obj.recognizer.label})
                    lst_obj.start()
                    mon = MediaMonitor(on_change=self._on_media_state)
                    self.media_monitor = mon
                    mon.start()
                else:
                    self.ui("asr_label", {"label": "ASR yok"})
                    if lst_note:
                        self.ui("log", {"text": lst_note})
                self._bind_hotkey()
                self._boot_step(95, "ses sistemleri hazır", lst_obj.recognizer.label if lst_obj else "Yazılı mod", ceil=98)

        self.startup.mark("interface")
        os.environ["ZYROS_REMINDER_DAEMON"] = "1"
        threading.Thread(target=self._idle_ticker, name="ticker", daemon=True).start()
        threading.Thread(target=self._telemetry_loop, name="telemetry", daemon=True).start()
        threading.Thread(target=self._reminder_loop, name="reminders", daemon=True).start()
        threading.Thread(target=self._watcher_loop, name="watchers", daemon=True).start()
        threading.Thread(target=self._automation_loop, name="automations", daemon=True).start()
        threading.Thread(target=self.mcp.reload_all, name="mcp-init", daemon=True).start()
        self._boot_step(98, "arayüz hazırlanıyor", "Geçmiş ve telemetri bağlanıyor")
        self.ui("setup", {
            "voice": self.voice_enabled,
            "wake_word": (settings.name if not settings.wake_words or
                          normalize(settings.name) == normalize(settings.wake_words[0]) else settings.wake_words[0]),
            "mic_ready": bool(getattr(self.listener, "active_mic", "")) and not getattr(self.listener, "mic_error", ""),
            "hotkey": settings.hotkey,
            "select_hotkey": settings.select_hotkey,
            "mode": self.mode,
            "version": __version__,
        })
        self.ui("mode", {"mode": self.mode})
        self.ui("tts_state", {"muted": self.tts_muted})
        self.ui("history", {"messages": self.recent_messages(24)})
        self.startup.finish()
        if isinstance(self.brain, UnconfiguredBrain):
            self._boot_step(100, "zyros hazır", "Ayarlar gerekli")
            self.state("idle", "Model yapılandırılmadı. Ayarlar'dan Gemini veya yerel model seçin.")
        else:
            self._boot_step(100, "zyros hazır", self.brain.label)
            self.state("idle", f"Hazır. '{settings.name}' diye seslen veya {settings.hotkey} kısayolunu kullan.")
            greeting = f"{settings.name} görev başında. Merhaba efendim."
            if self.speaker and not getattr(self, "tts_muted", False):
                threading.Thread(target=self.say, args=(greeting,), name="boot-greet", daemon=True).start()
            else:
                self.say(greeting)
        threading.Thread(target=self._bg_setup_and_update, name="setup-update-check", daemon=True).start()

    def _bg_setup_and_update(self) -> None:
        stopped = getattr(self, "_stopped", None)
        if self.force_setup or not prefs.load().get("setup_completed"):
            if stopped and stopped.wait(0.2):
                return
            try:
                from zyros import setup_deps
                deps = setup_deps.dependency_status()
                if not (stopped and stopped.is_set()) and (self.force_setup or setup_deps.needs_setup(deps)):
                    self.ui("open_setup", {"deps": deps, "first_run": True})
            except Exception:
                log.debug("Bağımlılık kontrolü atlandı", exc_info=True)
        if stopped and stopped.wait(1.3):
            return
        result = os.environ.pop("ZYROS_UPDATE_RESULT", "")
        if result in ("verified", "failed"):
            from zyros.version import __version__
            self.ui("update_result", {"verified": result == "verified", "version": __version__})
            # Aynı oturumda başarısız olan veya geri alınan sürümü tekrar önerme.
            return
        try:
            from zyros import updater
            info = updater.check_for_update()
            if stopped and stopped.is_set():
                return
            if info.get("available"):
                self._pending_update = info
                self.ui("update_available", info)
        except Exception:
            log.debug("Arka plan güncelleme denetimi başarısız", exc_info=True)

    def _is_awake_for_voice(self) -> bool:
        return bool(getattr(self, "_confirm_pending", False) or time.monotonic() < getattr(self, "awake_until", 0.0))

    def _is_media_paused_now(self) -> bool:
        mon = getattr(self, "media_monitor", None)
        return bool(getattr(self, "pause_on_media", True) and mon is not None and mon.is_playing())

    def voice_diagnostics(self) -> dict[str, str]:
        """Return status codes only. Device names and error details stay private."""
        missing = "disabled" if not self.voice_enabled else (
            "pending" if self.startup.snapshot()["status"] == "running" else "unavailable"
        )
        listener = self.listener
        if listener is None:
            mic = missing
        elif getattr(listener, "mic_error", None):
            mic = "error"
        elif self.mic_paused:
            mic = "paused"
        elif getattr(listener, "active_mic", None) == "" or self._is_listener_muted():
            mic = "waiting"
        else:
            mic = "loaded"
        speech = missing if self.speaker is None else ("muted" if self.tts_muted else "loaded")
        return {"microphone": mic, "speech": speech}

    def _is_listener_muted(self) -> bool:
        if self.mic_paused:
            return True
        spk = getattr(self, "speaker", None)
        if spk and spk.speaking.is_set() and not getattr(self, "barge_in", False):
            return True
        if self._is_media_paused_now() and not self._is_awake_for_voice():
            return True
        return False

    def _emit_mic_state(self) -> None:
        self.ui("mic_state", {"paused": self.mic_paused, "media_paused": self._is_media_paused_now()})

    def _on_media_state(self, _playing: bool) -> None:
        self._emit_mic_state()

    def _start_voice_listener(self, model_dir: Path | None = None) -> tuple[bool, str]:
        from zyros.voice.listener import Listener, is_mic_privacy_blocked
        try:
            lst = Listener(
                self.on_heard,
                lambda v: self.ui("mic", {"level": v}),
                self._is_listener_muted,
                on_event=self._on_listener_event,
                is_awake=self._is_awake_for_voice,
                smart_vad=self.smart_vad,
                is_tts_speaking=lambda: bool(self.speaker and self.speaker.speaking.is_set()),
            )
            if model_dir is not None and model_dir.resolve() != lst.recognizer.model_dir.resolve():
                lst.reload_model(model_dir)
            self.listener = lst
            lst.start()
            self.ui("asr_label", {"label": lst.recognizer.label})
            if getattr(self, "media_monitor", None) is None:
                mon = MediaMonitor(on_change=self._on_media_state)
                self.media_monitor = mon
                mon.start()
            if is_mic_privacy_blocked():
                self.ui("log", {
                    "text": "Windows Mikrofon gizlilik izni kapalı. Ayarlar -> Gizlilik ve güvenlik -> Mikrofon bölümünden izin verin."
                })
            return True, lst.recognizer.label
        except Exception as exc:
            log.warning("Konuşma tanıma yüklenemedi: %s", exc)
            return False, str(exc)

    def _on_listener_event(self, payload: dict[str, Any]) -> None:
        phase = payload.get("phase")
        if phase in ("mic_fallback", "mic_reconnecting"):
            self.ui("mic_health", {"ready": False, "reconnecting": True})
            if phase == "mic_reconnecting":
                return
            self.ui("log", {
                "text": f"Mikrofon '{payload.get('from', '')}' ses vermedi; '{payload.get('to', '')}' cihazına geçildi."
            })
            return
        if phase in ("mic_ready", "mic_error"):
            self.ui("mic_health", {"ready": phase == "mic_ready"})
            if phase == "mic_ready":
                return
        if phase == "mic_error":
            msg = str(payload.get("message") or "Mikrofon açılamadı.")
            self.ui("log", {"text": msg})
            return
        if phase in ("listening", "transcribing") and not self._is_awake_for_voice():
            return
        self.ui("dictation", payload)

    def _bind_hotkey(self) -> None:
        try:
            import keyboard
            self._hotkey = keyboard.add_hotkey(settings.hotkey, self.wake)
            if getattr(self, "select_hotkey_enabled", True):
                self._select_hotkey = keyboard.add_hotkey(settings.select_hotkey, self.on_select_hotkey)
        except Exception:
            log.exception("Kısayol tuşu bağlanamadı")

    def on_select_hotkey(self) -> None:
        """Seç ve Sor global kısayolu: aktif penceredeki seçili metni yakalayıp HUD'a iletir."""
        from zyros import selection
        res = selection.capture_selection()
        if not res.get("ok"):
            self.ui("log", {"text": "Seçili metin algılanamadı (önce metni seçip kısayola basın)."})
            return
        self._last_selection = res
        if callable(getattr(self, "show_hud_cb", None)):
            try:
                self.show_hud_cb()
            except Exception:
                pass
        self.ui("selection_captured", {
            "text": res["text"],
            "window": res.get("window", ""),
            "hwnd": res.get("hwnd", 0),
        })

    def replace_last_selection(self, text: str) -> str:
        from zyros import selection
        hwnd = int((getattr(self, "_last_selection", None) or {}).get("hwnd") or 0)
        return selection.replace_selection_in_window(hwnd, text)

    def _register_selection_tool(self) -> None:
        from zyros.tools.registry import Tool, schema
        self.registry.add(Tool(
            "replace_selection",
            "Son yakalanan (Seç ve Sor) metnin yerine hedef pencereye yeni metni yapıştırır.",
            schema({"text": {"type": "string"}}, ["text"]),
            self.replace_last_selection,
            uses_input=True,
            mutating=True,
        ))

    def _on_watcher_trigger(self, title: str, msg: str) -> None:
        self.ui("log", {"text": f"🔔 {title}: {msg}"})
        if self.automation.notifications_muted():
            return
        self.ui("watcher_triggered", {"title": title, "message": msg})
        self._spawn_immediate_toast(f"{title}: {msg}")
        spk = getattr(self, "speaker", None)
        if spk and not getattr(self, "tts_muted", False) and not spk.speaking.is_set() and not self.busy.locked():
            try:
                self.state("speaking")
                spk.say(msg, on_level=lambda v: self.ui("voice", {"level": v}))
            finally:
                if not self.busy.locked():
                    self.state("idle")

    def _automation_loop(self) -> None:
        while not self._stopped.wait(3):
            try:
                self.automation.check_once()
            except Exception:
                log.exception("İş akışları denetlenemedi")

    def _watcher_loop(self) -> None:
        while not self._stopped.wait(10.0):
            try:
                self.watchers.check_once()
            except Exception:
                log.debug("Gözcü döngüsü hatası", exc_info=True)

    # --- durum ve konuşma ---------------------------------------------------

    def state(self, name: str, text: str = "") -> None:
        self._state = name
        ducker = getattr(self, "ducker", None)
        if ducker is not None and getattr(self, "voice_enabled", False) and not getattr(self, "tts_muted", False):
            want_duck = name in ("listening", "speaking", "confirm")
            if want_duck and not getattr(self, "_ducked_state", False):
                self._ducked_state = True
                ducker.duck()
            elif not want_duck and getattr(self, "_ducked_state", False):
                self._ducked_state = False
                ducker.restore()
        self.ui("state", {"state": name, "text": text})

    def _idle_ticker(self) -> None:
        """Dinleme penceresi dolunca beklemeye döner."""
        while not self._stopped.wait(0.5):
            if self._state == "listening" and time.monotonic() > self.awake_until:
                self.state("idle")

    def _telemetry_loop(self) -> None:
        """HUD'a 2 sn'de bir sistem ölçümü gönderir (GPU 6 sn'de bir)."""
        from zyros import telemetry
        tick = 0
        while not self._stopped.is_set():
            try:
                self.ui("telemetry", telemetry.snapshot(include_gpu=tick % (3 if self.busy.locked() else 10) == 0))
                self.awareness.check_once()
                if not self.busy.locked():
                    self.routing.tick(self.brain)
            except Exception:
                log.debug("Telemetri alınamadı", exc_info=True)
            tick += 1
            if self._stopped.wait(TELEMETRY_SECONDS):
                break

    @staticmethod
    def _spawn_immediate_toast(message: str) -> None:
        try:
            q = "'" + message.replace("'", "''") + "'"
            ico_path = str(Path(__file__).parent / "hud" / "zyros.ico").replace("'", "''")
            script = (
                "[console]::beep(880, 220); Start-Sleep -Milliseconds 120; [console]::beep(1175, 280); "
                "Add-Type -AssemblyName System.Windows.Forms; "
                "Add-Type -AssemblyName System.Drawing; "
                "$n = New-Object System.Windows.Forms.NotifyIcon; "
                f"if (Test-Path '{ico_path}') {{ $n.Icon = New-Object System.Drawing.Icon('{ico_path}') }} "
                "else { $n.Icon = [System.Drawing.SystemIcons]::Information }; "
                "$n.Visible = $true; "
                f"$n.ShowBalloonTip(8000, 'Zyros Hatırlatıcı', {q}, [System.Windows.Forms.ToolTipIcon]::Info); "
                "Start-Sleep -Seconds 9; $n.Dispose()"
            )
            no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            detached = getattr(subprocess, "DETACHED_PROCESS", 0)
            subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=no_win | detached,
            )
        except Exception:
            log.debug("Hatırlatıcı bildirimi açılamadı", exc_info=True)

    def _next_repeat_ts(self, due_ts: float, repeat: str, now_ts: float) -> float | None:
        rep = (repeat or "").strip().lower()
        if not rep:
            return None
        if rep == "hourly":
            step = 3600.0
            nxt = due_ts + step
            while nxt <= now_ts:
                nxt += step
            return nxt
        if rep == "daily":
            step = 86400.0
            nxt = due_ts + step
            while nxt <= now_ts:
                nxt += step
            return nxt
        if rep == "weekly":
            step = 7 * 86400.0
            nxt = due_ts + step
            while nxt <= now_ts:
                nxt += step
            return nxt
        if rep == "weekdays":
            cur = dt.datetime.fromtimestamp(due_ts) + dt.timedelta(days=1)
            while cur.weekday() >= 5 or cur.timestamp() <= now_ts:
                cur += dt.timedelta(days=1)
            return cur.timestamp()
        m = re.match(r"^every:(\d+)([mh])$", rep)
        if m:
            mult = 60.0 if m.group(2) == "m" else 3600.0
            step = max(60.0, int(m.group(1)) * mult)
            nxt = due_ts + step
            while nxt <= now_ts:
                nxt += step
            return nxt
        return None

    def _record_reminder_history(self, items: list[dict[str, Any]]) -> None:
        if not items:
            return
        hp = settings.data_dir / "reminders_history.json"
        try:
            hist = json.loads(hp.read_text(encoding="utf-8")) if hp.is_file() else []
            if not isinstance(hist, list):
                hist = []
        except (OSError, ValueError):
            hist = []
        stamp = dt.datetime.now().strftime("%d.%m %H:%M")
        for it in items:
            hist.append({
                "message": str(it.get("message") or "Hatırlatma").strip(),
                "status": "tetiklendi",
                "at": stamp,
            })
        try:
            tmp = hp.with_suffix(".tmp")
            tmp.write_text(json.dumps(hist[-40:], ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, hp)
        except OSError:
            pass

    def _check_due_reminders(self, now: float | None = None, notify_toast: bool = True) -> list[dict[str, Any]]:
        path = settings.data_dir / "reminders.json"
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(raw, list):
            return []
        ts = time.time() if now is None else float(now)
        due: list[dict[str, Any]] = []
        future: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                due_ts = float(item.get("due_ts", 0))
            except (TypeError, ValueError):
                continue
            if due_ts <= ts:
                if ts - due_ts <= 86400:
                    due.append(item)
                nxt = self._next_repeat_ts(due_ts, str(item.get("repeat") or ""), ts)
                if nxt is not None:
                    rescheduled = dict(item)
                    rescheduled["due_ts"] = nxt
                    future.append(rescheduled)
            else:
                future.append(item)
        if due or len(future) != len(raw):
            try:
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(future[-50:], ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, path)
            except OSError:
                log.debug("Hatırlatıcı dosyası güncellenemedi", exc_info=True)
        if due:
            self._record_reminder_history(due)
        for item in due:
            msg = str(item.get("message") or "Hatırlatma").strip()
            self.ui("log", {"text": f"⏰ Hatırlatıcı: {msg}"})
            self.memory.log("zyros", f"Hatırlatıcı: {msg}")
            if notify_toast:
                self._spawn_immediate_toast(msg)
            spk = getattr(self, "speaker", None)
            if spk and not getattr(self, "tts_muted", False) and not spk.speaking.is_set():
                try:
                    self.state("speaking")
                    spk.say(f"Hatırlatma: {msg}", on_level=lambda v: self.ui("voice", {"level": v}))
                finally:
                    if not self.busy.locked():
                        self.state("idle")
        return due

    def _reminder_loop(self) -> None:
        while not self._stopped.wait(REMINDER_POLL_SECONDS):
            try:
                self._check_due_reminders()
            except Exception:
                log.debug("Hatırlatıcı döngüsü hatası", exc_info=True)

    def set_mic_paused(self, paused: bool) -> None:
        self.mic_paused = bool(paused)
        self._emit_mic_state()

    def set_tts_muted(self, muted: bool) -> None:
        self.tts_muted = bool(muted)
        if self.tts_muted:
            if self.speaker:
                self.speaker.stop()
            ducker = getattr(self, "ducker", None)
            if ducker is not None and getattr(self, "_ducked_state", False):
                self._ducked_state = False
                ducker.restore(force=True)
        self.ui("tts_state", {"muted": self.tts_muted})

    def memory_list(self, category: str = "", query: str = "") -> list[dict[str, Any]]:
        if hasattr(self.memory, "facts_detailed"):
            return self.memory.facts_detailed(category=category, query=query)
        return [{"id": i, "text": t, "category": "genel"} for i, t in self.memory.facts()]

    def memory_add(self, text: str, category: str = "", key: str = "") -> list[dict[str, Any]]:
        self.memory.remember(text, category=category, key=key)
        return self.memory_list()

    def memory_delete(self, fact_id: int) -> list[dict[str, Any]]:
        self.memory.forget(int(fact_id))
        return self.memory_list()

    def sessions_list(self, query: str = "") -> list[dict[str, Any]]:
        return self.memory.list_sessions(query=query)

    def session_new(self, title: str = "") -> dict[str, Any]:
        return self._change_session(lambda: self.memory.create_session(title=title))

    def session_switch(self, session_id: int) -> dict[str, Any]:
        return self._change_session(lambda: self.memory.switch_session(int(session_id)))

    def session_rename(self, session_id: int, title: str) -> list[dict[str, Any]]:
        self.memory.rename_session(int(session_id), title)
        sessions = self.sessions_list()
        self.ui("sessions", {"sessions": sessions, "active_id": self.memory.current_session_id})
        return sessions

    def session_delete(self, session_id: int) -> dict[str, Any]:
        def delete():
            res = self.memory.delete_session(int(session_id))
            self.center.remove_session(int(session_id))
            self.studio.forget(int(session_id))
            return res
        return self._change_session(delete)

    def _change_session(self, change: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        with self._queue_lock:
            if not self.busy.acquire(blocking=False):
                return {"error": "Görev sürerken sohbet oturumu değiştirilemez."}
            try:
                active_before = self.memory.current_session_id
                result = change()
                active_id = self.memory.current_session_id
                # Son oturum silinirse veritabanı aynı kimlikle boş bir oturum açabilir.
                replace = active_id != active_before or not self.memory.recent_log(1)
                if replace:
                    self._last_spoken_reply = None
                    self._plan_pending = self._plan_approved = False
                    if getattr(self, "routing", None):
                        self.routing.reset()
                    if self.brain:
                        self.brain.reset()
                        if hasattr(self.brain, "seed_history"):
                            self.brain.seed_history(self.memory.recent_log(12))
                    self.ui("history", {"messages": self.recent_messages(40), "replace": True})
                self.ui("sessions", {"sessions": self.sessions_list(), "active_id": active_id})
                return result
            finally:
                self.busy.release()

    def messages_search(self, query: str) -> list[dict[str, Any]]:
        return self.memory.search_messages(query)

    def watchers_list(self) -> list[dict[str, Any]]:
        return self.watchers.list_rules()

    def watcher_add(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        data = dict(payload or {})
        kind = str(data.pop("kind", "") or "")
        self.watchers.add_rule(kind, **data)
        return self.watchers.list_rules()

    def watcher_delete(self, rule_id: str) -> list[dict[str, Any]]:
        self.watchers.remove_rule(rule_id)
        return self.watchers.list_rules()

    def watcher_toggle(self, rule_id: str) -> list[dict[str, Any]]:
        self.watchers.toggle_rule(rule_id)
        return self.watchers.list_rules()

    def mcp_list(self) -> list[dict[str, Any]]:
        return self.mcp.list_servers()

    def mcp_add(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = dict(payload or {})
        st = self.mcp.add_server(
            name=str(data.get("name") or ""),
            transport=str(data.get("transport") or "stdio"),
            command=str(data.get("command") or ""),
            args=list(data.get("args") or []),
            url=str(data.get("url") or ""),
            env=data.get("env"),
        )
        return {"status": st, "servers": self.mcp.list_servers()}

    def mcp_delete(self, name: str) -> list[dict[str, Any]]:
        self.mcp.remove_server(name)
        return self.mcp.list_servers()

    def mcp_toggle(self, name: str) -> list[dict[str, Any]]:
        self.mcp.toggle_server(name)
        return self.mcp.list_servers()

    def mcp_reload(self) -> list[dict[str, Any]]:
        self.mcp.reload_all()
        return self.mcp.list_servers()

    def test_microphone(self, duration: float = 2.5, device_name: str = "", playback: bool = True) -> dict[str, Any]:
        from zyros.voice.listener import current_mic_device, run_mic_diagnostic
        lst = getattr(self, "listener", None)
        rec = getattr(lst, "recognizer", None) if lst else None
        was_running = bool(lst and lst._running.is_set())
        if was_running:
            lst.stop()
            time.sleep(0.2)
        try:
            return run_mic_diagnostic(
                device_name=device_name or current_mic_device(),
                duration=duration,
                recognizer=rec,
                playback=playback,
            )
        finally:
            if was_running and lst is not None:
                lst.start()

    def skills_list(self) -> list[dict[str, Any]]:
        return self.skills.list_skills() if self.skills else []

    def skills_disabled(self) -> list[dict[str, Any]]:
        return self.skills.disabled_builtins() if self.skills else []

    def skill_code(self, name: str) -> str:
        return self.skills.show_skill(name) if self.skills else ""

    def skill_delete(self, name: str) -> list[dict[str, Any]]:
        if self.skills:
            self.skills.delete_skill(name)
        return self.skills_list()

    def skill_enable(self, name: str) -> list[dict[str, Any]]:
        if self.skills:
            self.skills.enable_skill(name)
        return self.skills_list()

    def recent_messages(self, limit: int = 24) -> list[dict[str, Any]]:
        return [{"role": r, "text": t, "created": c} for r, t, c in self.memory.recent_log(limit)]

    def say(self, text: str) -> None:
        self.ui("reply", {"text": text})
        self.memory.log("zyros", text)
        spoke = bool(self.speaker and not getattr(self, "tts_muted", False))
        if spoke:
            self.state("speaking")
            self.speaker.say(text, on_level=lambda v: self.ui("voice", {"level": v}))
        self.state("idle")

    def wake(self) -> None:
        if self.speaker and self.speaker.speaking.is_set():
            self.speaker.stop()
        if getattr(self, "voice_enabled", False) and not getattr(self, "tts_muted", False):
            from zyros.voice import speech
            speech.play_chime("wake")
        self.awake_until = time.monotonic() + AWAKE_SECONDS
        self.state("listening", "Dinliyorum")

    # --- giriş -----------------------------------------------------------

    def on_heard(self, text: str) -> None:
        """Mikrofondan gelen her cümle buraya düşer."""
        if self._confirm_pending:
            answer = is_yes(text)
            if answer is not None:
                self.ui("heard", {"text": text})
                self.answer_confirmation(answer)
            else:
                self.ui("dictation", {"phase": "idle"})
            return
        woke, rest = split_wake(text, settings.wake_words)
        spk = getattr(self, "speaker", None)
        if spk and spk.speaking.is_set() and getattr(self, "barge_in", False):
            norm = normalize(text)
            if norm in STOP_WORDS or woke:
                self.ui("heard", {"text": text})
                self.cancel_task(clear_queue=False)
                if norm in STOP_WORDS or (woke and normalize(rest) in STOP_WORDS):
                    return
                if not rest:
                    self.wake()
                    return
                self._route_voice_command(rest)
                return
            return
        awake = time.monotonic() < self.awake_until
        log.info("ASR duydu (woke=%s, awake=%s): %s", woke, awake, text)
        if not woke and not awake:
            self.ui("dictation", {"phase": "idle"})
            self.ui("heard_ignored", {"text": text})
            return  # uyandırma kelimesi yok, Zyros'a söylenmemiş
        command = rest if woke else text
        self.ui("heard", {"text": text})
        if not command:
            if self.busy.locked():
                self.ui("log", {"text": "Önceki görev hala işleniyor…"})
                return
            if self.speaker:
                self.speaker.say("Yes?" if language.ENGLISH else "Efendim?")
            self.wake()
            return
        self._route_voice_command(command)

    def _route_voice_command(self, command: str) -> None:
        self.awake_until = 0.0
        key = " ".join(normalize(command).split())
        scroll = {
            "paneli yukari kaydir": "up", "scroll panel up": "up",
            "paneli asagi kaydir": "down", "scroll panel down": "down",
            "panelin basina git": "start", "go to panel start": "start",
            "panelin sonuna git": "end", "go to panel end": "end",
        }.get(key)
        view = {
            "sesli moda gec": "home", "ana ekrana don": "home", "voice mode": "home", "go home": "home",
            "kokpiti ac": "cockpit", "open cockpit": "cockpit",
            "sohbet gecmisini ac": "history", "gecmisi ac": "history", "open chat history": "history",
            "sesli komutlari ac": "help", "komutlari goster": "help", "show voice commands": "help",
            "ayarlari ac": "settings", "open settings": "settings",
            "paneli kapat": "close", "ayarlari kapat": "close", "close settings": "close", "close panel": "close",
        }.get(key)
        mute = {"sesli yaniti kapat": True, "mute speech": True,
                "sesli yaniti ac": False, "enable speech": False}.get(key)
        page = {"open workspace": "studio", "open the workspace": "studio", "open tasks": "tasks",
                "open workflows": "automation", "open diagnostics": "diagnostics",
                "open model settings": "routing", "open voice settings": "awareness",
                "calisma alanini ac": "studio", "gorevleri ac": "tasks",
                "is akislarini ac": "automation", "model secimini ac": "routing",
                "taniyi ac": "diagnostics", "ekran ve sesi ac": "awareness"}.get(key)
        if not scroll and not view and not page and mute is None:
            self.submit(command)
            return
        if getattr(self, "_state", "") == "listening":
            self.state("idle")
        if scroll:
            self.ui("voice_scroll", {"direction": scroll})
        elif mute is not None:
            self.set_tts_muted(mute)
        elif view:
            self.ui("voice_view", {"view": view})
        else:
            self.ui("open_page", {"page": page})

    @staticmethod
    def is_reset(command: str) -> bool:
        norm = normalize(command)
        return any(p in norm for p in RESET_PHRASES) and len(norm.split()) <= 3

    def _queue_snapshot(self) -> list[str]:
        return [job.title for job in self._queue]

    def cancel_queued(self, index: int = -1) -> list[str]:
        lock = getattr(self, "_queue_lock", None)
        if lock is None:
            return []
        with lock:
            if index < 0:
                for job in self._queue:
                    self.center.discard(job.id)
                self._queue.clear()
            elif 0 <= index < len(self._queue):
                self.center.discard(self._queue[index].id)
                del self._queue[index]
            snapshot = self._queue_snapshot()
        self.ui("queue", {"items": snapshot})
        return snapshot

    def cancel_task(self, clear_queue: bool = False) -> bool:
        """Çalışan görevi, aktif LLM akışını ve konuşmayı iptal eder."""
        spk = getattr(self, "speaker", None)
        was_active = self.busy.locked() or bool(spk and spk.speaking.is_set())
        ev = getattr(self, "_task_cancel", None)
        if ev is not None:
            ev.set()
        if spk:
            spk.stop()
        if getattr(self, "_confirm_pending", False):
            self.answer_confirmation(False)
        cancel_fn = getattr(self.brain, "cancel", None)
        if cancel_fn:
            cancel_fn()
        if getattr(self, "routing", None):
            self.routing.cancel()
        if getattr(self, "input_lock", None):
            self.input_lock.release()
        if clear_queue:
            self.cancel_queued(-1)
        if was_active:
            self.ui("log", {"text": "Aktif görev iptal edildi."})
        return was_active

    def submit(self, command: str, attachments: list[dict[str, Any]] | None = None) -> str:
        """Sesli veya yazılı komutu arka planda çalıştırır; görev sürerken gelirse sıraya alır."""
        command = command.strip()
        if (not command and not attachments) or not self.brain:
            return ""
        if not command and attachments:
            command = "Eklenen dosya/görselleri incele ve açıkla."
        norm = normalize(command)
        if norm in STOP_WORDS:
            self.cancel_task(clear_queue=False)
            return ""
        try:
            return self._enqueue(command, attachments=attachments)
        except ValueError as exc:
            self.ui("log", {"text": str(exc)})
            return ""

    def dispatch(self, title, steps):
        return self._enqueue(str(title).strip()[:180] or "İş akışı", steps=validate_steps(steps, self.registry))

    def _before_tool(self, name, args):
        tool = self.registry.get(name)
        return self.center.before_tool(name, args, tool is None or _is_mutating_call(tool, args))

    def _record_tool(self, name, args, result, token):
        self.center.after_tool(name, result, token)
        if not self.center.in_workflow and not failure(result):
            self.automation.observe(name, args)

    def _enqueue(self, title, attachments=None, steps=None, resume_id=None):
        with self._queue_lock:
            if self._stopped.is_set() or self._restarting:
                raise ValueError("Zyros kapanıyor.")
            if not resume_id and not steps and self.is_reset(title):
                for pending in self._queue:
                    self.center.discard(pending.id)
                self._queue.clear()
            if len(self._queue) >= MAX_QUEUE:
                raise ValueError("Görev kuyruğu dolu.")
            sid = self.memory.current_session_id
            job = self.center.resume(resume_id, sid) if resume_id else self.center.create(title, sid, attachments, steps)
            started = self.busy.acquire(blocking=False)
            if started:
                self.awake_until = 0.0
                self._active_job = job
                self._task_cancel.clear()
            else:
                self._queue.append(job)
            snapshot = self._queue_snapshot()
        if started:
            threading.Thread(target=self._run, args=(job,), name="task", daemon=True).start()
        else:
            self.ui("queue", {"items": snapshot})
        return job.id

    def task_action(self, action, task_id="", event_id=0):
        if action == "list":
            return self.center.history(self.memory.current_session_id)
        if action == "resume":
            return self._enqueue("", resume_id=task_id)
        with self._queue_lock:
            if action == "undo":
                if self.busy.locked():
                    raise ValueError("Geri almak için görev bitene kadar bekleyin.")
                return self.center.undo(event_id, self.memory.current_session_id)
            if self._active_job and self._active_job.id == task_id:
                if action == "pause":
                    return self.center.pause(task_id)
                if action == "cancel":
                    return self.cancel_task()
            if action in ("cancel", "pause"):
                pending = next((j for j in self._queue if j.id == task_id), None)
                if pending:
                    if action == "pause" and pending.attachments:
                        raise ValueError("Ekli bir görev duraklatılamaz.")
                    self._queue.remove(pending)
                    self.ui("queue", {"items": self._queue_snapshot()})
                return self.center.discard(task_id, "paused" if action == "pause" else "cancelled",
                                           session=self.memory.current_session_id)
        raise ValueError("Görev durumu değişti.")

    def set_mode(self, mode: str) -> str:
        if mode in MODES:
            self.mode = mode
            self._plan_pending = False
            self._plan_approved = False
            prefs.save(mode=mode)
            self.ui("mode", {"mode": mode})
        return getattr(self, "mode", "approval")

    def _policy_check(self, tool: Tool, args: dict[str, Any]) -> str | None:
        if (getattr(self, "mode", "approval") == "plan" and not getattr(self, "_plan_approved", False)
                and _is_mutating_call(tool, args)):
            self._plan_pending = True
            return (
                f"PLAN_MODU_ENGELI: 'Önce Planla' modu etkin. '{tool.name}' aracı kullanıcı planı "
                "onaylamadan çalıştırılamaz. Önce yapacağın adımları kullanıcıya sun ve onay iste."
            )
        if getattr(self, "permissions", None):
            hwnd = self._last_selection.get("hwnd") if tool.name == "replace_selection" else None
            return self.permissions.check(tool, args, self.confirm, hwnd)
        return None

    def _apply_mode(self, command: str) -> str:
        mode = getattr(self, "mode", "approval")
        if mode == "plan":
            if getattr(self, "_plan_approved", False):
                return "[MOD: PLAN ONAYLANDI — Kullanıcının onayladığı planı şimdi uygula.]\n" + command
            return ("[MOD: ÖNCE PLANLA — Önce yapacağın adımları kullanıcıya kısaca sun; "
                    "kullanıcı açıkça onay/devam vermeden sistem değiştiren araçları çalıştırma.]\n" + command)
        if mode == "live":
            return "[MOD: CANLI UYGULA — Gereksiz soru sormadan görev adımlarını doğrudan uygula.]\n" + command
        return command

    def _next_job(self) -> Job | None:
        with self._queue_lock:
            if self._queue and not self._stopped.is_set():
                job = self._queue.popleft()
                self._task_cancel.clear()
            else:
                job = None
                self.busy.release()
            self._active_job = job
            snapshot = self._queue_snapshot()
        self.ui("queue", {"items": snapshot})
        return job

    def _run(self, command: str | Job, attachments: list[dict[str, Any]] | None = None) -> None:
        if isinstance(command, str):  # Terminal oturumu kilidi çağırmadan önce alır.
            try:
                command = self.center.create(command, self.memory.current_session_id, attachments)
                self._active_job = command
                self._task_cancel.clear()
            except BaseException:
                self.busy.release()
                raise
        job = command
        while job:
            try:
                self._run_job(job)
            except Exception:
                log.exception("Görev kaydı işlenemedi")
                self.ui("log", {"text": "Görev işlenemedi. Günlüğü kontrol edin."})
            finally:
                job = self._next_job()

    def _run_job(self, job: Job) -> None:
        start = self.center.start(job)
        if start is None:
            return
        steps, cursor = start
        state, result, usage = "failed", "Görev tamamlanamadı.", {}
        try:
            if self._stopped.is_set() or self._task_cancel.is_set():
                state, result = "cancelled", TASK_CANCELLED_REPLY
            elif steps:
                self.input_lock.reset()
                self._plan_approved = False
                def progress(i, total, name):
                    self.state("thinking", f"{job.title} · {i}/{total}")
                    self.ui("log", {"text": f"{i}/{total} · {name}"})

                if self.mode == "plan" and any(
                    (tool := self.registry.get(s["tool"])) and _is_mutating_call(tool, s["args"])
                    for s in steps[cursor:]
                ):
                    names = " → ".join(s["tool"] for s in steps[cursor:])
                    self._plan_approved = self.confirm(f"{job.title} planını onaylıyor musun? {names}")
                    if not self._plan_approved:
                        state, result = "cancelled", "Plan onaylanmadı."
                        return
                state, result = self.center.run_steps(steps, cursor, self.registry, self.confirm,
                                                      self._task_cancel, progress)
            elif self.is_reset(job.title):
                self._last_spoken_reply = None
                self._plan_pending = self._plan_approved = False
                self.routing.reset()
                if self.brain:
                    self.brain.reset()
                state, result = "done", "Yeni bir sayfa açtım."
                self.say(result)
            else:
                state, result = self._execute_one(job.title, attachments=job.attachments)
                usage = self.routing.last_usage()
        finally:
            self._plan_approved = False
            if self._stopped.is_set() and state == "cancelled":
                state = "interrupted"
            self.input_lock.release()
            self.center.finish(state, result, usage)
            if steps:
                self.ui("log", {"text": f"{job.title} · {result}"})
                self.state("idle")

    def _execute_one(self, command: str, attachments: list[dict[str, Any]] | None = None) -> tuple[str, str]:
        speech_stream = None
        cancel_ev = self._task_cancel
        self.awareness.voice_start()
        if getattr(self, "mode", "approval") == "plan" and getattr(self, "_plan_pending", False) and is_plan_approval(command):
            self._plan_approved = True
            self._plan_pending = False
        else:
            self._plan_approved = False
        try:
            key = " ".join(normalize(command).split())
            reader = {
                "yaniti bolum bolum oku": "first", "ilk bolumu oku": "first", "read first section": "first",
                "son bolumu oku": "last", "read last section": "last",
                "onceki bolumu oku": "previous", "read previous section": "previous",
                "sonraki bolumu oku": "next", "read next section": "next",
                "bu bolumu tekrarla": "repeat", "repeat this section": "repeat",
            }.get(key)
            if not attachments and (reader or key in {
                    "son cevabi tekrar oku", "son yaniti tekrar oku", "son cevabini tekrarla",
                    "tekrar soyle", "bir daha soyle", "repeat your last answer", "say that again"}):
                cached = getattr(self, "_last_spoken_reply", None)
                if not self.speaker or self.tts_muted or not cached or cached[0] != self.memory.current_session_id:
                    msg = "No spoken reply available." if language.ENGLISH else "Tekrarlanabilecek sesli yanıt yok."
                    self.ui("log", {"text": msg})
                    self.ui("reply_sentence", {"text": msg})
                    self.state("idle")
                    return "failed", msg
                if cancel_ev and cancel_ev.is_set():
                    return "cancelled", TASK_CANCELLED_REPLY
                playback = cached[1]
                if reader:
                    from zyros.voice.speech import clean_for_speech, sentences
                    sections = sentences(clean_for_speech(playback))
                    current = getattr(self, "_reader_index", -1)
                    index = {"first": 0, "last": len(sections) - 1, "previous": current - 1,
                             "next": current + 1, "repeat": max(0, current)}[reader]
                    if not 0 <= index < len(sections):
                        msg = ("No section in that direction." if language.ENGLISH
                               else "Bu yönde okunacak bölüm yok.")
                        self.ui("reply_sentence", {"text": msg})
                        self.state("speaking")
                        self.speaker.say(msg, on_level=lambda v: self.ui("voice", {"level": v}))
                        self.state("idle")
                        return "failed", msg
                    playback = sections[index]
                    self.ui("reply_sentence", {"text": f"{index + 1}/{len(sections)} · {playback}"})
                self.state("speaking")
                self.speaker.say(playback, on_level=lambda v: self.ui("voice", {"level": v}))
                self.state("idle")
                if cancel_ev and cancel_ev.is_set():
                    return "cancelled", TASK_CANCELLED_REPLY
                if reader:
                    self._reader_index = index
                return "done", "Replayed." if language.ENGLISH else "Yanıt tekrar okundu."
            self._reader_index = -1
            self._last_spoken_reply = None
            from zyros.attachments import brain_supports_vision, prepare_attachments
            prep = prepare_attachments(attachments, brain_supports_vision(self.brain)) if attachments else None
            display_cmd = command if not (prep and prep.summary_labels) else f"{command}\n[Ekler: {', '.join(prep.summary_labels)}]"
            if hasattr(self.memory, "ingest_user_turn") and self.memory.ingest_user_turn(command):
                self.ui("memory_updated", {"items": self.memory_list()})
            self.memory.log("user", display_cmd)
            self.ui("user", {"text": display_cmd})
            self.state("thinking", "Düşünüyorum")
            self.input_lock.reset()
            want_stream_tts = bool(self.speaker and not getattr(self, "tts_muted", False))
            spoken_parts = []
            speaking_started = False

            def on_stream_sentence(sent: str) -> None:
                nonlocal speaking_started
                if cancel_ev is not None and cancel_ev.is_set():
                    return
                if not speaking_started:
                    speaking_started = True
                    self.state("speaking")
                spoken_parts.append(sent)
                self.ui("reply_sentence", {"text": sent})

            def task_emit(event: str, data: dict[str, Any]) -> None:
                nonlocal speech_stream
                if event == "reply_delta":
                    if cancel_ev is not None and cancel_ev.is_set():
                        return
                    piece = data.get("text") or ""
                    if not piece:
                        return
                    self.awareness.voice_token()
                    self.ui("reply_delta", {"text": piece})
                    if want_stream_tts:
                        if speech_stream is None:
                            speech_stream = self.speaker.open_stream(
                                on_level=lambda v: self.ui("voice", {"level": v}),
                                on_sentence=on_stream_sentence,
                            )
                        speech_stream.push(piece)
                else:
                    self.ui(event, data)

            t0 = time.monotonic()
            fast_reply = None
            has_att = bool(prep and (prep.text_block or prep.images_b64))
            if not has_att:
                fast_reply = self.awareness.local_reply(command)
                if fast_reply is None and self.mode != "plan":
                    fast_reply = try_fastpath(command, self.registry, task_emit, self.confirm)
            if fast_reply is not None:
                reply = fast_reply
                self.routing.record_fast(round((time.monotonic() - t0) * 1000))
            else:
                prompt_text = command
                if prep and prep.text_block:
                    prompt_text = f"{command}\n\n{prep.text_block}"
                prefix = self.routing.prefix()
                applied = self._apply_mode(prefix + self.awareness.context(command) + prompt_text)
                with memory_context(command):
                    reply = self.routing.respond(
                        self.brain, self.brain_choice, command, applied, task_emit,
                        images=prep.images_b64 if prep else None, attachments=bool(attachments),
                        cancel_event=cancel_ev, cloud_prompt=self._apply_mode(prefix + command))
            self.awareness.voice_token()
            self.ui("latency", {"ms": round((time.monotonic() - t0) * 1000)})
            self.input_lock.release()

            cancelled = (cancel_ev is not None and cancel_ev.is_set()) or reply == TASK_CANCELLED_REPLY
            if cancelled:
                if self.speaker:
                    self.speaker.stop()
                if speech_stream is not None:
                    speech_stream.finish()
                self.ui("reply", {"text": TASK_CANCELLED_REPLY})
                self.memory.log("zyros", TASK_CANCELLED_REPLY)
                self.state("idle")
                return "cancelled", TASK_CANCELLED_REPLY

            if getattr(self, "mode", "approval") == "plan" and not getattr(self, "_plan_approved", False):
                self._plan_pending = True

            outcome = "failed" if isinstance(reply, FailedReply) or failure(reply) else "done"
            if speech_stream is not None:
                spoke_any = speech_stream.finish()
                if spoke_any:
                    self.ui("reply", {"text": reply, "streamed": True})
                    self.memory.log("zyros", reply)
                    if spoken_parts and outcome == "done" and not (cancel_ev and cancel_ev.is_set()):
                        self._last_spoken_reply = (self.memory.current_session_id, "\n".join(spoken_parts))
                    self.state("idle")
                    return outcome, reply
            self.say(reply)
            if want_stream_tts and outcome == "done" and not (cancel_ev and cancel_ev.is_set()):
                self._last_spoken_reply = (self.memory.current_session_id, reply)
            return outcome, reply
        except Exception as exc:
            if speech_stream is not None:
                try:
                    speech_stream.finish()
                except Exception:
                    pass
            log.exception("Görev hatası")
            message = f"Bir sorun çıktı: {type(exc).__name__}."
            self.say(message)
            return "failed", message
        finally:
            self.awareness.voice_complete()
            self._plan_approved = False
            self.input_lock.release()

    # --- ekranı görme -----------------------------------------------------------

    def _register_vision(self) -> None:
        from zyros import vision
        from zyros.tools.registry import Tool, schema
        area = {"type": "string", "enum": ["window", "screen"],
                "description": "window: Zyros dışındaki en öndeki pencere (varsayılan, okunaklı); screen: tüm ekran"}
        def see(prompt, image):
            return self.routing.see(self.brain, self.brain_choice, prompt, image)
        self.registry.add(Tool(
            "look_at_screen",
            "EKRANI GÖR: ekran görüntüsü alıp soruyu yanıtlar (ne açık, ne yazıyor, hata var mı, sayfa yüklendi mi). "
            "Bir şeye tıklamadan veya yazmadan önce ve sonra durumu doğrulamak için kullan.",
            schema({"question": {"type": "string"}, "area": area}, ["question"]),
            lambda question, area="window": vision.describe(see, question, area)))
        self.registry.add(Tool(
            "list_screen_elements",
            "Ekrandaki tıklanabilir/yazılabilir arayüz öğelerini (düğme, sekme, metin kutusu, bağlantı) ad ve kesin (x, y) "
            "koordinatlarıyla anında listeler. Görüntü modelinden çok daha hızlı ve kesindir; tıklamadan önce ilk tercih olarak kullan.",
            schema({"area": area, "filter": {"type": "string", "description": "İsteğe bağlı metin filtresi"}}, []),
            lambda area="window", filter="": vision.list_elements(area, filter)))
        self.registry.add(Tool(
            "read_screen_text",
            "Ekrandaki yazıları Windows'un çevrimdışı OCR motoruyla birebir metin ve (x, y) koordinatlarıyla okur. "
            "Hızlıdır, küçük yazıları uydurmaz ve görsel desteği olmayan modellerde de çalışır.",
            schema({"area": area, "filter": {"type": "string", "description": "İsteğe bağlı metin filtresi"}}, []),
            lambda area="window", filter="": vision.read_text(area, filter)))
        self.registry.add(Tool(
            "locate_on_screen",
            "Ekranda bir öğenin (düğme, bağlantı, alan, simge) konumunu bulur ve mouse_click için ekran koordinatı verir.",
            schema({"target": {"type": "string"}, "area": area}, ["target"]),
            lambda target, area="window": vision.locate(see, target, area)))
        region = {"type": "string", "enum": list(vision.REGIONS),
                  "description": "Pencere bölgesi. Aynı adlı öğeleri ayırmak için kullan."}
        self.registry.add(Tool(
            "wait_for_element",
            "Öndeki pencerede hedefin iki ardışık okumada aynı konumda görünmesini bekler. "
            "UI Automation ve yerel OCR kullanır, tıklamaz. Örn. kayıt sonrası başarı metnini bekle.",
            schema({"target": {"type": "string"}, "region": region,
                    "timeout": {"type": "integer", "minimum": 1, "maximum": 20}}, ["target"]),
            lambda target, region="all", timeout=8: vision.wait_for_element(
                target, region, timeout, self._task_cancel)))
        self.registry.add(Tool(
            "click_element",
            "Ekrandaki bir öğeyi (düğme, şarkı, sekme, bağlantı, metin) otomatik bulup doğrudan tıklar "
            "(UIA → OCR → görsel). Çift tıklamak için clicks=2 ver.",
            schema({"target": {"type": "string"}, "area": area,
                    "clicks": {"type": "integer"}, "button": {"type": "string"}, "region": region}, ["target"]),
            lambda target, area="window", clicks=1, button="left", region="all": vision.click_element(
                see, target, area, clicks, button, region, self._task_cancel),
            scan_args=True, dynamic_risks=system_tools._active_window_risk, uses_input=True, mutating=True))
        self.registry.add(Tool(
            "type_into",
            "Ekrandaki bir arama/metin kutusunu bulur, tıklar, temizler, metni yazar ve submit=true ise Enter'a basar. "
            "Uygulama içi arama ve mesaj yazma için ilk tercih.",
            schema({"target": {"type": "string"}, "text": {"type": "string"},
                    "submit": {"type": "boolean"}, "clear": {"type": "boolean"}, "area": area, "region": region}, ["target", "text"]),
            lambda target, text, submit=False, clear=True, area="window", region="all": vision.type_into(
                see, target, text, submit, clear, area, region, self._task_cancel),
            scan_args=True, dynamic_risks=system_tools._active_window_risk, uses_input=True, mutating=True))

    # --- girdi kilidi ----------------------------------------------------------

    def _on_lock_change(self, locked: bool) -> None:
        self.ui("lock", {"locked": locked})
        if locked:
            self.ui("log", {"text": f"Fare ve klavye kilitlendi. Acil açmak için Esc'ye {ESC_PRESSES} kez bas."})
            if self.speaker:
                self.speaker.say("Fare ve klavyeyi kısa süre kilitliyorum.")
        else:
            self.ui("log", {"text": "Fare ve klavye kilidi açıldı."})

    # --- beyin değiştirme (HUD ayarları) ---------------------------------------

    def set_brain(self, choice: str, api_key: str = "", local_model: str = "") -> str:
        """Beyni / yerel modeli çalışırken değiştirir; anahtar verilirse Kimlik Bilgisi Yöneticisi'ne kaydeder."""
        from zyros.brain.local import current_model, server_alive
        if choice not in BRAINS:
            return "Bilinmeyen beyin seçimi."
        model = Path(local_model) if local_model else None
        if model and (model.suffix.lower() != ".gguf" or not model.is_file()):
            return "Model dosyası bulunamadı (.gguf olmalı)."
        if not self.busy.acquire(blocking=False):
            if getattr(self, "_task_cancel", None) is not None:
                self.cancel_task(clear_queue=False)
                if not self.busy.acquire(timeout=3.0):
                    return "Görev sürerken beyin değiştirilemez."
            else:
                return "Görev sürerken beyin değiştirilemez."
        try:
            if api_key.strip():
                from zyros.brain.gemini import KEY_NAME
                vault.put(KEY_NAME, api_key)
            old_model = current_model()
            if model:
                prefs.save(local_model=str(model))
            live_model = getattr(self.brain, "model_path", None)
            live_differs = bool(
                choice == "local"
                and model is not None
                and live_model is not None
                and Path(live_model).resolve() != model.resolve()
            )
            server_down = bool(
                choice == "local"
                and live_model is not None
                and not isinstance(self.brain, UnconfiguredBrain)
                and not server_alive()
            )
            model_changed = bool(
                choice == "local"
                and ((model is not None and model.resolve() != old_model.resolve()) or live_differs or server_down)
            )
            if choice == self.brain_choice and not model_changed and not isinstance(self.brain, UnconfiguredBrain):  # anahtar her çağrıda okunur
                save_brain(choice)
                self.ui("brain", {"label": self.brain.label, "kind": choice, "configured": True})
                self.state("idle", f"Hazır. {self.brain.label}")
                return f"Kaydedildi. Beyin: {self.brain.label}"
            return self._swap_brain(choice, old_model, restore_model=model is not None)
        except Exception as exc:
            log.warning("Beyin değiştirilemedi (%s): %s", type(exc).__name__, exc)
            return f"Değiştirilemedi: {exc}" if isinstance(exc, RuntimeError) else "Değiştirilemedi."
        finally:
            if hasattr(self, "_queue_lock"):
                job = self._next_job()
                if job:
                    threading.Thread(target=self._run, args=(job,), name="task", daemon=True).start()
            else:
                self.busy.release()

    def _swap_brain(self, choice: str, old_model: Path, restore_model: bool = False) -> str:
        """Yeni beyni kurar. Yerel→yerel model değişiminde aynı port için önce eski sunucu kapatılır;
        yeni model açılamazsa eski model geri yüklenir."""
        old = self.brain
        if getattr(self, "routing", None):
            self.routing.reset()
        was_live_local = (
            choice == "local"
            and self.brain_choice == "local"
            and not isinstance(old, UnconfiguredBrain)
        )
        if was_live_local:
            self._close(old)
        try:
            new = build_brain(self.registry, self.memory, self.confirm, choice)
        except Exception as exc:
            if restore_model or was_live_local:
                prefs.save(local_model=str(old_model))
            if was_live_local:
                try:
                    self.brain = build_brain(self.registry, self.memory, self.confirm, "local")
                except Exception:
                    mem_fn = getattr(getattr(self, "memory", None), "prompt_block", lambda: "")
                    self.brain = UnconfiguredBrain(self.registry, mem_fn, self.confirm, str(exc))
                    self.ui("brain", {"label": self.brain.label, "kind": "local", "configured": False})
                    self.state("idle", "Model yapılandırılmadı. Ayarlar'dan Gemini veya yerel model seçin.")
            raise
        if not was_live_local:
            self._close(old)
        seed = getattr(new, "seed_history", None)
        if seed and getattr(self, "memory", None) is not None:
            seed(self.memory.recent_log(12))
        self.brain, self.brain_choice = new, choice
        save_brain(choice)
        self.ui("brain", {"label": new.label, "kind": choice, "configured": True})
        self.state("idle", f"Hazır. {new.label}")
        return f"Beyin: {new.label}"

    @staticmethod
    def _close(brain: Brain | None) -> None:
        close = getattr(brain, "close", None)
        if close:
            close()

    def tts_info(self) -> dict[str, Any]:
        from zyros.voice.speech import (
            current_piper_voice,
            current_tts_engine,
            find_piper_voices,
            zonos_available,
            zonos_status,
        )
        spk = getattr(self, "speaker", None)
        return {
            "engine": current_tts_engine(),
            "voice": str(current_piper_voice()),
            "voices": find_piper_voices(),
            "zonos_ready": zonos_available(),
            "zonos_status": zonos_status(),
            "label": spk.label if spk else "Kapalı",
        }

    def set_tts(self, engine: str, voice_path: str = "") -> str:
        from zyros.voice.speech import Speaker, TTS_ENGINES, zonos_available
        eng = engine.strip().lower()
        if eng not in TTS_ENGINES:
            return "Bilinmeyen ses motoru."
        vp = Path(voice_path) if voice_path else None
        if vp and (vp.suffix.lower() != ".onnx" or not vp.is_file()):
            return "Ses dosyası bulunamadı (.onnx olmalı)."
        prefs.save(tts_engine=eng, **({"tts_voice": str(vp)} if vp else {}))
        spk = getattr(self, "speaker", None)
        if spk:
            label = spk.reload(eng, vp)
            self.ui("tts_label", {"label": label})
        elif getattr(self, "voice_enabled", True):
            try:
                spk = Speaker()
                self.speaker = spk
                self.ui("tts_label", {"label": spk.label})
            except Exception as exc:
                log.warning("Ses motoru yüklenemedi: %s", exc)
        if eng == "zonos3" and not zonos_available():
            return "ZONOS3-Mini seçildi (sunucu kapalıyken otomatik Piper yedeklemesi çalışır)."
        return f"Ses: {spk.label if spk else eng}"

    def download_piper_voice(self, voice_id: str = "fettah") -> dict[str, Any]:
        """Katalogdan Türkçe Piper sesini indirir ve yeniden başlatma gerekmeden etkinleştirir."""
        from zyros.voice import speech
        lock = getattr(self, "_tts_dl_lock", None)
        if lock is not None and not lock.acquire(blocking=False):
            return {"ok": False, "message": "Zaten bir ses indiriliyor, lütfen bekleyin."}
        try:
            def report(pct: int, text: str) -> None:
                self.ui("tts_download", {
                    "state": "downloading",
                    "voice_id": voice_id,
                    "percent": pct,
                    "text": text,
                })

            onnx_path = speech.download_piper_voice(voice_id, on_progress=report)
            status = self.set_tts("piper", str(onnx_path))
            self.ui("tts_download", {
                "state": "done",
                "voice_id": voice_id,
                "percent": 100,
                "text": f"{status} · Kurulum tamamlandı.",
            })
            return {"ok": True, "message": f"Kuruldu · {status}", "voice": str(onnx_path), "tts": self.tts_info()}
        except Exception as exc:
            self.ui("tts_download", {
                "state": "error",
                "voice_id": voice_id,
                "percent": 0,
                "text": f"İndirilemedi: {exc}",
            })
            return {"ok": False, "message": f"İndirilemedi: {exc}", "tts": self.tts_info()}
        finally:
            if lock is not None:
                lock.release()

    def asr_info(self) -> dict[str, Any]:
        from zyros.voice.listener import current_mic_device, list_input_devices
        from zyros.voice.speech import current_asr_model, find_asr_models
        lst = getattr(self, "listener", None)
        mon = getattr(self, "media_monitor", None)
        return {
            "model": str(current_asr_model()),
            "models": find_asr_models(),
            "mic": current_mic_device(),
            "mics": list_input_devices(),
            "label": lst.recognizer.label if lst else "Kapalı",
            "device": lst.recognizer.device if lst else "cpu",
            "pause_on_media": bool(getattr(self, "pause_on_media", True)),
            "smart_vad": bool(getattr(self, "smart_vad", True)),
            "barge_in": bool(getattr(self, "barge_in", False)),
            "vad_active": bool(lst and getattr(lst, "vad_active", False)),
            "media_playing": bool(mon and mon.is_playing()),
            "active_mic": str(getattr(lst, "active_mic", "") if lst else ""),
            "mic_error": str(getattr(lst, "mic_error", "") if lst else ""),
        }

    def set_asr(
        self,
        model_dir: str = "",
        mic_device: str = "",
        pause_on_media: bool | None = None,
        smart_vad: bool | None = None,
        barge_in: bool | None = None,
    ) -> str:
        from zyros.voice.listener import current_mic_device
        from zyros.voice.speech import current_asr_model
        md_str = model_dir.strip()
        mp = Path(md_str) if md_str else None
        if mp and not (mp / "model.bin").is_file():
            return "Ses tanıma modeli bulunamadı (model.bin eksik)."
        old_model = current_asr_model()
        old_mic = current_mic_device()
        lst = getattr(self, "listener", None)
        live_changed = bool(lst and mp and mp.resolve() != lst.recognizer.model_dir.resolve())
        model_changed = bool(mp and (mp.resolve() != old_model.resolve() or live_changed))
        mic_norm = mic_device.strip()
        mic_changed = mic_norm != old_mic
        cur_pause = bool(getattr(self, "pause_on_media", True))
        cur_vad = bool(getattr(self, "smart_vad", True))
        cur_barge = bool(getattr(self, "barge_in", False))
        pause_changed = pause_on_media is not None and bool(pause_on_media) != cur_pause
        vad_changed = smart_vad is not None and bool(smart_vad) != cur_vad
        barge_changed = barge_in is not None and bool(barge_in) != cur_barge
        if not model_changed and not mic_changed and not pause_changed and not vad_changed and not barge_changed:
            return ""
        save_kw: dict[str, Any] = {}
        if model_changed and mp:
            save_kw["asr_model"] = str(mp)
        if mic_changed:
            save_kw["mic_device"] = mic_norm
        if pause_changed:
            save_kw["pause_on_media"] = bool(pause_on_media)
        if vad_changed:
            save_kw["smart_vad"] = bool(smart_vad)
        if barge_changed:
            save_kw["barge_in"] = bool(barge_in)
        prefs.save(**save_kw)
        notes: list[str] = []
        if model_changed and mp and lst:
            label = lst.reload_model(mp)
            self.ui("asr_label", {"label": label})
            notes.append(f"ASR: {label}")
        elif model_changed and mp and getattr(self, "voice_enabled", True):
            ok_lst, label_or_err = self._start_voice_listener(mp)
            notes.append(f"ASR: {label_or_err}" if ok_lst else f"ASR seçildi ({mp.name}), başlatılamadı: {label_or_err}")
        elif model_changed and mp:
            notes.append(f"ASR seçildi: {mp.name}")
        if mic_changed:
            if lst:
                lst.set_device(mic_norm)
            notes.append(f"Mikrofon: {mic_norm or 'Varsayılan'}")
        if pause_changed:
            self.pause_on_media = bool(pause_on_media)
            self._emit_mic_state()
            notes.append("Medya duraklatma: " + ("Açık" if self.pause_on_media else "Kapalı"))
        if vad_changed:
            self.smart_vad = bool(smart_vad)
            if lst:
                lst.set_smart_vad(self.smart_vad)
            notes.append("Silero VAD: " + ("Açık" if self.smart_vad else "Kapalı"))
        if barge_changed:
            self.barge_in = bool(barge_in)
            notes.append("Kulaklık/Araya girme: " + ("Açık" if self.barge_in else "Kapalı"))
        return " · ".join(notes)

    def system_prefs(self) -> dict[str, bool]:
        from zyros import tray
        return {
            "minimize_to_tray": saved_minimize_to_tray(),
            "autostart": tray.is_autostart_enabled(),
        }

    def set_system_prefs(self, minimize_to_tray: bool, autostart: bool, select_hotkey_enabled: bool | None = None) -> str:
        from zyros import tray
        save_kw: dict[str, Any] = {"minimize_to_tray": bool(minimize_to_tray)}
        if select_hotkey_enabled is not None:
            self.select_hotkey_enabled = bool(select_hotkey_enabled)
            save_kw["select_hotkey_enabled"] = self.select_hotkey_enabled
            try:
                import keyboard
                hk = getattr(self, "_select_hotkey", None)
                if hk is not None and not self.select_hotkey_enabled:
                    keyboard.remove_hotkey(hk)
                    self._select_hotkey = None
                elif hk is None and self.select_hotkey_enabled:
                    self._select_hotkey = keyboard.add_hotkey(settings.select_hotkey, self.on_select_hotkey)
            except Exception:
                pass
        prefs.save(**save_kw)
        auto_ok = tray.set_autostart(bool(autostart))
        parts = [
            "Tepsiye küçültme: " + ("Açık" if minimize_to_tray else "Kapalı"),
            "Otomatik başlatma: " + ("Açık" if auto_ok else "Kapalı"),
        ]
        if select_hotkey_enabled is not None:
            parts.append("Seç ve Sor kısayolu: " + ("Açık" if self.select_hotkey_enabled else "Kapalı"))
        return " · ".join(parts)

    def brain_info(self) -> dict[str, Any]:
        from zyros.brain.gemini import has_key
        from zyros.brain.local import current_llama_server, current_model, find_models
        srv = current_llama_server()
        configured = not isinstance(self.brain, UnconfiguredBrain)
        choice = self.brain_choice or saved_brain()
        active_model = str(getattr(self.brain, "model_path", "")) if (configured and choice == "local") else ""
        return {"choice": choice, "configured": configured,
                "error": str(getattr(self.brain, "reason", "") or ""),
                "active_model": active_model, "gemini_key": has_key(),
                "local_model": str(current_model()), "models": find_models(),
                "llama_server": str(srv), "llama_server_ready": srv.is_file(),
                "tts": self.tts_info(), "asr": self.asr_info(),
                "system": {
                    **self.system_prefs(),
                    "select_hotkey_enabled": bool(getattr(self, "select_hotkey_enabled", True)),
                    "select_hotkey": settings.select_hotkey,
                },
                "version": __version__}

    def dependency_status(self) -> list[dict[str, Any]]:
        from zyros import setup_deps
        return setup_deps.dependency_status()

    def complete_setup(self) -> dict[str, Any]:
        prefs.save(setup_completed=True)
        return {"ok": True, "deps": self.dependency_status()}

    def install_dependency(self, dep_id: str) -> dict[str, Any]:
        did = str(dep_id or "").strip().lower()
        if did in ("webview2", "vcredist"):
            from zyros import setup_deps
            lock = getattr(self, "_asset_dl_lock", None)
            if lock is not None and not lock.acquire(blocking=False):
                return {"ok": False, "message": "Zaten başka bir kurulum sürüyor, lütfen bekleyin.", "deps": self.dependency_status()}
            ev = getattr(self, "_asset_dl_cancel", None)
            if ev is not None:
                ev.clear()
            try:
                def report(pct: int, text: str) -> None:
                    self.ui("setup_progress", {"id": did, "state": "downloading", "percent": pct, "text": text})
                msg = setup_deps.install_system_dep(did, on_progress=report, cancel_event=ev)
                self.ui("setup_progress", {"id": did, "state": "done", "percent": 100, "text": msg})
                return {"ok": True, "message": msg, "deps": self.dependency_status()}
            except Exception as exc:
                err = f"Kurulum başarısız: {exc}"
                self.ui("setup_progress", {"id": did, "state": "error", "percent": 0, "text": err})
                return {"ok": False, "message": err, "deps": self.dependency_status()}
            finally:
                if lock is not None:
                    lock.release()
        if did == "llama_server":
            res = self.download_llama_server()
        elif did in ("gemma4_e4b", "gemma4_12b"):
            res = self.download_local_model(did)
        elif did in ("whisper_small", "whisper_turbo"):
            res = self.download_asr_model(did)
        elif did in ("lessac", "fahrettin", "fettah", "dfki"):
            res = self.download_piper_voice(did)
        else:
            return {"ok": False, "message": f"Bilinmeyen bağımlılık: {dep_id}", "deps": self.dependency_status()}
        res["deps"] = self.dependency_status()
        return res

    def check_updates(self) -> dict[str, Any]:
        from zyros import updater
        info = updater.check_for_update()
        if info.get("available"):
            self._pending_update = info
            self.ui("update_available", info)
        return info

    def install_update(self, update_info: dict[str, Any] | None = None) -> dict[str, Any]:
        from zyros import updater
        from zyros.config import IS_FROZEN
        from zyros.downloads import DownloadCancelled
        info = update_info or getattr(self, "_pending_update", None) or updater.check_for_update()
        if not info.get("available"):
            return {"ok": False, "message": info.get("message") or "Yeni güncelleme yok."}
        lock = getattr(self, "_asset_dl_lock", None)
        if lock is not None and not lock.acquire(blocking=False):
            return {"ok": False, "message": "Zaten başka bir indirme sürüyor, lütfen bekleyin."}
        ev = getattr(self, "_asset_dl_cancel", None)
        if ev is not None:
            ev.clear()
        try:
            if getattr(self, "_restarting", False):
                return {"ok": False, "message": "Zyros yeniden başlatılıyor."}
            def report(pct: int, text: str) -> None:
                self.ui("update_progress", {"state": "downloading", "percent": pct, "text": text})
            pkg_path = updater.download_update(info, on_progress=report, cancel_event=ev)
            restart = bool(pkg_path.suffix.lower() == ".exe" or IS_FROZEN)
            with self._queue_lock:
                if self.busy.locked() or self._queue:
                    raise RuntimeError("Önce görevlerin bitmesini bekleyin.")
                msg = updater.launch_update_installer(pkg_path)
                self._restarting = restart
            self.ui("update_progress", {"state": "done", "percent": 100, "text": msg})
            return {"ok": True, "message": msg, "path": str(pkg_path), "restart": restart}
        except DownloadCancelled:
            msg = "Güncelleme indirmesi iptal edildi."
            self.ui("update_progress", {"state": "cancelled", "percent": 0, "text": msg})
            return {"ok": False, "cancelled": True, "message": msg}
        except Exception as exc:
            msg = f"Güncellenemedi: {exc}"
            self.ui("update_progress", {"state": "error", "percent": 0, "text": msg})
            return {"ok": False, "message": msg}
        finally:
            if lock is not None:
                lock.release()

    def cancel_asset_download(self) -> bool:
        ev = getattr(self, "_asset_dl_cancel", None)
        if ev is not None:
            ev.set()
            return True
        return False

    def _run_asset_download(self, scope: str, item_id: str, worker) -> dict[str, Any]:
        from zyros.downloads import DownloadCancelled
        lock = getattr(self, "_asset_dl_lock", None)
        if lock is not None and not lock.acquire(blocking=False):
            return {"ok": False, "message": "Zaten başka bir indirme sürüyor, lütfen bekleyin."}
        ev = getattr(self, "_asset_dl_cancel", None)
        if ev is not None:
            ev.clear()
        try:
            def report(pct: int, text: str) -> None:
                self.ui("asset_download", {
                    "scope": scope, "id": item_id, "state": "downloading",
                    "percent": pct, "text": text,
                })

            return worker(report, ev)
        except DownloadCancelled as exc:
            msg = str(exc) or "İndirme iptal edildi (kaldığı yerden devam edebilir)."
            self.ui("asset_download", {"scope": scope, "id": item_id, "state": "cancelled", "percent": 0, "text": msg})
            return {"ok": False, "cancelled": True, "message": msg, "info": self.brain_info()}
        except Exception as exc:
            msg = f"İndirilemedi: {exc}"
            self.ui("asset_download", {"scope": scope, "id": item_id, "state": "error", "percent": 0, "text": msg})
            return {"ok": False, "message": msg, "info": self.brain_info()}
        finally:
            if lock is not None:
                lock.release()

    def download_llama_server(self) -> dict[str, Any]:
        from zyros.brain.local import _stop_zyros_server, current_model
        from zyros.downloads import download_llama_server as _dl_llama

        def work(report, cancel_ev):
            was_local = (
                self.brain_choice == "local"
                and self.brain is not None
                and not isinstance(self.brain, UnconfiguredBrain)
            )
            if not self.busy.locked():
                if was_local:
                    self._close(self.brain)
                port = settings.llama_url.rsplit(":", 1)[-1].strip("/")
                _stop_zyros_server(port)
            exe_path = _dl_llama(on_progress=report, cancel_event=cancel_ev)
            note = f"llama-server kuruldu ({exe_path.parent.name})."
            mdl = current_model()
            if (was_local or isinstance(self.brain, UnconfiguredBrain)) and mdl.is_file() and not self.busy.locked():
                note = self.set_brain("local", local_model=str(mdl))
            self.ui("asset_download", {"scope": "local", "id": "llama_server", "state": "done", "percent": 100, "text": note})
            return {"ok": True, "message": note, "path": str(exe_path), "info": self.brain_info()}

        return self._run_asset_download("local", "llama_server", work)

    def download_local_model(self, model_id: str = "gemma4_e4b") -> dict[str, Any]:
        from zyros.brain.local import current_llama_server
        from zyros.downloads import download_local_model as _dl_model

        def work(report, cancel_ev):
            gguf_path = _dl_model(model_id, on_progress=report, cancel_event=cancel_ev)
            srv = current_llama_server()
            if srv.is_file() and not self.busy.locked():
                note = self.set_brain("local", local_model=str(gguf_path))
            elif srv.is_file():
                prefs.save(local_model=str(gguf_path))
                note = f"{gguf_path.name} indirildi ve seçildi."
            else:
                prefs.save(local_model=str(gguf_path))
                note = f"{gguf_path.name} indirildi. Çalıştırmak için 'llama-server Otomatik Kur' düğmesine bas."
            self.ui("asset_download", {"scope": "local", "id": model_id, "state": "done", "percent": 100, "text": note})
            return {"ok": True, "message": note, "path": str(gguf_path), "info": self.brain_info()}

        return self._run_asset_download("local", model_id, work)

    def download_asr_model(self, model_id: str = "whisper_small") -> dict[str, Any]:
        from zyros.downloads import download_asr_model as _dl_asr
        from zyros.voice.listener import Listener

        def work(report, cancel_ev):
            model_dir = _dl_asr(model_id, on_progress=report, cancel_event=cancel_ev)
            lst = getattr(self, "listener", None)
            if lst is not None:
                note = self.set_asr(model_dir=str(model_dir)) or f"ASR hazır: {lst.recognizer.label}"
            elif getattr(self, "voice_enabled", True):
                prefs.save(asr_model=str(model_dir))
                ok_lst, label_or_err = self._start_voice_listener(model_dir)
                note = (
                    f"Ses tanıma etkin: {label_or_err}"
                    if ok_lst
                    else f"ASR indirildi ({model_dir.name}), başlatılamadı: {label_or_err}"
                )
            else:
                prefs.save(asr_model=str(model_dir))
                note = f"ASR indirildi: {model_dir.name}"
            self.ui("asset_download", {"scope": "asr", "id": model_id, "state": "done", "percent": 100, "text": note})
            return {"ok": True, "message": note, "path": str(model_dir), "info": self.brain_info()}

        return self._run_asset_download("asr", model_id, work)

    # --- onay --------------------------------------------------------------

    def confirm(self, question: str) -> bool:
        """Silme/ödeme öncesi çağrılır (görev iş parçacığından). Ses veya HUD düğmesiyle yanıtlanır."""
        if getattr(getattr(self, "studio", None), "in_worker", False):
            return False
        self.input_lock.release()  # kullanıcı onay düğmesine basabilsin
        self._confirm_event.clear()
        self._confirm_result = False
        self._confirm_pending = True
        self.ui("confirm", {"question": question})
        if self.speaker:
            self.state("speaking")
            self.speaker.say(question + (" Say yes or no." if language.ENGLISH else " Evet veya hayır de."))
        self.state("confirm", "Onay bekleniyor")
        answered = self._confirm_event.wait(CONFIRM_TIMEOUT)
        self._confirm_pending = False
        self.ui("confirm_done", {"approved": answered and self._confirm_result})
        self.state("thinking", "Düşünüyorum")
        return answered and self._confirm_result

    def answer_confirmation(self, approved: bool) -> None:
        if self._confirm_pending:
            self._confirm_result = bool(approved)
            self._confirm_event.set()

    def shutdown(self) -> None:
        stopped = getattr(self, "_stopped", None)
        if stopped:
            if stopped.is_set():
                return
            stopped.set()
        self.cancel_task()
        if hasattr(self, "studio"):
            self.studio.pool.shutdown(wait=False, cancel_futures=True)
        if getattr(self, "center", None):
            with self._queue_lock:
                for job in self._queue:
                    self.center.discard(job.id, "interrupted")
                self._queue.clear()
            self.mobile.stop()
            self.awareness.close()
            self.routing.reset()
            self.knowledge.close()
        ducker = getattr(self, "ducker", None)
        if ducker is not None:
            self._ducked_state = False
            ducker.restore(force=True)
        mon = getattr(self, "media_monitor", None)
        if mon is not None and callable(getattr(mon, "stop", None)):
            mon.stop()
        if getattr(self, "listener", None):
            self.listener.stop()
        spk = getattr(self, "speaker", None)
        if spk:
            close_spk = getattr(spk, "close", None)
            if close_spk:
                close_spk()
            else:
                spk.stop()
        for attr in ("_hotkey", "_select_hotkey"):
            hotkey = getattr(self, attr, None)
            if hotkey is not None:
                try:
                    import keyboard
                    keyboard.remove_hotkey(hotkey)
                except Exception:
                    pass
                setattr(self, attr, None)
        mcp = getattr(self, "mcp", None)
        if mcp is not None:
            mcp.close_all()
        self._close(getattr(self, "brain", None))
        mem = getattr(self, "memory", None)
        if mem is not None:
            mem.close()

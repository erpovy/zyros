"""Zyros orkestratörü: ses, beyin, araçlar, hafıza, yetenekler ve HUD'u birbirine bağlar."""
from __future__ import annotations

import collections
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from zyros import prefs, vault
from zyros.brain.base import Brain
from zyros.config import settings
from zyros.inputlock import ESC_PRESSES, InputLock
from zyros.memory import Memory
from zyros.skills import BUILTIN_SKILLS_DIR, SkillManager
from zyros.tools import system as system_tools
from zyros.tools.registry import Registry
from zyros.voice.wake import is_yes, normalize, split_wake

log = logging.getLogger(__name__)

AWAKE_SECONDS = 10          # uyandıktan / yanıttan sonra uyandırma kelimesiz dinleme süresi
MAX_QUEUE = 16
CONFIRM_TIMEOUT = 45
TELEMETRY_SECONDS = 2
STOP_WORDS = {"dur", "sus", "yeter", "kes", "tamam dur", "sessiz ol"}
RESET_PHRASES = ("yeni konusma", "konuyu degistir", "sifirla")

UiSink = Callable[[str, dict[str, Any]], None]
BRAINS = ("local", "gemini", "claude")
MODES = ("approval", "live", "plan")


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


class Zyros:
    def __init__(self, ui: UiSink, voice: bool = True) -> None:
        self.ui = ui
        self.voice_enabled = voice
        self.registry = Registry()
        self.memory = Memory(settings.db_path)
        self.speaker = None
        self.listener = None
        self.brain: Brain | None = None
        self.brain_choice = ""
        self.awake_until = 0.0
        self.busy = threading.Lock()
        self._queue_lock = threading.Lock()
        self._queue: collections.deque[str] = collections.deque(maxlen=MAX_QUEUE)
        self._confirm_event = threading.Event()
        self._confirm_result = False
        self._confirm_pending = False
        self._state = "booting"
        self.mic_paused = False
        self.tts_muted = False
        self.mode = saved_mode()
        self.skills: SkillManager | None = None
        self._stopped = threading.Event()
        self._hotkey = None
        self.input_lock = InputLock(self._on_lock_change)
        self.registry.on_input = self.input_lock.acquire

    # --- başlatma --------------------------------------------------------

    def _boot_step(self, value: int, label: str, detail: str = "", ceil: int | None = None) -> None:
        payload: dict[str, Any] = {"value": int(value), "label": label, "detail": detail}
        if ceil is not None:
            payload["ceil"] = int(ceil)
        self.ui("boot_progress", payload)

    def boot(self) -> None:
        self._boot_step(6, "sistemler başlatılıyor", "Araçlar ve hafıza kaydediliyor", ceil=18)
        self.state("booting", "Sistemler başlatılıyor")
        system_tools.register(self.registry)
        self._register_vision()
        self.memory.register(self.registry)
        skills = SkillManager(settings.skills_dir, self.registry, self.confirm, builtin_root=BUILTIN_SKILLS_DIR)
        self.skills = skills
        skills.register_tools()
        learned = skills.load_all()
        self.ui("log", {"text": f"{len(self.registry.all())} araç hazır ({learned} öğrenilmiş yetenek)."})
        self._boot_step(22, "araçlar ve yetenekler hazır", f"{len(self.registry.all())} araç · {learned} yetenek", ceil=32)
        self.state("booting", "Beyin yükleniyor")
        self._boot_step(35, "yapay zeka beyni yükleniyor", "Model belleğe alınıyor…", ceil=68)
        choice = saved_brain()
        try:
            self.brain = build_brain(self.registry, self.memory, self.confirm, choice)
        except RuntimeError as exc:
            if choice == "local":
                raise
            self.ui("log", {"text": f"{exc} Yerel modele geçiyorum."})
            self.brain = build_brain(self.registry, self.memory, self.confirm, "local")
            choice = "local"
        self.brain_choice = choice
        self.ui("brain", {"label": self.brain.label, "kind": choice})
        self._boot_step(72, "beyin hazır", self.brain.label, ceil=76)
        if self.voice_enabled:
            self.state("booting", "Ses sistemleri yükleniyor")
            self._boot_step(76, "ses motoru yükleniyor", "Türkçe ses sentezi hazırlanıyor", ceil=82)
            from zyros.voice.listener import Listener
            from zyros.voice.speech import Speaker
            self.speaker = Speaker()
            self.ui("tts_label", {"label": self.speaker.label})
            self._boot_step(84, "konuşma tanıma yükleniyor", "Whisper ses tanıma modeli hazırlanıyor", ceil=94)
            self.listener = Listener(self.on_heard, lambda v: self.ui("mic", {"level": v}),
                                     lambda: self.mic_paused or self.speaker.speaking.is_set(),
                                     on_event=lambda payload: self.ui("dictation", payload))
            self.ui("asr_label", {"label": self.listener.recognizer.label})
            self.listener.start()
            self._bind_hotkey()
            self._boot_step(95, "ses sistemleri hazır", self.listener.recognizer.label, ceil=98)
        threading.Thread(target=self._idle_ticker, name="ticker", daemon=True).start()
        threading.Thread(target=self._telemetry_loop, name="telemetry", daemon=True).start()
        self._boot_step(98, "arayüz hazırlanıyor", "Geçmiş ve telemetri bağlanıyor")
        self.ui("setup", {"voice": self.voice_enabled, "hotkey": settings.hotkey, "mode": self.mode})
        self.ui("mode", {"mode": self.mode})
        self.ui("tts_state", {"muted": self.tts_muted})
        self.ui("history", {"messages": self.recent_messages(24)})
        self.state("idle", f"Hazır. '{settings.name}' diye seslen veya {settings.hotkey} kısayolunu kullan.")
        self._boot_step(100, "zyros hazır", self.brain.label)
        self.say(f"{settings.name} görev başında. Merhaba efendim.")

    def _bind_hotkey(self) -> None:
        try:
            import keyboard
            self._hotkey = keyboard.add_hotkey(settings.hotkey, self.wake)
        except Exception:
            log.exception("Kısayol tuşu bağlanamadı")

    # --- durum ve konuşma ---------------------------------------------------

    def state(self, name: str, text: str = "") -> None:
        self._state = name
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
                self.ui("telemetry", telemetry.snapshot(include_gpu=tick % 3 == 0))
            except Exception:
                log.debug("Telemetri alınamadı", exc_info=True)
            tick += 1
            if self._stopped.wait(TELEMETRY_SECONDS):
                break

    def set_mic_paused(self, paused: bool) -> None:
        self.mic_paused = bool(paused)
        self.ui("mic_state", {"paused": self.mic_paused})

    def set_tts_muted(self, muted: bool) -> None:
        self.tts_muted = bool(muted)
        if self.tts_muted and self.speaker:
            self.speaker.stop()
        self.ui("tts_state", {"muted": self.tts_muted})

    def memory_list(self) -> list[dict[str, Any]]:
        return [{"id": i, "text": t} for i, t in self.memory.facts()]

    def memory_add(self, text: str) -> list[dict[str, Any]]:
        self.memory.remember(text)
        return self.memory_list()

    def memory_delete(self, fact_id: int) -> list[dict[str, Any]]:
        self.memory.forget(int(fact_id))
        return self.memory_list()

    def skills_list(self) -> list[dict[str, Any]]:
        return self.skills.list_skills() if self.skills else []

    def skill_code(self, name: str) -> str:
        return self.skills.show_skill(name) if self.skills else ""

    def skill_delete(self, name: str) -> list[dict[str, Any]]:
        if self.skills:
            self.skills.delete_skill(name)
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
        awake = time.monotonic() < self.awake_until
        if not woke and not awake:
            self.ui("dictation", {"phase": "idle"})
            return  # uyandırma kelimesi yok, Zyros'a söylenmemiş
        command = rest if woke else text
        self.ui("heard", {"text": text})
        if not command:
            if self.speaker:
                self.speaker.say("Efendim?")
            self.wake()
            return
        self.awake_until = 0.0
        self.submit(command)

    @staticmethod
    def is_reset(command: str) -> bool:
        norm = normalize(command)
        return any(p in norm for p in RESET_PHRASES) and len(norm.split()) <= 3

    def cancel_queued(self, index: int = -1) -> list[str]:
        lock = getattr(self, "_queue_lock", None)
        if lock is None:
            return []
        with lock:
            if index < 0:
                self._queue.clear()
            elif 0 <= index < len(self._queue):
                items = list(self._queue)
                del items[index]
                self._queue = collections.deque(items, maxlen=MAX_QUEUE)
            snapshot = list(self._queue)
        self.ui("queue", {"items": snapshot})
        return snapshot

    def submit(self, command: str) -> None:
        """Sesli veya yazılı komutu arka planda çalıştırır; görev sürerken gelirse sıraya alır."""
        command = command.strip()
        if not command or not self.brain:
            return
        norm = normalize(command)
        if norm in STOP_WORDS:
            if self.speaker:
                self.speaker.stop()
            return
        with self._queue_lock:
            if self.busy.acquire(blocking=False):
                self.awake_until = 0.0
                started = True
                snapshot: list[str] = []
            else:
                started = False
                if self.is_reset(command):
                    self._queue.clear()
                    self._queue.append(command)
                elif len(self._queue) < MAX_QUEUE:
                    self._queue.append(command)
                snapshot = list(self._queue)
        if started:
            threading.Thread(target=self._run, args=(command,), name="task", daemon=True).start()
        else:
            self.ui("queue", {"items": snapshot})

    def set_mode(self, mode: str) -> str:
        if mode in MODES:
            self.mode = mode
            prefs.save(mode=mode)
            self.ui("mode", {"mode": mode})
        return getattr(self, "mode", "approval")

    def _apply_mode(self, command: str) -> str:
        mode = getattr(self, "mode", "approval")
        if mode == "plan":
            return ("[MOD: ÖNCE PLANLA — Önce yapacağın adımları kullanıcıya kısaca sun; "
                    "kullanıcı açıkça onay/devam vermeden sistem değiştiren araçları çalıştırma.]\n" + command)
        if mode == "live":
            return "[MOD: CANLI UYGULA — Gereksiz soru sormadan görev adımlarını doğrudan uygula.]\n" + command
        return command

    def _run(self, command: str) -> None:
        current: str | None = command
        stopped = getattr(self, "_stopped", None)
        try:
            while current is not None and not (stopped and stopped.is_set()):
                if self.is_reset(current):
                    if self.brain:
                        self.brain.reset()
                    self.say("Yeni bir sayfa açtım.")
                else:
                    self._execute_one(current)
                lock = getattr(self, "_queue_lock", None)
                if lock is None:
                    current = None
                    self.busy.release()
                    break
                with lock:
                    if self._queue and not (stopped and stopped.is_set()):
                        current = self._queue.popleft()
                        snapshot = list(self._queue)
                    else:
                        current = None
                        snapshot = []
                        self.busy.release()
                self.ui("queue", {"items": snapshot})
        except BaseException:
            lock = getattr(self, "_queue_lock", None)
            if lock is not None:
                with lock:
                    if self.busy.locked():
                        self.busy.release()
            elif self.busy.locked():
                self.busy.release()
            raise

    def _execute_one(self, command: str) -> None:
        speech_stream = None
        try:
            self.memory.log("user", command)
            self.ui("user", {"text": command})
            self.state("thinking", "Düşünüyorum")
            self.input_lock.reset()
            want_stream_tts = bool(self.speaker and not getattr(self, "tts_muted", False))
            speaking_started = False

            def on_stream_sentence(sent: str) -> None:
                nonlocal speaking_started
                if not speaking_started:
                    speaking_started = True
                    self.state("speaking")
                self.ui("reply_sentence", {"text": sent})

            def task_emit(event: str, data: dict[str, Any]) -> None:
                nonlocal speech_stream
                if event == "reply_delta":
                    piece = data.get("text") or ""
                    if not piece:
                        return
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
            reply = self.brain.respond(self._apply_mode(command), task_emit)
            self.ui("latency", {"ms": round((time.monotonic() - t0) * 1000)})
            self.input_lock.release()

            if speech_stream is not None:
                spoke_any = speech_stream.finish()
                if spoke_any:
                    self.ui("reply", {"text": reply, "streamed": True})
                    self.memory.log("zyros", reply)
                    self.state("idle")
                    return
            self.say(reply)
        except Exception as exc:
            if speech_stream is not None:
                try:
                    speech_stream.finish()
                except Exception:
                    pass
            log.exception("Görev hatası")
            self.say(f"Bir sorun çıktı: {type(exc).__name__}.")
        finally:
            self.input_lock.release()

    # --- ekranı görme -----------------------------------------------------------

    def _register_vision(self) -> None:
        from zyros import vision
        from zyros.tools.registry import Tool, schema
        area = {"type": "string", "enum": ["window", "screen"],
                "description": "window: Zyros dışındaki en öndeki pencere (varsayılan, okunaklı); screen: tüm ekran"}
        see = lambda prompt, image: self.brain.see(prompt, image)  # noqa: E731 - beyin çalışırken değişebilir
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
        self.registry.add(Tool(
            "click_element",
            "Ekrandaki bir öğeyi (düğme, şarkı, sekme, bağlantı, metin) otomatik bulup doğrudan tıklar "
            "(UIA → OCR → görsel). Çift tıklamak için clicks=2 ver.",
            schema({"target": {"type": "string"}, "area": area,
                    "clicks": {"type": "integer"}, "button": {"type": "string"}}, ["target"]),
            lambda target, area="window", clicks=1, button="left": vision.click_element(
                see, target, area, clicks, button),
            scan_args=True, dynamic_risks=system_tools._active_window_risk, uses_input=True))
        self.registry.add(Tool(
            "type_into",
            "Ekrandaki bir arama/metin kutusunu bulur, tıklar, temizler, metni yazar ve submit=true ise Enter'a basar. "
            "Uygulama içi arama ve mesaj yazma için ilk tercih.",
            schema({"target": {"type": "string"}, "text": {"type": "string"},
                    "submit": {"type": "boolean"}, "clear": {"type": "boolean"}, "area": area}, ["target", "text"]),
            lambda target, text, submit=False, clear=True, area="window": vision.type_into(
                see, target, text, submit, clear, area),
            scan_args=True, dynamic_risks=system_tools._active_window_risk, uses_input=True))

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
        from zyros.brain.local import current_model
        if choice not in BRAINS:
            return "Bilinmeyen beyin seçimi."
        model = Path(local_model) if local_model else None
        if model and (model.suffix.lower() != ".gguf" or not model.is_file()):
            return "Model dosyası bulunamadı (.gguf olmalı)."
        if not self.busy.acquire(blocking=False):
            return "Görev sürerken beyin değiştirilemez."
        try:
            if api_key.strip():
                from zyros.brain.gemini import KEY_NAME
                vault.put(KEY_NAME, api_key)
            old_model = current_model()
            if model:
                prefs.save(local_model=str(model))
            model_changed = choice == "local" and model is not None and model.resolve() != old_model.resolve()
            if choice == self.brain_choice and not model_changed:  # anahtar her çağrıda okunur
                save_brain(choice)
                return f"Kaydedildi. Beyin: {self.brain.label}"
            return self._swap_brain(choice, old_model, restore_model=model is not None)
        except Exception as exc:
            log.error("Beyin değiştirilemedi: %s", type(exc).__name__)
            return f"Değiştirilemedi: {exc}" if isinstance(exc, RuntimeError) else "Değiştirilemedi."
        finally:
            self.busy.release()

    def _swap_brain(self, choice: str, old_model: Path, restore_model: bool = False) -> str:
        """Yeni beyni kurar. Yerel→yerel model değişiminde aynı port için önce eski sunucu kapatılır;
        yeni model açılamazsa eski model geri yüklenir."""
        old = self.brain
        closed_first = choice == "local" and self.brain_choice == "local"
        if closed_first:
            self._close(old)
        try:
            new = build_brain(self.registry, self.memory, self.confirm, choice)
        except Exception:
            if restore_model or closed_first:
                prefs.save(local_model=str(old_model))
            if closed_first:
                self.brain = build_brain(self.registry, self.memory, self.confirm, "local")
            raise
        if not closed_first:
            self._close(old)
        self.brain, self.brain_choice = new, choice
        save_brain(choice)
        self.ui("brain", {"label": new.label, "kind": choice})
        return f"Beyin: {new.label}"

    @staticmethod
    def _close(brain: Brain | None) -> None:
        close = getattr(brain, "close", None)
        if close:
            close()

    def tts_info(self) -> dict[str, Any]:
        from zyros.voice.speech import current_piper_voice, current_tts_engine, find_piper_voices, zonos_available
        spk = getattr(self, "speaker", None)
        return {
            "engine": current_tts_engine(),
            "voice": str(current_piper_voice()),
            "voices": find_piper_voices(),
            "zonos_ready": zonos_available(),
            "label": spk.label if spk else "Kapalı",
        }

    def set_tts(self, engine: str, voice_path: str = "") -> str:
        from zyros.voice.speech import TTS_ENGINES, zonos_available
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
        if eng == "zonos3" and not zonos_available():
            return "ZONOS3-Mini seçildi (sunucu kapalıyken otomatik Piper yedeklemesi çalışır)."
        return f"Ses: {spk.label if spk else eng}"

    def asr_info(self) -> dict[str, Any]:
        from zyros.voice.listener import current_mic_device, list_input_devices
        from zyros.voice.speech import current_asr_model, find_asr_models
        lst = getattr(self, "listener", None)
        return {
            "model": str(current_asr_model()),
            "models": find_asr_models(),
            "mic": current_mic_device(),
            "mics": list_input_devices(),
            "label": lst.recognizer.label if lst else "Kapalı",
            "device": lst.recognizer.device if lst else "cpu",
        }

    def set_asr(self, model_dir: str = "", mic_device: str = "") -> str:
        from zyros.voice.listener import current_mic_device
        from zyros.voice.speech import current_asr_model
        md_str = model_dir.strip()
        mp = Path(md_str) if md_str else None
        if mp and not (mp / "model.bin").is_file():
            return "Ses tanıma modeli bulunamadı (model.bin eksik)."
        old_model = current_asr_model()
        old_mic = current_mic_device()
        model_changed = bool(mp and mp.resolve() != old_model.resolve())
        mic_norm = mic_device.strip()
        mic_changed = mic_norm != old_mic
        if not model_changed and not mic_changed:
            return ""
        save_kw: dict[str, Any] = {}
        if model_changed and mp:
            save_kw["asr_model"] = str(mp)
        if mic_changed:
            save_kw["mic_device"] = mic_norm
        prefs.save(**save_kw)
        notes: list[str] = []
        lst = getattr(self, "listener", None)
        if model_changed and mp and lst:
            label = lst.reload_model(mp)
            self.ui("asr_label", {"label": label})
            notes.append(f"ASR: {label}")
        elif model_changed and mp:
            notes.append(f"ASR seçildi: {mp.name}")
        if mic_changed:
            if lst:
                lst.set_device(mic_norm)
            notes.append(f"Mikrofon: {mic_norm or 'Varsayılan'}")
        return " · ".join(notes)

    def brain_info(self) -> dict[str, Any]:
        from zyros.brain.gemini import has_key
        from zyros.brain.local import current_model, find_models
        return {"choice": self.brain_choice, "gemini_key": has_key(),
                "local_model": str(current_model()), "models": find_models(),
                "tts": self.tts_info(), "asr": self.asr_info()}

    # --- onay --------------------------------------------------------------

    def confirm(self, question: str) -> bool:
        """Silme/ödeme öncesi çağrılır (görev iş parçacığından). Ses veya HUD düğmesiyle yanıtlanır."""
        self.input_lock.release()  # kullanıcı onay düğmesine basabilsin
        self._confirm_event.clear()
        self._confirm_result = False
        self._confirm_pending = True
        self.ui("confirm", {"question": question})
        if self.speaker:
            self.state("speaking")
            self.speaker.say(question + " Evet veya hayır de.")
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
        q_lock = getattr(self, "_queue_lock", None)
        if q_lock is not None:
            with q_lock:
                self._queue.clear()
        if getattr(self, "input_lock", None):
            self.input_lock.release()
        if getattr(self, "_confirm_pending", False):
            self._confirm_pending = False
            self._confirm_result = False
            self._confirm_event.set()
        hotkey = getattr(self, "_hotkey", None)
        if hotkey is not None:
            try:
                import keyboard
                keyboard.remove_hotkey(hotkey)
            except Exception:
                pass
            self._hotkey = None
        if getattr(self, "listener", None):
            self.listener.stop()
        if getattr(self, "speaker", None):
            self.speaker.stop()
        self._close(getattr(self, "brain", None))
        mem = getattr(self, "memory", None)
        if mem is not None:
            mem.close()

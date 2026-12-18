"""Mikrofonu sürekli dinler, konuşma parçalarını ayırır (Silero/enerji VAD) ve metne çevirir."""
from __future__ import annotations

import collections
import logging
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from zyros import prefs
from zyros.voice import dialogue
from zyros.voice.speech import RATE, Recognizer

log = logging.getLogger(__name__)

FRAME = 480                 # 30 ms
PRE_ROLL_FRAMES = 17        # konuşma başlangıcından önce ~510 ms saklanır
START_FRAMES = 4            # 120 ms ses -> konuşma başladı
END_SILENCE_FRAMES = 27     # ~810 ms sessizlik -> konuşma bitti
MAX_FRAMES = 1000           # 30 sn üst sınır
IDLE_MAX_FRAMES = 400       # uyandırma beklerken ~12 sn üst sınır
MIN_SPEECH_FRAMES = 8       # 240 ms altı parçalar gürültü sayılır
DEAD_STREAM_SECONDS = 2.5   # bu sürede hiç kare gelmezse diğer mikrofona geçilir
ZERO_FRAME_LIMIT = 90       # arka arkaya ~2.7 sn salt sıfır kare gelirse sessiz/boş sanal hat sayılır

_LPF_CACHE: dict[int, np.ndarray] = {}
_SKIP_DEV_PREFIXES = (
    "microsoft ses", "birincil ses", "microsoft sound mapper", "primary sound capture",
)
_DEPRIORITIZE_DEV_TOKENS = (
    "stereo mix", "stereomiks", "stereo kar", "steam streaming",
    "vb-audio", "cable output", "voicemeeter", "oculus virtual", "virtual desktop",
)
_HOST_PRIORITY = ("windows directsound", "mme", "windows wasapi")


def is_mic_privacy_blocked() -> bool:
    """Windows mikrofon gizlilik izni (CapabilityAccessManager) kapalıysa True döndürür."""
    if os.name != "nt":
        return False
    try:
        import winreg
    except ImportError:
        return False
    subkeys = (
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone\NonPackaged",
    )
    for sub in subkeys:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, "Value")
                if str(val or "").strip().lower() == "deny":
                    return True
        except OSError:
            continue
    return False


def _is_virtual_loopback(name: str) -> bool:
    low = name.lower()
    return any(tok in low for tok in _DEPRIORITIZE_DEV_TOKENS)


def _lpf_kernel(src_rate: int) -> np.ndarray:
    cached = _LPF_CACHE.get(src_rate)
    if cached is not None:
        return cached
    taps = 11
    cutoff = min(0.49, 0.44 * RATE / max(src_rate, RATE))
    n = np.arange(taps, dtype=np.float64) - (taps - 1) / 2.0
    sinc = np.where(n == 0.0, 2.0 * cutoff, np.sin(2.0 * np.pi * cutoff * n) / (np.pi * np.where(n == 0.0, 1.0, n)))
    win = np.hanning(taps)
    kernel = (sinc * win).astype(np.float32)
    kernel /= float(np.sum(kernel))
    _LPF_CACHE[src_rate] = kernel
    return kernel


def resample_to_16k(frame: np.ndarray, src_rate: int, target_len: int = FRAME) -> np.ndarray:
    """Doğal mikrofon hızından örtüşmesiz biçimde 16 kHz çerçeveye indirger."""
    x = np.asarray(frame, dtype=np.float32).reshape(-1)
    if x.size == 0:
        return np.zeros(target_len, dtype=np.float32)
    if src_rate == RATE and x.size == target_len:
        return x
    if src_rate > RATE and x.size >= 11:
        x = np.convolve(x, _lpf_kernel(src_rate), mode="same").astype(np.float32)
    pos = np.linspace(0.0, x.size - 1, target_len)
    return np.interp(pos, np.arange(x.size), x).astype(np.float32)


def resample_chunk_to_16k(frame: np.ndarray, src_rate: int) -> np.ndarray:
    """Değişken uzunluklu ham mikrofon bloğunu doğru oranda 16 kHz'e örnekler."""
    x = np.asarray(frame, dtype=np.float32).reshape(-1)
    if x.size == 0:
        return np.zeros(0, dtype=np.float32)
    if src_rate == RATE:
        return x
    target_len = max(1, int(round(x.size * RATE / max(src_rate, 1))))
    return resample_to_16k(x, src_rate, target_len)


def _mixdown_mono(indata: np.ndarray) -> np.ndarray:
    """Çok kanallı girişi aktif kanalları kaybetmeden monoya birleştirir."""
    arr = np.asarray(indata, dtype=np.float32)
    if not arr.size:
        return np.empty(0, dtype=np.float32)
    if not np.isfinite(arr).all():
        arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    if arr.ndim == 1:
        return arr.copy()
    if arr.shape[1] == 1:
        return arr[:, 0].copy()
    peaks = np.max(np.abs(arr), axis=0)
    active = peaks > 1e-7
    if np.any(active) and not np.all(active):
        return arr[:, active].mean(axis=1).astype(np.float32)
    mono = arr.mean(axis=1)
    # Some stereo interfaces expose the same microphone in opposite polarity.
    if arr.shape[1] == 2 and np.max(np.abs(mono)) < 0.02 * peaks.max():
        return arr[:, int(peaks.argmax())].copy()
    return mono


def current_mic_device() -> str:
    return str(prefs.load().get("mic_device") or "")


def saved_pause_on_media() -> bool:
    return bool(prefs.load().get("pause_on_media", True))


def saved_smart_vad() -> bool:
    return bool(prefs.load().get("smart_vad", True))


def saved_barge_in() -> bool:
    return bool(prefs.load().get("barge_in", False))


def list_input_devices() -> list[dict[str, Any]]:
    """Kullanılabilir giriş cihazlarını host API önceliğine göre tekilleştirerek listeler."""
    try:
        import sounddevice as sd
        devices = sd.query_devices()
        apis = sd.query_hostapis()
    except Exception:
        return []
    best: dict[str, tuple[int, dict[str, Any]]] = {}
    for idx, dev in enumerate(devices):
        if int(dev.get("max_input_channels") or 0) <= 0:
            continue
        name = str(dev.get("name") or "").strip()
        low = name.lower()
        if not name or any(low.startswith(p) for p in _SKIP_DEV_PREFIXES):
            continue
        api_idx = int(dev.get("hostapi") or 0)
        api_name = str(apis[api_idx].get("name") or "").lower() if api_idx < len(apis) else ""
        prio = next((i for i, tag in enumerate(_HOST_PRIORITY) if tag in api_name), len(_HOST_PRIORITY))
        sr = int(round(float(dev.get("default_samplerate") or RATE)))
        entry = {"name": name, "index": idx, "samplerate": sr}
        prev = best.get(low)
        if prev is None or prio < prev[0]:
            best[low] = (prio, entry)
    return sorted([pair[1] for pair in best.values()], key=lambda e: (_is_virtual_loopback(e["name"]), e["index"]))


def resolve_mic_candidates(device_name: str = "") -> list[tuple[int | None, int, str]]:
    """Seçili mikrofon, varsayılan mikrofonun tüm sürücüleri ve diğer girişler için sıralı yedek listesi."""
    try:
        import sounddevice as sd
        devices = sd.query_devices()
        apis = sd.query_hostapis()
    except Exception:
        return [(None, RATE, "Sistem varsayılanı")]

    def _api_tag(dev: dict[str, Any]) -> tuple[int, str]:
        api_idx = int(dev.get("hostapi") or 0)
        api_name = str(apis[api_idx].get("name") or "").strip() if api_idx < len(apis) else ""
        low_api = api_name.lower()
        prio = next((i for i, tag in enumerate(_HOST_PRIORITY) if tag in low_api), len(_HOST_PRIORITY))
        short = "WASAPI" if "wasapi" in low_api else "DirectSound" if "directsound" in low_api else api_name or "Audio"
        return prio, short

    candidates: list[tuple[int | None, int, str]] = []
    seen_indices: set[int | None] = set()

    def _add(idx: int | None, sr: int, label: str) -> None:
        if idx in seen_indices:
            return
        seen_indices.add(idx)
        candidates.append((idx, max(8000, int(sr or RATE)), label))

    def _collect_matches(query: str) -> list[tuple[int, int, int, str]]:
        q = query.strip().lower()
        if not q:
            return []
        q_prefix = q[:24] if len(q) > 24 else q
        exact: list[tuple[int, int, int, str]] = []
        partial: list[tuple[int, int, int, str]] = []
        for idx, dev in enumerate(devices):
            if int(dev.get("max_input_channels") or 0) <= 0:
                continue
            name = str(dev.get("name") or "").strip()
            low = name.lower()
            if not name or any(low.startswith(p) for p in _SKIP_DEV_PREFIXES):
                continue
            prio, short = _api_tag(dev)
            sr = int(round(float(dev.get("default_samplerate") or RATE)))
            if low == q:
                exact.append((prio, idx, sr, f"{name} ({short})"))
            elif q in low or (len(q_prefix) >= 18 and low.startswith(q_prefix)):
                partial.append((prio, idx, sr, f"{name} ({short})"))
        return sorted(exact) + sorted(partial)

    target = device_name.strip().lower()
    if target:
        for _, idx, sr, label in _collect_matches(target):
            _add(idx, sr, label)

    def_name = ""
    try:
        info = sd.query_devices(kind="input")
        def_sr = int(round(float(info.get("default_samplerate") or RATE)))
        def_name = str(info.get("name") or "Sistem varsayılanı").strip()
        _add(None, def_sr, def_name or "Sistem varsayılanı")
    except Exception:
        _add(None, RATE, "Sistem varsayılanı")

    # Varsayılan cihazın diğer host API'lerini (DirectSound / MME / WASAPI) sanal cihazlardan önce ekle
    if def_name:
        for _, idx, sr, label in _collect_matches(def_name):
            _add(idx, sr, label)

    all_devs = list_input_devices()
    for virtual_flag in (False, True):
        for d in all_devs:
            if _is_virtual_loopback(str(d["name"])) != virtual_flag:
                continue
            _add(int(d["index"]), int(d["samplerate"] or RATE), str(d["name"]))

    return candidates or [(None, RATE, "Sistem varsayılanı")]


def resolve_mic_device(device_name: str = "") -> tuple[int | None, int]:
    """Seçili cihaz adına göre (device_index, native_samplerate) döndürür."""
    cands = resolve_mic_candidates(device_name)
    return cands[0][0], cands[0][1]


def _device_max_channels(sd: Any, dev_idx: int | None) -> int:
    try:
        info = sd.query_devices(kind="input") if dev_idx is None else sd.query_devices(dev_idx)
        return max(1, int(info.get("max_input_channels") or 1))
    except Exception:
        return 2


def _open_input_stream(sd: Any, dev_idx: int | None, native_rate: int, callback: Any) -> tuple[Any, int]:
    """Mono, stereo (2 ch) ve otomatik blocksize (0) dahil uyumlu InputStream açar."""
    max_ch = _device_max_channels(sd, dev_idx)
    ch_multi = min(max_ch, 2) if max_ch > 1 else 2
    block_native = max(1, round(native_rate * FRAME / RATE))

    attempts: list[tuple[int, int, int]] = [
        (native_rate, 1, block_native),
        (native_rate, ch_multi, block_native),
        (native_rate, 1, 0),
        (native_rate, ch_multi, 0),
    ]
    if native_rate != RATE:
        attempts.extend([
            (RATE, 1, FRAME),
            (RATE, ch_multi, 0),
        ])

    last_exc: Exception | None = None
    seen_cfg: set[tuple[int, int, int]] = set()
    for sr, ch, bs in attempts:
        cfg = (sr, ch, bs)
        if cfg in seen_cfg:
            continue
        seen_cfg.add(cfg)
        try:
            stream = sd.InputStream(
                device=dev_idx, samplerate=sr, channels=ch,
                dtype="float32", blocksize=bs, callback=callback,
            )
            return stream, sr
        except Exception as exc:
            last_exc = exc
            continue
    assert last_exc is not None
    raise last_exc


class SileroStreamVAD:
    """Silero VAD v6 (ONNX) üzerinde 16 kHz akış için durum korumalı insan sesi algılayıcı."""

    CHUNK_SAMPLES = 512
    CONTEXT_SAMPLES = 64

    def __init__(self, model_path: Path) -> None:
        import onnxruntime

        opts = onnxruntime.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.enable_cpu_mem_arena = False
        opts.log_severity_level = 4
        self._session = onnxruntime.InferenceSession(
            str(model_path),
            providers=["CPUExecutionProvider"],
            sess_options=opts,
        )
        self.reset()

    @classmethod
    def try_load(cls) -> SileroStreamVAD | None:
        try:
            import faster_whisper
            try:
                from faster_whisper.utils import get_assets_path
                assets_dir = Path(get_assets_path())
            except Exception:
                assets_dir = Path(faster_whisper.__file__).parent / "assets"
            model_path = assets_dir / "silero_vad_v6.onnx"
            if not model_path.is_file():
                log.debug("Silero VAD modeli bulunamadı: %s", model_path)
                return None
            return cls(model_path)
        except Exception as exc:
            log.warning("Silero VAD yüklenemedi; enerji tabanlı VAD kullanılacak (%s).", exc)
            return None

    def reset(self) -> None:
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._ctx = np.zeros((1, self.CONTEXT_SAMPLES), dtype=np.float32)
        self._buf = np.zeros(0, dtype=np.float32)
        self._last_prob = 0.0

    def __call__(self, frame: np.ndarray) -> float:
        arr = np.asarray(frame, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return self._last_prob
        # Düşük kazançlı laptop mikrofonlarında Silero'nun konuşmayı yakalaması için yalnızca zayıf sinyale yumuşak AGC
        peak = float(np.max(np.abs(arr)))
        if 0.0015 <= peak < 0.08:
            arr = np.clip(arr * min(8.0, 0.15 / peak), -1.0, 1.0)
        self._buf = arr if self._buf.size == 0 else np.concatenate([self._buf, arr])
        evaluated = False
        max_prob = 0.0
        while self._buf.size >= self.CHUNK_SAMPLES:
            chunk = self._buf[:self.CHUNK_SAMPLES].reshape(1, self.CHUNK_SAMPLES)
            self._buf = self._buf[self.CHUNK_SAMPLES:]
            inp = np.concatenate([self._ctx, chunk], axis=1)
            out, self._h, self._c = self._session.run(
                None,
                {"input": inp, "h": self._h, "c": self._c},
            )
            self._ctx = chunk[:, -self.CONTEXT_SAMPLES:]
            p = float(out.reshape(-1)[0])
            self._last_prob = p
            if not evaluated or p > max_prob:
                max_prob = p
            evaluated = True
        return max_prob if evaluated else self._last_prob


class Segmenter:
    """Ses çerçevelerinden konuşma parçaları üretir. Gürültü tabanı kendini ayarlar."""

    def __init__(
        self,
        vad: Callable[[np.ndarray], float] | None = None,
        vad_threshold: float = 0.55,
        neg_threshold: float | None = None,
        is_awake: Callable[[], bool] | None = None,
        is_tts_speaking: Callable[[], bool] | None = None,
    ) -> None:
        self.vad = vad
        self.vad_threshold = float(vad_threshold)
        self.neg_threshold = neg_threshold
        self.is_awake = is_awake
        self.is_tts_speaking = is_tts_speaking
        self.noise = 0.0025
        self.pre = collections.deque(maxlen=PRE_ROLL_FRAMES)
        self.frames: list[np.ndarray] = []
        self.loud = 0
        self.quiet = 0
        self.speech_frames = 0
        self.active = False

    def threshold(self) -> float:
        base = max(0.0018, self.noise * 1.35) if self.vad is not None else max(0.0035, self.noise * 2.4)
        if self.is_tts_speaking is not None and self.is_tts_speaking():
            return base * 2.2
        return base

    def _end_frames(self) -> int:
        frames = round(dialogue.profile.pause_ms / 30)
        if self.is_tts_speaking is not None and self.is_tts_speaking():
            return min(frames, 12)  # kısa "dur" komutlarında 360 ms
        if len(self.frames) > 150:
            return max(frames, END_SILENCE_FRAMES)  # uzun cümlede nefes payı
        return frames

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        level = float(np.sqrt(np.mean(frame * frame)))
        if self.vad is None:
            speaking = level > self.threshold()
            if not self.active:
                if not speaking:
                    self.noise = 0.995 * self.noise + 0.005 * min(level, 0.05)
                self.pre.append(frame)
                self.loud = self.loud + 1 if speaking else 0
                if self.loud >= START_FRAMES:
                    self.active, self.frames, self.quiet = True, list(self.pre), 0
                return None
            self.frames.append(frame)
            self.quiet = 0 if speaking else self.quiet + 1
            if self.quiet >= self._end_frames() or len(self.frames) >= MAX_FRAMES:
                frames, quiet = self.frames, self.quiet
                self.frames, self.active, self.loud, self.quiet = [], False, 0, 0
                self.pre.clear()
                if len(frames) - quiet >= MIN_SPEECH_FRAMES:
                    seg = np.concatenate(frames)
                    if float(np.max(np.abs(seg))) >= 0.008:
                        return seg
            return None

        prob = float(self.vad(frame))
        awake = bool(self.is_awake()) if self.is_awake is not None else False
        tts_speaking = bool(self.is_tts_speaking()) if self.is_tts_speaking is not None else False
        if tts_speaking:
            start_thresh = min(0.85, self.vad_threshold + 0.12)
        else:
            start_thresh = max(0.35, self.vad_threshold - 0.10) if awake else self.vad_threshold
        end_thresh = float(self.neg_threshold) if self.neg_threshold is not None else max(0.20, start_thresh - 0.18)
        if not self.active:
            speaking = (level > self.threshold()) and (prob >= start_thresh)
            if prob < end_thresh:
                self.noise = 0.97 * self.noise + 0.03 * min(level, 0.20)
            elif not speaking:
                self.noise = 0.995 * self.noise + 0.005 * min(level, 0.05)
            self.pre.append(frame)
            self.loud = self.loud + 1 if speaking else 0
            if self.loud >= START_FRAMES:
                self.active, self.frames, self.quiet, self.speech_frames = True, list(self.pre), 0, self.loud
            return None
        speaking = (level > max(0.0015, self.noise * 1.15)) and (prob >= end_thresh)
        self.frames.append(frame)
        if speaking:
            self.quiet = 0
            self.speech_frames += 1
        else:
            self.quiet += 1
        max_frames = MAX_FRAMES if awake else IDLE_MAX_FRAMES
        if self.quiet >= self._end_frames() or len(self.frames) >= max_frames:
            frames, quiet, speech_frames = self.frames, self.quiet, self.speech_frames
            self.frames, self.active, self.loud, self.quiet, self.speech_frames = [], False, 0, 0, 0
            self.pre.clear()
            if speech_frames >= MIN_SPEECH_FRAMES and (len(frames) - quiet) >= MIN_SPEECH_FRAMES:
                seg = np.concatenate(frames)
                if float(np.max(np.abs(seg))) >= 0.006:
                    return seg
        return None

    def reset(self) -> None:
        self.frames, self.active, self.loud, self.quiet, self.speech_frames = [], False, 0, 0, 0
        self.pre.clear()
        reset_vad = getattr(self.vad, "reset", None)
        if callable(reset_vad):
            reset_vad()


class Listener:
    def __init__(self, on_text: Callable[[str], None], on_level: Callable[[float], None],
                 is_muted: Callable[[], bool],
                 on_event: Callable[[dict[str, Any]], None] | None = None,
                 is_awake: Callable[[], bool] | None = None,
                 smart_vad: bool | None = None,
                 is_tts_speaking: Callable[[], bool] | None = None) -> None:
        self.on_text = on_text
        self.on_level = on_level
        self.is_muted = is_muted
        self.on_event = on_event
        self.is_awake = is_awake
        self.is_tts_speaking = is_tts_speaking
        self._smart_vad = saved_smart_vad() if smart_vad is None else bool(smart_vad)
        self._vad_reload = threading.Event()
        self.vad_active = False
        self.active_mic = ""
        self.mic_error = ""
        self.recognizer = Recognizer()
        self._device_name = current_mic_device()
        self._reopen = threading.Event()
        self._audio: queue.Queue[np.ndarray] = queue.Queue(maxsize=400)
        self._segments: queue.Queue[np.ndarray] = queue.Queue(maxsize=4)
        self._running = threading.Event()

    def set_smart_vad(self, enabled: bool) -> None:
        self._smart_vad = bool(enabled)
        self._vad_reload.set()

    def _make_segmenter(self) -> Segmenter:
        vad = SileroStreamVAD.try_load() if self._smart_vad else None
        self.vad_active = vad is not None
        try:
            return Segmenter(vad=vad, is_awake=self.is_awake, is_tts_speaking=self.is_tts_speaking)
        except TypeError:
            return Segmenter()

    def _invalidate_segments(self) -> None:
        self._segments = queue.Queue(maxsize=4)

    def set_device(self, device_name: str) -> None:
        self._device_name = device_name.strip()
        self._reopen.set()
        self._invalidate_segments()

    def reload_model(self, model_dir: Path) -> str:
        return self.recognizer.reload(model_dir)

    def _emit(self, payload: dict[str, Any]) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(payload)
        except Exception:
            log.debug("Dikte olayı gönderilemedi", exc_info=True)

    def start(self) -> None:
        if self._running.is_set():
            return
        self._invalidate_segments()
        self._running = threading.Event()
        self._running.set()
        threading.Thread(target=self._capture, args=(self._running,), name="mic", daemon=True).start()
        threading.Thread(target=self._transcribe, args=(self._running,), name="asr", daemon=True).start()

    def stop(self) -> None:
        self._running.clear()
        self.active_mic = ""

    def _capture(self, running: threading.Event | None = None) -> None:
        running = running or self._running
        import sounddevice as sd
        segmenter = self._make_segmenter()
        was_muted = False

        if is_mic_privacy_blocked():
            msg = "Windows Mikrofon gizlilik izni kapalı. Ayarlar -> Gizlilik ve güvenlik -> Mikrofon bölümünden masaüstü uygulamalarına izin verin."
            self.mic_error = msg
            log.warning(msg)
            self._emit({"phase": "mic_error", "message": msg})

        def callback(indata, _frames, _time, status) -> None:
            if status:
                log.debug("mikrofon: %s", status)
            if not running.is_set():
                return
            frame = _mixdown_mono(indata)
            if not frame.size:
                return
            try:
                self._audio.put_nowait(frame)
            except queue.Full:
                # Keep latency bounded if capture processing falls behind.
                try:
                    self._audio.get_nowait()
                    self._audio.put_nowait(frame)
                except (queue.Empty, queue.Full):
                    pass

        candidates = resolve_mic_candidates(self._device_name)
        cand_idx = 0
        zero_tried: set[int | None] = set()
        open_failures = 0
        error_notified = False

        while running.is_set():
            segmenter.reset()
            if self._reopen.is_set():
                self._reopen.clear()
                self.active_mic = ""
                self._emit({"phase": "mic_reconnecting"})
                candidates = resolve_mic_candidates(self._device_name)
                cand_idx = 0
                zero_tried.clear()
                open_failures = 0
                error_notified = False
            while not self._audio.empty():
                try:
                    self._audio.get_nowait()
                except queue.Empty:
                    break
            dev_idx, native_rate, dev_label = candidates[cand_idx % len(candidates)]
            try:
                stream, active_rate = _open_input_stream(sd, dev_idx, native_rate, callback)
                with stream:
                    awaiting_frame = True
                    last_frame = time.monotonic()
                    got_nonzero = False
                    zero_frames = 0
                    pcm_buf = np.zeros(0, dtype=np.float32)
                    while running.is_set() and not self._reopen.is_set():
                        try:
                            raw_frame = self._audio.get(timeout=0.5)
                        except queue.Empty:
                            if not running.is_set() or self._reopen.is_set():
                                break
                            if time.monotonic() - last_frame >= DEAD_STREAM_SECONDS:
                                if len(candidates) == 1:
                                    candidates = resolve_mic_candidates(self._device_name)
                                next_idx = (cand_idx + 1) % len(candidates)
                                next_label = candidates[next_idx][2]
                                log.warning("Mikrofon '%s' veri akışı vermedi; '%s' deneniyor.", dev_label, next_label)
                                self.active_mic = ""
                                self._invalidate_segments()
                                self._emit({"phase": "mic_fallback", "from": dev_label, "to": next_label})
                                cand_idx = next_idx
                                break
                            continue
                        if not raw_frame.size:
                            continue
                        if self._reopen.is_set() or not running.is_set():
                            break
                        last_frame = time.monotonic()
                        if awaiting_frame:
                            awaiting_frame = False
                            open_failures = 0
                            error_notified = False
                            self.active_mic = dev_label
                            self.mic_error = ""
                            self._emit({"phase": "mic_ready"})
                        if self._vad_reload.is_set():
                            self._vad_reload.clear()
                            segmenter = self._make_segmenter()
                        if self.is_muted():  # Zyros konuşurken, kapalıyken veya medya çalarken dinlemesin
                            if segmenter.active:
                                self._emit({"phase": "idle"})
                            if not was_muted:
                                self._invalidate_segments()
                                self.on_level(0.0)
                                was_muted = True
                            segmenter.reset()
                            pcm_buf = np.zeros(0, dtype=np.float32)
                            zero_frames = 0
                            continue
                        was_muted = False
                        frame_peak = float(np.max(np.abs(raw_frame))) if raw_frame.size else 0.0
                        if frame_peak > 0.0:
                            got_nonzero = True
                            zero_frames = 0
                        elif not got_nonzero:
                            zero_frames += 1
                            if zero_frames >= ZERO_FRAME_LIMIT and len(candidates) > 1 and dev_idx not in zero_tried:
                                zero_tried.add(dev_idx)
                                next_idx = next(
                                    (i for i, c in enumerate(candidates) if c[0] not in zero_tried),
                                    None,
                                )
                                if next_idx is not None:
                                    next_label = candidates[next_idx][2]
                                    log.warning("Mikrofon '%s' yalnızca sıfır örnek üretti; '%s' deneniyor.", dev_label, next_label)
                                    self.active_mic = ""
                                    self._invalidate_segments()
                                    self._emit({"phase": "mic_fallback", "from": dev_label, "to": next_label})
                                    cand_idx = next_idx
                                    break

                        resampled = resample_chunk_to_16k(raw_frame, active_rate)
                        if resampled.size == 0:
                            continue
                        pcm_buf = resampled if pcm_buf.size == 0 else np.concatenate([pcm_buf, resampled])
                        while pcm_buf.size >= FRAME and not self._reopen.is_set() and running.is_set():
                            frame = pcm_buf[:FRAME]
                            pcm_buf = pcm_buf[FRAME:]
                            if dialogue.profile.echo:
                                frame = dialogue.playback.reduce(frame)
                            self.on_level(min(1.0, float(np.sqrt(np.mean(frame * frame))) * 16))
                            was_active = segmenter.active
                            segment = segmenter.feed(frame)
                            if not was_active and segmenter.active:
                                self._emit({"phase": "listening"})
                            elif segment is not None and not self._reopen.is_set():
                                try:
                                    self._segments.put_nowait(segment)
                                except queue.Full:
                                    try:
                                        self._segments.get_nowait()
                                    except queue.Empty:
                                        pass
                                    try:
                                        self._segments.put_nowait(segment)
                                        log.info("Eski ses parçası atlandı, en güncel konuşma sıraya alındı.")
                                    except queue.Full:
                                        self._emit({"phase": "idle"})
                                        log.warning("Konuşma kuyruğu dolu, parça atlandı.")
                                        continue
                                self._emit({"phase": "transcribing"})
                            elif was_active and not segmenter.active:
                                self._emit({"phase": "idle"})
            except Exception as exc:
                log.exception("Mikrofon açılamadı (%s); yeniden denenecek.", dev_label)
                if not running.is_set():
                    return
                if self.active_mic:
                    self.active_mic = ""
                    self._invalidate_segments()
                    self._emit({"phase": "mic_reconnecting"})
                open_failures += 1
                self.mic_error = f"Mikrofon açılamadı ({dev_label}): {exc}"
                if open_failures >= len(candidates):
                    if not error_notified:
                        error_notified = True
                        self._emit({
                            "phase": "mic_error",
                            "message": f"Hiçbir mikrofon açılamadı ({exc}). Windows ses ayarlarını ve gizlilik izinlerini kontrol edin.",
                        })
                    candidates = resolve_mic_candidates(self._device_name)
                    open_failures = 0
                    time.sleep(3)
                elif len(candidates) > 1:
                    cand_idx = (cand_idx + 1) % len(candidates)
                    time.sleep(0.4)
                else:
                    time.sleep(3)

    def _transcribe(self, running: threading.Event | None = None) -> None:
        running = running or self._running
        while running.is_set():
            try:
                segments = self._segments
                segment = segments.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if self.is_muted() or segments is not self._segments or not running.is_set():
                    continue
                started = time.monotonic()
                text = self.recognizer.transcribe(segment)
                if self.is_muted() or segments is not self._segments or not running.is_set():
                    self._emit({"phase": "idle"})
                    continue
                if text:
                    dialogue.timings.recognition(started)
            except Exception:
                log.exception("Konuşma tanıma hatası")
                self._emit({"phase": "idle"})
                continue
            if text:
                try:
                    self.on_text(text)
                except Exception:
                    log.exception("Sesli komut işlenemedi")
                    self._emit({"phase": "idle"})
            else:
                self._emit({"phase": "idle"})


def run_mic_diagnostic(
    device_name: str = "",
    duration: float = 2.5,
    recognizer: Recognizer | None = None,
    playback: bool = True,
) -> dict[str, Any]:
    """Seçili mikrofonu kısa süreliğine test eder; seviye, sürücü ve örnek transkripsiyon döndürür."""
    privacy_blocked = is_mic_privacy_blocked()
    if privacy_blocked:
        return {
            "ok": False,
            "status": "blocked",
            "device": device_name or "Sistem varsayılanı",
            "driver": "-",
            "samplerate": 0,
            "peak": 0.0,
            "rms": 0.0,
            "db": -96.0,
            "vad_prob": 0.0,
            "privacy_blocked": True,
            "transcript": "",
            "advice": "Windows Mikrofon gizlilik izni kapalı. Ayarlar -> Gizlilik -> Mikrofon bölümünden izin verin.",
        }

    try:
        import sounddevice as sd
    except Exception as exc:
        return {
            "ok": False,
            "status": "error",
            "device": device_name or "Sistem varsayılanı",
            "driver": "-",
            "samplerate": 0,
            "peak": 0.0,
            "rms": 0.0,
            "db": -96.0,
            "vad_prob": 0.0,
            "privacy_blocked": False,
            "transcript": "",
            "advice": f"Ses kütüphanesi yüklenemedi: {exc}",
        }

    candidates = resolve_mic_candidates(device_name)
    chunks: list[np.ndarray] = []
    chosen_label = ""
    active_rate = RATE
    last_exc: Exception | None = None

    def _cb(indata, _frames, _time, _status) -> None:
        chunks.append(_mixdown_mono(indata))

    for dev_idx, native_rate, dev_label in candidates[:4]:
        chunks.clear()
        try:
            stream, active_rate = _open_input_stream(sd, dev_idx, native_rate, _cb)
            chosen_label = dev_label
            with stream:
                time.sleep(max(0.2, min(float(duration), 6.0)))
            if chunks:
                break
        except Exception as exc:
            last_exc = exc
            continue

    if not chunks:
        err_msg = str(last_exc or "Ses verisi alınamadı.")
        return {
            "ok": False,
            "status": "error",
            "device": chosen_label or device_name or "Sistem varsayılanı",
            "driver": "-",
            "samplerate": 0,
            "peak": 0.0,
            "rms": 0.0,
            "db": -96.0,
            "vad_prob": 0.0,
            "privacy_blocked": False,
            "transcript": "",
            "advice": f"Mikrofondan ses okunamadı ({err_msg}). Doğru mikrofonu seçip tekrar deneyin.",
        }

    raw_audio = np.concatenate(chunks)
    samples_16k = resample_chunk_to_16k(raw_audio, active_rate)
    peak = float(np.max(np.abs(samples_16k))) if samples_16k.size else 0.0
    rms = float(np.sqrt(np.mean(samples_16k * samples_16k))) if samples_16k.size else 0.0
    db = round(20.0 * float(np.log10(max(rms, 1e-5))), 1)

    driver = "WASAPI" if "WASAPI" in chosen_label else "DirectSound" if "DirectSound" in chosen_label else "MME/Varsayılan"
    vad_prob = 0.0
    vad = SileroStreamVAD.try_load()
    if vad is not None and samples_16k.size >= FRAME:
        for i in range(0, len(samples_16k) - FRAME + 1, FRAME):
            p = float(vad(samples_16k[i:i + FRAME]))
            if p > vad_prob:
                vad_prob = p

    if playback and peak >= 0.002 and hasattr(sd, "play"):
        try:
            sd.play(samples_16k, RATE, blocking=False)
        except Exception:
            pass

    transcript = ""
    if recognizer is not None and peak >= 0.004:
        try:
            transcript = recognizer.transcribe(samples_16k) or ""
        except Exception as exc:
            log.debug("Mikrofon testi transkripsiyonu başarısız: %s", exc)

    if peak < 0.0015:
        status = "silent"
        advice = "Hiç ses algılanmadı. Mikrofonun fiziksel olarak susturulmadığından ve Windows ses düzeyinin açık olduğundan emin olun."
    elif peak < 0.015:
        status = "low"
        advice = "Ses düzeyi düşük. Mikrofon kazancını (gain) artırabilir veya konuşurken biraz daha yaklaşabilirsiniz."
    else:
        status = "ok"
        advice = "Mikrofon sağlıklı çalışıyor ve ses net alınıyor."

    return {
        "ok": status in ("ok", "low"),
        "status": status,
        "device": chosen_label or "Sistem varsayılanı",
        "driver": driver,
        "samplerate": int(active_rate),
        "peak": round(peak, 4),
        "rms": round(rms, 4),
        "db": db,
        "vad_prob": round(vad_prob, 2),
        "privacy_blocked": False,
        "transcript": transcript,
        "advice": advice,
    }

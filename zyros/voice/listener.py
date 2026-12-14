"""Mikrofonu sürekli dinler, konuşma parçalarını ayırır (enerji tabanlı VAD) ve metne çevirir."""
from __future__ import annotations

import collections
import logging
import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from zyros import prefs
from zyros.voice.speech import RATE, Recognizer

log = logging.getLogger(__name__)

FRAME = 480                 # 30 ms
PRE_ROLL_FRAMES = 17        # konuşma başlangıcından önce ~510 ms saklanır
START_FRAMES = 4            # 120 ms ses -> konuşma başladı
END_SILENCE_FRAMES = 27     # ~810 ms sessizlik -> konuşma bitti
MAX_FRAMES = 1000           # 30 sn üst sınır
MIN_SPEECH_FRAMES = 8       # 240 ms altı parçalar gürültü sayılır
DEAD_STREAM_SECONDS = 2.5   # bu sürede hiç kare gelmezse diğer mikrofona geçilir
ZERO_FRAME_LIMIT = 90       # arka arkaya ~2.7 sn salt sıfır kare gelirse sessiz/boş sanal hat sayılır

_LPF_CACHE: dict[int, np.ndarray] = {}
_SKIP_DEV_PREFIXES = (
    "microsoft ses", "birincil ses", "microsoft sound mapper", "primary sound capture",
)
_HOST_PRIORITY = ("windows directsound", "mme", "windows wasapi")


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


def current_mic_device() -> str:
    return str(prefs.load().get("mic_device") or "")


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
    return [pair[1] for pair in best.values()]


def resolve_mic_candidates(device_name: str = "") -> list[tuple[int | None, int, str]]:
    """Seçili mikrofon, diğer sürücüler ve sistem varsayılanı için sıralı yedek listesi döndürür."""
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

    target = device_name.strip().lower()
    if target:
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
            if low == target:
                exact.append((prio, idx, sr, f"{name} ({short})"))
            elif target in low:
                partial.append((prio, idx, sr, f"{name} ({short})"))
        for _, idx, sr, label in sorted(exact) + sorted(partial):
            _add(idx, sr, label)

    try:
        info = sd.query_devices(kind="input")
        def_sr = int(round(float(info.get("default_samplerate") or RATE)))
        def_name = str(info.get("name") or "Sistem varsayılanı").strip()
        _add(None, def_sr, def_name or "Sistem varsayılanı")
    except Exception:
        _add(None, RATE, "Sistem varsayılanı")

    for d in list_input_devices():
        _add(int(d["index"]), int(d["samplerate"] or RATE), str(d["name"]))

    return candidates or [(None, RATE, "Sistem varsayılanı")]


def resolve_mic_device(device_name: str = "") -> tuple[int | None, int]:
    """Seçili cihaz adına göre (device_index, native_samplerate) döndürür."""
    cands = resolve_mic_candidates(device_name)
    return cands[0][0], cands[0][1]


class Segmenter:
    """Ses çerçevelerinden konuşma parçaları üretir. Gürültü tabanı kendini ayarlar."""

    def __init__(self) -> None:
        self.noise = 0.004
        self.pre = collections.deque(maxlen=PRE_ROLL_FRAMES)
        self.frames: list[np.ndarray] = []
        self.loud = 0
        self.quiet = 0
        self.active = False

    def threshold(self) -> float:
        return max(0.007, self.noise * 3.0)

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        level = float(np.sqrt(np.mean(frame * frame)))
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
        if self.quiet >= END_SILENCE_FRAMES or len(self.frames) >= MAX_FRAMES:
            frames, quiet = self.frames, self.quiet
            self.frames, self.active, self.loud, self.quiet = [], False, 0, 0
            self.pre.clear()
            if len(frames) - quiet >= MIN_SPEECH_FRAMES:
                seg = np.concatenate(frames)
                if float(np.max(np.abs(seg))) >= 0.015:
                    return seg
        return None

    def reset(self) -> None:
        self.frames, self.active, self.loud, self.quiet = [], False, 0, 0
        self.pre.clear()


class Listener:
    def __init__(self, on_text: Callable[[str], None], on_level: Callable[[float], None],
                 is_muted: Callable[[], bool],
                 on_event: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.on_text = on_text
        self.on_level = on_level
        self.is_muted = is_muted
        self.on_event = on_event
        self.recognizer = Recognizer()
        self._device_name = current_mic_device()
        self._reopen = threading.Event()
        self._audio: queue.Queue[np.ndarray] = queue.Queue(maxsize=400)
        self._segments: queue.Queue[np.ndarray] = queue.Queue(maxsize=4)
        self._running = threading.Event()

    def set_device(self, device_name: str) -> None:
        self._device_name = device_name.strip()
        self._reopen.set()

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
        self._running.set()
        threading.Thread(target=self._capture, name="mic", daemon=True).start()
        threading.Thread(target=self._transcribe, name="asr", daemon=True).start()

    def stop(self) -> None:
        self._running.clear()

    def _capture(self) -> None:
        import sounddevice as sd
        segmenter = Segmenter()

        def callback(indata, _frames, _time, status) -> None:
            if status:
                log.debug("mikrofon: %s", status)
            try:
                self._audio.put_nowait(indata[:, 0].copy())
            except queue.Full:
                pass

        candidates = resolve_mic_candidates(self._device_name)
        cand_idx = 0
        zero_tried: set[int | None] = set()

        while self._running.is_set():
            if self._reopen.is_set():
                self._reopen.clear()
                candidates = resolve_mic_candidates(self._device_name)
                cand_idx = 0
                zero_tried.clear()
            while not self._audio.empty():
                try:
                    self._audio.get_nowait()
                except queue.Empty:
                    break
            dev_idx, native_rate, dev_label = candidates[cand_idx % len(candidates)]
            try:
                active_rate = native_rate
                blocksize = max(1, round(active_rate * FRAME / RATE))
                try:
                    stream = sd.InputStream(device=dev_idx, samplerate=active_rate, channels=1,
                                            dtype="float32", blocksize=blocksize, callback=callback)
                except Exception:
                    if active_rate == RATE:
                        raise
                    active_rate = RATE
                    stream = sd.InputStream(device=dev_idx, samplerate=RATE, channels=1,
                                            dtype="float32", blocksize=FRAME, callback=callback)
                with stream:
                    opened_at = time.monotonic()
                    got_frame = False
                    zero_frames = 0
                    while self._running.is_set() and not self._reopen.is_set():
                        try:
                            raw_frame = self._audio.get(timeout=0.5)
                        except queue.Empty:
                            if not got_frame and (time.monotonic() - opened_at) >= DEAD_STREAM_SECONDS and len(candidates) > 1:
                                next_idx = (cand_idx + 1) % len(candidates)
                                next_label = candidates[next_idx][2]
                                log.warning("Mikrofon '%s' veri akışı vermedi; '%s' deneniyor.", dev_label, next_label)
                                self._emit({"phase": "mic_fallback", "from": dev_label, "to": next_label})
                                cand_idx = next_idx
                                break
                            continue
                        got_frame = True
                        if self.is_muted():  # Zyros konuşurken kendi sesini duymasın
                            if segmenter.active:
                                self._emit({"phase": "idle"})
                            segmenter.reset()
                            zero_frames = 0
                            continue
                        if float(np.max(np.abs(raw_frame))) == 0.0:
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
                                    self._emit({"phase": "mic_fallback", "from": dev_label, "to": next_label})
                                    cand_idx = next_idx
                                    break
                        else:
                            zero_frames = 0
                        frame = resample_to_16k(raw_frame, active_rate, FRAME)
                        self.on_level(min(1.0, float(np.sqrt(np.mean(frame * frame))) * 12))
                        was_active = segmenter.active
                        segment = segmenter.feed(frame)
                        if not was_active and segmenter.active:
                            self._emit({"phase": "listening"})
                        elif segment is not None:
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
            except Exception:
                log.exception("Mikrofon açılamadı (%s); yeniden denenecek.", dev_label)
                if len(candidates) > 1:
                    cand_idx = (cand_idx + 1) % len(candidates)
                    time.sleep(0.5)
                else:
                    time.sleep(3)

    def _transcribe(self) -> None:
        while self._running.is_set():
            try:
                segment = self._segments.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                text = self.recognizer.transcribe(segment)
            except Exception:
                log.exception("Konuşma tanıma hatası")
                self._emit({"phase": "idle"})
                continue
            if text:
                self.on_text(text)
            else:
                self._emit({"phase": "idle"})

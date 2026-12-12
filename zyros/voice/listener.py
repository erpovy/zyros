"""Mikrofonu sürekli dinler, konuşma parçalarını ayırır (enerji tabanlı VAD) ve metne çevirir."""
from __future__ import annotations

import collections
import logging
import queue
import threading
import time
from typing import Callable

import numpy as np

from zyros.voice.speech import RATE, Recognizer

log = logging.getLogger(__name__)

FRAME = 480                 # 30 ms
PRE_ROLL_FRAMES = 10        # konuşma başlangıcından önce 300 ms saklanır
START_FRAMES = 5            # 150 ms ses -> konuşma başladı
END_SILENCE_FRAMES = 30     # 900 ms sessizlik -> konuşma bitti
MAX_FRAMES = 1000           # 30 sn üst sınır
MIN_SPEECH_FRAMES = 10      # 300 ms altı parçalar gürültü sayılır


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
        return max(0.012, self.noise * 3.0)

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
                return np.concatenate(frames)
        return None

    def reset(self) -> None:
        self.frames, self.active, self.loud, self.quiet = [], False, 0, 0
        self.pre.clear()


class Listener:
    def __init__(self, on_text: Callable[[str], None], on_level: Callable[[float], None],
                 is_muted: Callable[[], bool]) -> None:
        self.on_text = on_text
        self.on_level = on_level
        self.is_muted = is_muted
        self.recognizer = Recognizer()
        self._audio: queue.Queue[np.ndarray] = queue.Queue(maxsize=400)
        self._segments: queue.Queue[np.ndarray] = queue.Queue(maxsize=8)
        self._running = threading.Event()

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

        while self._running.is_set():
            try:
                with sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=FRAME, callback=callback):
                    while self._running.is_set():
                        try:
                            frame = self._audio.get(timeout=0.5)
                        except queue.Empty:
                            continue
                        if self.is_muted():  # Zyros konuşurken kendi sesini duymasın
                            segmenter.reset()
                            continue
                        self.on_level(min(1.0, float(np.sqrt(np.mean(frame * frame))) * 12))
                        segment = segmenter.feed(frame)
                        if segment is not None:
                            try:
                                self._segments.put_nowait(segment)
                            except queue.Full:
                                log.warning("Konuşma kuyruğu dolu, parça atlandı.")
            except Exception:
                log.exception("Mikrofon açılamadı; 3 sn sonra yeniden denenecek.")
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
                continue
            if text:
                self.on_text(text)

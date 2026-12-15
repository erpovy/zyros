"""Canlı konuşma ayarları, yerel oynatma referansı ve son tur süreleri."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class VoiceProfile:
    style: str = "balanced"
    speed: int = 100
    volume: int = 90
    pause_ms: int = 570
    echo: bool = True

    def __post_init__(self):
        if self.style not in ("calm", "balanced", "lively"):
            raise ValueError("Ses tarzını seçin.")
        for value, low, high in ((self.speed, 75, 135), (self.volume, 10, 100), (self.pause_ms, 360, 1200)):
            if type(value) is not int or not low <= value <= high:
                raise ValueError("Ses ayarı izin verilen aralıkta değil.")
        if not isinstance(self.echo, bool):
            raise ValueError("Yankı ayarı açık veya kapalı olmalı.")

    def piper_options(self, base_length: float) -> dict[str, float]:
        length, noise, width = {
            "calm": (1.08, 0.52, 0.60),
            "balanced": (1.0, 0.667, 0.8),
            "lively": (0.96, 0.74, 0.89),
        }[self.style]
        return dict(length_scale=base_length * length * 100 / self.speed,
                    noise_scale=noise, noise_w_scale=width, volume=self.volume / 100)


class Timings:
    """Tüm değerler ms. ASR son çözülen söze, diğerleri son komuta aittir."""

    def __init__(self):
        self._lock = threading.Lock()
        self._start = None
        self._values = {}

    def start(self):
        with self._lock:
            self._start = time.monotonic()
            self._values = {"asr": self._values.get("asr")}

    def recognition(self, started: float):
        with self._lock:
            self._values["asr"] = round(1000 * (time.monotonic() - started))

    def mark(self, event: str):
        with self._lock:
            if self._start is not None and event not in self._values:
                self._values[event] = round(1000 * (time.monotonic() - self._start))
                if event == "complete":
                    self._start = None  # Daha sonraki bildirim seslerini bu tura yazma.

    def snapshot(self):
        with self._lock:
            return dict(self._values)


class PlaybackReference:
    """16 kHz çıkıştan kısa bir pencereyle gecikmeli hoparlör yankısını azaltır.

    Mikrofon verisi tutulmaz. Farklı gecikmelerde normalize çapraz korelasyon
    aranır. Yalnızca güçlü eşleşmenin izdüşümü çıkarılır, üst üste konuşan
    kullanıcının bağımsız sesi VAD'ye ulaşır.
    """

    RATE = 16000
    HISTORY = 9600  # 600 ms

    def __init__(self):
        self._lock = threading.Lock()
        self._pcm = np.empty(0, np.float32)
        self._until = 0

    def clear(self):
        with self._lock:
            self._pcm = np.empty(0, np.float32)
            self._until = 0

    def output(self, samples: np.ndarray, rate: int):
        if not samples.size or rate <= 0:
            return
        x = np.asarray(samples, np.float32).reshape(-1) / 32768.0
        if rate != self.RATE:
            count = round(x.size * self.RATE / rate)
            x = np.interp(np.arange(count) * rate / self.RATE, np.arange(x.size), x).astype(np.float32)
        with self._lock:
            now = time.monotonic()
            if now > self._until:
                self._pcm = x[-self.HISTORY:]
            else:
                self._pcm = np.concatenate((self._pcm, x))[-self.HISTORY:]
            self._until = now + self.HISTORY / self.RATE

    def reduce(self, frame: np.ndarray) -> np.ndarray:
        with self._lock:
            if not self._pcm.size:
                return frame
            if time.monotonic() > self._until:
                self._pcm = np.empty(0, np.float32)
                return frame
            ref = self._pcm
        n = frame.size
        if n < 80 or ref.size < n:
            return frame
        energy = float(np.dot(frame, frame))
        if energy < 1e-6:
            return frame
        dots = np.correlate(ref, frame, "valid")
        sums = np.empty(ref.size + 1, np.float64)
        sums[0] = 0
        np.cumsum(ref * ref, dtype=np.float64, out=sums[1:])
        power = np.maximum(sums[n:] - sums[:-n], 1e-5)
        match = dots * dots / (power * energy)
        i = int(np.argmax(match))
        if match[i] < 0.25:  # |r| < 0.5, zayıf eşleşme
            return frame
        gain = np.float32(dots[i] / power[i])
        return frame - gain * ref[i:i + n]


# Tek mikrofon ve tek hoparlör aynı süreçte çalışır. Ayar değişiklikleri
# aygıtları yeniden açmadan sonraki kare/cümlede etkili olur.
profile = VoiceProfile()
playback = PlaybackReference()
timings = Timings()

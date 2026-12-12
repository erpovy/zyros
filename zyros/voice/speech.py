"""Yerel konuşma tanıma (faster-whisper) ve seslendirme (Piper, Türkçe Fahrettin sesi)."""
from __future__ import annotations

import io
import logging
import os
import re
import threading
import wave

import numpy as np

from zyros.config import settings

log = logging.getLogger(__name__)
RATE = 16000


class Recognizer:
    def __init__(self) -> None:
        from faster_whisper import WhisperModel
        self.model = WhisperModel(str(settings.asr_dir), device="cpu", compute_type="int8",
                                  cpu_threads=min(6, os.cpu_count() or 2), local_files_only=True)

    def transcribe(self, samples: np.ndarray) -> str:
        segments, _ = self.model.transcribe(
            samples, language="tr", beam_size=5, vad_filter=True, condition_on_previous_text=False,
            vad_parameters={"min_silence_duration_ms": 500},
            initial_prompt="Zyros, bilgisayar asistanı. Günlük Türkçe konuşma.",
        )
        return " ".join(s.text.strip() for s in segments if s.text.strip()).strip()


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?…])\s+|\n+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"https?://\S+", "bağlantı", text)
    text = re.sub(r"[*_#`>|]+", " ", text)
    return re.sub(r"[ \t]+", " ", text).strip()


class Speaker:
    def __init__(self) -> None:
        from piper import PiperVoice
        from piper.config import SynthesisConfig
        self.voice = PiperVoice.load(str(settings.tts_voice), use_cuda=False)
        self.config = SynthesisConfig(length_scale=settings.tts_length_scale, volume=0.9)
        self._stop = threading.Event()
        self._lock = threading.Lock()  # aynı anda tek konuşma
        self.speaking = threading.Event()

    def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            self.voice.synthesize_wav(text, wav, syn_config=self.config)
        buf.seek(0)
        with wave.open(buf, "rb") as wav:
            rate = wav.getframerate()
            data = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
        return data, rate

    def say(self, text: str, on_level=None) -> None:
        """Metni cümle cümle seslendirir; stop() ile kesilebilir. on_level(0..1) HUD animasyonu içindir."""
        import sounddevice as sd
        with self._lock:
            self._stop.clear()
            self.speaking.set()
            self._say_locked(sd, text, on_level)

    def _say_locked(self, sd, text: str, on_level) -> None:
        try:
            for sentence in sentences(clean_for_speech(text)):
                if self._stop.is_set():
                    break
                audio, rate = self.synthesize(sentence)
                self._play(sd, audio, rate, on_level)
        finally:
            self.speaking.clear()
            if on_level:
                on_level(0.0)

    def _play(self, sd, audio: np.ndarray, rate: int, on_level) -> None:
        block = rate // 20
        with sd.OutputStream(samplerate=rate, channels=1, dtype="int16") as stream:
            for start in range(0, len(audio), block):
                if self._stop.is_set():
                    return
                chunk = audio[start:start + block]
                stream.write(chunk.reshape(-1, 1))
                if on_level:
                    on_level(min(1.0, float(np.sqrt(np.mean((chunk / 32768.0) ** 2))) * 6))

    def stop(self) -> None:
        self._stop.set()

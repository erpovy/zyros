"""Zyros dinlerken veya konuşurken diğer uygulamaların sesini otomatik kısar (WASAPI)."""
from __future__ import annotations

import atexit
from contextlib import contextmanager
import logging
import os
import threading
from typing import Any, Iterator

log = logging.getLogger(__name__)


@contextmanager
def _audio_sessions() -> Iterator[list[tuple[int, Any]]]:
    """Diğer işlemlere ait etkin Windows ses oturumlarını COM yaşam döngüsü içinde açar."""
    import comtypes
    from pycaw.pycaw import AudioUtilities

    comtypes.CoInitialize()
    try:
        own_pid = os.getpid()
        result: list[tuple[int, Any]] = []
        for sess in AudioUtilities.GetAllSessions():
            vol = getattr(sess, "SimpleAudioVolume", None)
            if vol is None:
                continue
            pid = int(getattr(sess, "ProcessId", 0) or 0)
            if pid <= 0:
                proc = getattr(sess, "Process", None)
                pid = int(getattr(proc, "pid", 0) or 0) if proc is not None else 0
            if pid <= 0 or pid == own_pid:
                continue
            result.append((pid, vol))
        yield result
    finally:
        comtypes.CoUninitialize()


class AudioDucker:
    """Referans sayımlı ses kısıcı: diğer uygulamaların sesini geçici olarak düşürüp geri yükler."""

    def __init__(self, factor: float = 0.22, min_volume: float = 0.05) -> None:
        self._factor = max(0.05, min(float(factor), 0.9))
        self._min_volume = max(0.01, min(float(min_volume), 0.5))
        self._lock = threading.Lock()
        self._depth = 0
        self._saved: dict[int, float] = {}
        atexit.register(self._atexit_restore)

    def _atexit_restore(self) -> None:
        try:
            self.restore(force=True)
        except Exception:
            pass

    def duck(self) -> int:
        """Diğer ses oturumlarını kısar; ilk katmanda kısma yapılan oturum sayısını döndürür."""
        with self._lock:
            self._depth += 1
            if self._depth > 1:
                return 0
            changed = 0
            try:
                with _audio_sessions() as sessions:
                    for pid, vol in sessions:
                        try:
                            if vol.GetMute():
                                continue
                            cur = float(vol.GetMasterVolume())
                            if cur <= self._min_volume:
                                continue
                            target = max(self._min_volume, min(cur, cur * self._factor))
                            self._saved[pid] = cur
                            vol.SetMasterVolume(target, None)
                            changed += 1
                        except Exception:
                            continue
            except Exception:
                log.debug("Ses kısma (ducking) başlatılamadı", exc_info=True)
            return changed

    def restore(self, force: bool = False) -> int:
        """Kısılmış ses oturumlarını eski düzeyine döndürür."""
        with self._lock:
            if force:
                self._depth = 0
            else:
                self._depth = max(0, self._depth - 1)
            if self._depth > 0 or not self._saved:
                return 0
            saved = dict(self._saved)
            self._saved.clear()
            restored = 0
            try:
                with _audio_sessions() as sessions:
                    for pid, vol in sessions:
                        orig = saved.get(pid)
                        if orig is None:
                            continue
                        try:
                            vol.SetMasterVolume(max(0.0, min(1.0, float(orig))), None)
                            restored += 1
                        except Exception:
                            continue
            except Exception:
                log.debug("Ses düzeyi geri yüklenemedi", exc_info=True)
            return restored

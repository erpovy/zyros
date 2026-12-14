"""Zyros dinlerken veya konuşurken diğer uygulamaların sesini otomatik kısar (WASAPI)."""
from __future__ import annotations

import atexit
from contextlib import contextmanager
import logging
import os
import threading
import time
from typing import Any, Callable, Iterator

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


def other_media_peak(min_volume: float = 0.01) -> float:
    """Diğer etkin Windows ses oturumlarının anlık tepe çıkış düzeyini [0.0, 1.0] döndürür."""
    try:
        import comtypes
        import pycaw.pycaw as pycaw_mod
        from pycaw.pycaw import AudioUtilities
    except Exception:
        return 0.0

    meter_iface = getattr(pycaw_mod, "IAudioMeterInformation", None)
    com_inited = False
    max_peak = 0.0
    try:
        comtypes.CoInitialize()
        com_inited = True
        own_pid = os.getpid()
        for sess in AudioUtilities.GetAllSessions():
            try:
                pid = int(getattr(sess, "ProcessId", 0) or 0)
                if pid <= 0:
                    proc = getattr(sess, "Process", None)
                    pid = int(getattr(proc, "pid", 0) or 0) if proc is not None else 0
                if pid <= 0 or pid == own_pid:
                    continue
                if int(getattr(sess, "State", 1)) != 1:
                    continue
                vol = getattr(sess, "SimpleAudioVolume", None)
                if vol is not None:
                    if vol.GetMute() or float(vol.GetMasterVolume()) <= min_volume:
                        continue
                meter = getattr(sess, "AudioMeterInformation", None)
                if meter is None and meter_iface is not None:
                    ctl = getattr(sess, "_ctl", None)
                    if ctl is not None:
                        meter = ctl.QueryInterface(meter_iface)
                if meter is None:
                    continue
                peak = float(meter.GetPeakValue())
                if peak > max_peak:
                    max_peak = peak
            except Exception:
                continue
    except Exception:
        return 0.0
    finally:
        if com_inited:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass
    return max(0.0, min(1.0, max_peak))


class MediaMonitor:
    """Başka bir uygulamada medya/ses oynatılıp oynatılmadığını histerezis ile izler."""

    def __init__(
        self,
        peak_threshold: float = 0.01,
        hold_seconds: float = 1.8,
        poll_interval: float = 0.35,
        on_change: Callable[[bool], None] | None = None,
        probe: Callable[[], float] | None = None,
    ) -> None:
        self._peak_threshold = max(0.001, float(peak_threshold))
        self._hold_seconds = max(0.0, float(hold_seconds))
        self._poll_interval = max(0.05, float(poll_interval))
        self._on_change = on_change
        self._probe = probe or other_media_peak
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._playing = False
        self._last_active = 0.0
        self._last_peak = 0.0

    def is_playing(self) -> bool:
        with self._lock:
            return self._playing

    @property
    def last_peak(self) -> float:
        with self._lock:
            return self._last_peak

    def poll_once(self, now: float | None = None) -> bool:
        try:
            peak = float(self._probe())
        except Exception:
            peak = 0.0
        ts = time.monotonic() if now is None else float(now)
        changed = False
        with self._lock:
            self._last_peak = peak
            if peak >= self._peak_threshold:
                self._last_active = ts
                next_state = True
            else:
                next_state = bool(self._playing and (ts - self._last_active) < self._hold_seconds)
            changed = next_state != self._playing
            self._playing = next_state
        if changed and self._on_change is not None:
            try:
                self._on_change(next_state)
            except Exception:
                log.debug("Medya durumu geri çağrısı başarısız", exc_info=True)
        return next_state

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            th = threading.Thread(target=self._loop, name="media-monitor", daemon=True)
            self._thread = th
        th.start()

    def _loop(self) -> None:
        self.poll_once()
        while not self._stop.wait(self._poll_interval):
            self.poll_once()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            th = self._thread
            self._thread = None
        if th is not None and th.is_alive() and threading.current_thread() is not th:
            th.join(timeout=1.0)

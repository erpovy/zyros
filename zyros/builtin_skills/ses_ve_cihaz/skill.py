"""Windows uygulama bazlı ses mikseri (pycaw), mikrofon kontrolü, aygıt listesi ve ses kaydı."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import wave


def _recordings_dir() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros") / "recordings"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _list_sessions() -> list[tuple[str, int, int, bool]]:
    import comtypes
    from pycaw.pycaw import AudioUtilities

    comtypes.CoInitialize()
    try:
        rows: list[tuple[str, int, int, bool]] = []
        for s in AudioUtilities.GetAllSessions():
            if not s.Process:
                continue
            try:
                pname = s.Process.name()
                vol = s.SimpleAudioVolume
                pct = int(round(vol.GetMasterVolume() * 100))
                muted = bool(vol.GetMute())
                rows.append((pname, s.ProcessId, pct, muted))
            except Exception:
                continue
        return rows
    finally:
        comtypes.CoUninitialize()


def _set_app_audio(app_name: str, volume: int | None, delta: int | None, mute: bool | None) -> str:
    import comtypes
    from pycaw.pycaw import AudioUtilities

    q = (app_name or "").strip().lower()
    if not q:
        return "HATA: Uygulama adı (app) belirtilmelidir."

    comtypes.CoInitialize()
    try:
        matched = []
        for s in AudioUtilities.GetAllSessions():
            if not s.Process:
                continue
            try:
                pname = s.Process.name()
            except Exception:
                continue
            if q in pname.lower():
                matched.append((pname, s.SimpleAudioVolume))
        if not matched:
            return f"Şu anda aktif ses çıkışı yapan '{app_name}' uygulaması bulunamadı."
        notes: list[str] = []
        for pname, vol in matched:
            cur = int(round(vol.GetMasterVolume() * 100))
            if volume is not None or delta is not None:
                nxt = max(0, min(int(volume if volume is not None else cur + int(delta or 0)), 100))
                vol.SetMasterVolume(nxt / 100.0, None)
                cur = nxt
            if mute is not None:
                vol.SetMute(int(bool(mute)), None)
            m_tag = " [sessiz]" if vol.GetMute() else ""
            notes.append(f"{pname}: %{cur}{m_tag}")
        return "Uygulama sesi güncellendi -> " + ", ".join(dict.fromkeys(notes))
    finally:
        comtypes.CoUninitialize()


def _master_audio(volume: int | None, delta: int | None, mute: bool | None) -> str:
    import comtypes
    from pycaw.pycaw import AudioUtilities

    comtypes.CoInitialize()
    try:
        ep = AudioUtilities.GetSpeakers().EndpointVolume
        cur = int(round(ep.GetMasterVolumeLevelScalar() * 100))
        if volume is None and delta is None and mute is None:
            m_tag = " (sessiz)" if ep.GetMute() else ""
            return f"Ana ses seviyesi: %{cur}{m_tag}"
        if volume is not None or delta is not None:
            nxt = max(0, min(int(volume if volume is not None else cur + int(delta or 0)), 100))
            ep.SetMasterVolumeLevelScalar(nxt / 100.0, None)
            cur = nxt
        if mute is not None:
            ep.SetMute(int(bool(mute)), None)
        m_tag = " (sessiz)" if ep.GetMute() else ""
        return f"Ana ses seviyesi ayarlandı: %{cur}{m_tag}"
    finally:
        comtypes.CoUninitialize()


def _mic_audio(volume: int | None, delta: int | None, mute: bool | None) -> str:
    import comtypes
    from ctypes import POINTER, cast
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    comtypes.CoInitialize()
    try:
        dev = AudioUtilities.GetMicrophone()
        if dev is None:
            return "HATA: Varsayılan mikrofon bulunamadı."
        iface = dev.Activate(IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None)
        ep = cast(iface, POINTER(IAudioEndpointVolume))
        cur = int(round(ep.GetMasterVolumeLevelScalar() * 100))
        if volume is None and delta is None and mute is None:
            m_tag = " (sessiz)" if ep.GetMute() else ""
            return f"Mikrofon düzeyi: %{cur}{m_tag}"
        if volume is not None or delta is not None:
            nxt = max(0, min(int(volume if volume is not None else cur + int(delta or 0)), 100))
            ep.SetMasterVolumeLevelScalar(nxt / 100.0, None)
            cur = nxt
        if mute is not None:
            ep.SetMute(int(bool(mute)), None)
        m_tag = " (sessiz)" if ep.GetMute() else ""
        return f"Mikrofon düzeyi ayarlandı: %{cur}{m_tag}"
    finally:
        comtypes.CoUninitialize()


def _list_devices() -> str:
    import sounddevice as sd

    devs = sd.query_devices()
    def_in, def_out = sd.default.device
    lines = ["Ses aygıtları:"]
    for idx, d in enumerate(devs):
        in_ch = d.get("max_input_channels", 0)
        out_ch = d.get("max_output_channels", 0)
        if not in_ch and not out_ch:
            continue
        tags = []
        if idx == def_out:
            tags.append("Varsayılan Çıkış")
        if idx == def_in:
            tags.append("Varsayılan Giriş")
        role = f"IN:{in_ch}/OUT:{out_ch}"
        t_str = f" [{' · '.join(tags)}]" if tags else ""
        lines.append(f"- #{idx} {d.get('name', '?')} ({role}){t_str}")
    return "\n".join(lines[:25])


def _record_audio(seconds: float, filename: str) -> str:
    import numpy as np
    import sounddevice as sd

    dur = max(1.0, min(float(seconds or 5), 60.0))
    sr = 16000
    samples = sd.rec(int(dur * sr), samplerate=sr, channels=1, dtype="int16")
    sd.wait()
    rec_dir = _recordings_dir()
    if filename and filename.strip():
        safe = Path(filename.strip()).name
        if not safe.lower().endswith(".wav"):
            safe += ".wav"
        out_path = rec_dir / safe
    else:
        out_path = rec_dir / f"kayit_{dt.datetime.now():%Y%m%d_%H%M%S}.wav"
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(np.asarray(samples, dtype=np.int16).tobytes())
    return f"Ses kaydı tamamlandı ({dur:g} sn): {out_path}"


def run(
    action: str = "apps",
    app: str = "",
    volume: int | None = None,
    delta: int | None = None,
    mute: bool | None = None,
    seconds: float = 5,
    filename: str = "",
) -> str:
    act = (action or "apps").strip().lower()
    if act == "apps":
        rows = _list_sessions()
        if not rows:
            return "Şu anda ses oturumu açmış uygulama yok."
        return "Aktif ses uygulamaları:\n" + "\n".join(
            f"- {pn} (PID {pid}): %{pct}" + (" [sessiz]" if m else "") for pn, pid, pct, m in rows
        )
    if act == "app_volume":
        return _set_app_audio(app, volume, delta, mute)
    if act == "app_mute":
        return _set_app_audio(app, None, None, True if mute is None else mute)
    if act == "master":
        return _master_audio(volume, delta, mute)
    if act == "mic":
        return _mic_audio(volume, delta, mute)
    if act == "devices":
        return _list_devices()
    if act == "record":
        return _record_audio(seconds, filename)
    return "HATA: Geçersiz action."

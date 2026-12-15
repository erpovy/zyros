"""FFmpeg ile ses ve video işleme. Hedefler yalnızca yeni dosyalar olabilir."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

AUDIO = {".mp3", ".m4a", ".wav", ".flac", ".ogg"}
OUTPUTS = AUDIO | {".mp4", ".mkv", ".webm"}
INPUTS = OUTPUTS | {".mov", ".avi", ".aac", ".opus", ".m4v"}
FORMATS = "mov,matroska,avi,mp3,wav,ogg,flac,aac"


def _embedded(source, partial, action, start, duration):
    """Harici komut yoksa Whisper ile gelen FFmpeg kütüphanelerini kullan."""
    import av

    ext = partial.suffix
    deadline = time.monotonic() + 270
    if action != "cut":
        start, duration = 0, float("inf")
    opts = {"protocol_whitelist": "file", "format_whitelist": FORMATS}
    with av.open(str(source), options=opts) as inp, av.open(str(partial), "w") as output:
        inputs, outputs = [], {}
        if ext not in AUDIO and inp.streams.video:
            video = inp.streams.video[0]
            inputs.append(video)
            enc = output.add_stream("libvpx-vp9" if ext == ".webm" else "libx264",
                                    rate=video.average_rate or 25)
            enc.width, enc.height = video.width + video.width % 2, video.height + video.height % 2
            enc.pix_fmt = "yuv420p"
            if action == "compress":
                enc.options = {"preset": "fast", "crf": "28"}
            outputs["video"] = enc
        if inp.streams.audio:
            audio = inp.streams.audio[0]
            inputs.append(audio)
            codec = {".ogg": "libopus", ".webm": "libopus", ".wav": "pcm_s16le",
                     ".mp3": "libmp3lame", ".flac": "flac"}.get(ext, "aac")
            rate = audio.rate if audio.rate in (44100, 48000) and codec != "libopus" else 48000
            enc = output.add_stream(codec, rate=rate)
            enc.layout = "mono" if audio.channels == 1 else "stereo"
            if action == "compress":
                enc.bit_rate = 96000
            outputs["audio"] = enc
        if not inputs:
            raise ValueError("Seçilen hedefe uygun ses veya görüntü yok.")
        origin = (inp.start_time or 0) / av.time_base
        if start:
            inp.seek(max(0, int((origin + start) * av.time_base)))
        encoded, ended = set(), set()
        for frame in inp.decode(*inputs):
            if time.monotonic() > deadline:
                raise subprocess.TimeoutExpired("PyAV", 270)
            kind = "audio" if isinstance(frame, av.AudioFrame) else "video"
            if frame.pts is None:
                raise ValueError("Medya zaman bilgisi eksik.")
            pos = frame.time - origin - start
            if pos >= duration - 1e-7:
                ended.add(kind)
                if len(ended) == len(outputs):
                    break
                continue
            if kind == "audio" and (pos < 0 or pos + frame.samples / frame.sample_rate > duration):
                lo = max(0, round(-pos * frame.sample_rate))
                hi = frame.samples if duration == float("inf") else min(frame.samples, round((duration - pos) * frame.sample_rate))
                if hi <= lo:
                    continue
                stride = 1 if frame.format.is_planar else len(frame.layout.channels)
                samples = frame.to_ndarray()[:, lo * stride:hi * stride].copy()
                trimmed = av.AudioFrame.from_ndarray(samples, format=frame.format.name, layout=frame.layout.name)
                trimmed.sample_rate, trimmed.time_base = frame.sample_rate, frame.time_base
                pos = max(0, pos + lo / frame.sample_rate)
                frame = trimmed
            if pos < -0.000001:
                continue
            frame.pts = round(max(0, pos) / frame.time_base)
            output.mux(outputs[kind].encode(frame))
            encoded.add(kind)
        if not encoded:
            raise ValueError("Seçilen aralıkta veri bulunamadı.")
        for kind in encoded:
            output.mux(outputs[kind].encode(None))


def _convert(executable, source, out, options, action, start, duration):
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        partial = Path(folder) / ("output" + out.suffix.lower())
        if executable:
            command = [
                executable, "-nostdin", "-hide_banner", "-v", "error", "-n",
                "-protocol_whitelist", "file", "-format_whitelist", FORMATS,
                "-i", str(source), *options, str(partial),
            ]
            try:
                proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                      timeout=270, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (PermissionError, FileNotFoundError):
                executable = None
            else:
                if proc.returncode:
                    return f"HATA: FFmpeg çıktı üretemedi. {proc.stderr[:400]}"
        if not executable:
            _embedded(source, partial, action, start, duration)
        if not partial.is_file() or not partial.stat().st_size:
            return "HATA: Medya çıktısı boş."
        with partial.open("rb") as src, out.open("xb") as dst:
            shutil.copyfileobj(src, dst)
    return f"Medya kaydedildi • {out} • {source.stat().st_size} → {out.stat().st_size} bayt"


def run(action: str = "", path: str = "", destination: str = "",
        start: float = 0, duration: float = 0) -> str:
    try:
        source, out = Path(path).expanduser().absolute(), Path(destination).expanduser().absolute()
        ext = out.suffix.lower()
        if not path.strip() or source.suffix.lower() not in INPUTS or not source.is_file():
            return "HATA: Desteklenen bir ses veya video dosyası seçin."
        if not destination.strip() or ext not in OUTPUTS or out.exists() or not out.parent.is_dir():
            return "HATA: Var olan bir klasörde geçerli uzantılı yeni bir hedef gerekli."
        options = ["-vn"] if ext in AUDIO else []
        if action == "cut":
            if not 0 <= start < 86400 or not 0 < duration <= 86400:
                return "HATA: Başlangıç ve pozitif süre saniye cinsinden olmalı (en fazla 24 saat)."
            options += ["-ss", str(start), "-t", str(duration)]
        elif action == "compress":
            if ext == ".mp4":
                options += ["-c:v", "libx264", "-preset", "fast", "-crf", "28", "-c:a", "aac", "-b:a", "96k"]
            elif ext == ".mp3":
                options += ["-c:a", "libmp3lame", "-b:a", "96k"]
            else:
                return "HATA: Sıkıştırma için MP4 veya MP3 hedefi seçin."
        elif action != "convert":
            return "HATA: Geçersiz işlem."
        executable = shutil.which("ffmpeg")
        return _convert(executable, source, out, options, action, start, duration)
    except subprocess.TimeoutExpired:
        return "HATA: Medya işlemi 270 saniyeyi aştı."
    except (ImportError, OSError, TypeError, ValueError, RuntimeError, OverflowError) as exc:
        return f"HATA: Medya işlemi tamamlanamadı ({exc})."

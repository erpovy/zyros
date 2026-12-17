"""Yerel konuşma tanıma (faster-whisper) ve seslendirme (Piper, Türkçe Fahrettin sesi)."""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import unicodedata
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx
import numpy as np

from zyros import prefs, language
from zyros.config import settings
from zyros.voice import dialogue

log = logging.getLogger(__name__)
RATE = 16000
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TTS_ENGINES = ("piper", "zonos3")
ZONOS_RETRY_COOLDOWN = 30.0
ZONOS_UNINSTALLED_COOLDOWN = 300.0
PIPER_VOICE_CATALOG: dict[str, dict[str, str]] = {
    "lessac": {
        "id": "lessac", "label": "Lessac (Medium · EN)", "subdir": "lessac",
        "filename": "en_US-lessac-medium.onnx",
        "onnx_url": "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx",
        "json_url": "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json",
    },
    "fahrettin": {
        "id": "fahrettin",
        "label": "Fahrettin (Medium · TR)",
        "subdir": "fahrettin",
        "filename": "tr_TR-fahrettin-medium.onnx",
        "onnx_url": "https://huggingface.co/csukuangfj/vits-piper-tr_TR-fahrettin-medium/resolve/main/tr_TR-fahrettin-medium.onnx",
        "json_url": "https://huggingface.co/csukuangfj/vits-piper-tr_TR-fahrettin-medium/resolve/main/tr_TR-fahrettin-medium.onnx.json",
    },
    "fettah": {
        "id": "fettah",
        "label": "Fettah (Medium · TR)",
        "subdir": "fettah",
        "filename": "tr_TR-fettah-medium.onnx",
        "onnx_url": "https://huggingface.co/csukuangfj/vits-piper-tr_TR-fettah-medium/resolve/main/tr_TR-fettah-medium.onnx",
        "json_url": "https://huggingface.co/csukuangfj/vits-piper-tr_TR-fettah-medium/resolve/main/tr_TR-fettah-medium.onnx.json",
    },
    "dfki": {
        "id": "dfki",
        "label": "DFKI (Medium · TR)",
        "subdir": "dfki",
        "filename": "tr_TR-dfki-medium.onnx",
        "onnx_url": "https://huggingface.co/rhasspy/piper-voices/resolve/main/tr/tr_TR/dfki/medium/tr_TR-dfki-medium.onnx",
        "json_url": "https://huggingface.co/rhasspy/piper-voices/resolve/main/tr/tr_TR/dfki/medium/tr_TR-dfki-medium.onnx.json",
    },
}


def default_tts_install_dir() -> Path:
    """Yeni indirilen Piper sesleri için yazılabilir kök klasörü döndürür."""
    tts_dir = settings.tts_dir
    if tts_dir.exists() or (tts_dir.anchor and Path(tts_dir.anchor).is_dir()):
        return tts_dir
    return settings.data_dir / "models" / "tts"


def _voice_display_name(path: Path) -> str:
    stem = path.stem
    m = re.match(r"^[a-z]{2}_[A-Z]{2}-([^-]+)-(.+)$", stem)
    if m:
        return f"{m.group(1).title()} ({m.group(2)})"
    return stem


def find_piper_voices(root: Path | None = None) -> list[dict[str, str]]:
    """Klasördeki Piper .onnx ses dosyalarını listeler."""
    roots = [root] if root is not None else [settings.tts_dir, settings.data_dir / "models" / "tts"]
    seen: set[str] = set()
    voices: list[dict[str, str]] = []
    for base in roots:
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.onnx")):
            key = str(p.resolve()).lower()
            if key in seen:
                continue
            seen.add(key)
            voices.append({"name": _voice_display_name(p), "path": str(p)})
    return sorted(voices, key=lambda v: v["name"].lower())


def current_tts_engine() -> str:
    chosen = prefs.load().get("tts_engine")
    if chosen in TTS_ENGINES:
        return str(chosen)
    return settings.tts_engine if settings.tts_engine in TTS_ENGINES else "piper"


def current_piper_voice() -> Path:
    chosen = prefs.load().get("tts_voice")
    if chosen and Path(chosen).is_file():
        return Path(chosen)
    if settings.tts_voice.is_file():
        return settings.tts_voice
    voices = find_piper_voices()
    if voices:
        return Path(voices[0]["path"])
    return settings.tts_voice


def _stream_to_file(
    client: httpx.Client,
    url: str,
    dest_part: Path,
    progress_cb: Callable[[int, int], None] | None = None,
) -> None:
    """URL'yi parçalı olarak .part dosyasına indirir."""
    with client.stream("GET", url) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length") or 0)
        done = 0
        with dest_part.open("wb") as fh:
            for chunk in resp.iter_bytes(chunk_size=65536):
                if not chunk:
                    continue
                fh.write(chunk)
                done += len(chunk)
                if progress_cb:
                    progress_cb(done, total)


def download_piper_voice(
    voice_id: str = "fettah",
    target_root: Path | None = None,
    on_progress: Callable[[int, str], None] | None = None,
) -> Path:
    """Katalogdaki Piper sesini (.onnx + .onnx.json) indirip doğrular."""
    vid = voice_id.strip().lower()
    entry = PIPER_VOICE_CATALOG.get(vid)
    if not entry:
        raise ValueError(f"Bilinmeyen Piper sesi: {voice_id}")

    dest_dir = (target_root or default_tts_install_dir()) / entry["subdir"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    onnx_path = dest_dir / entry["filename"]
    json_path = Path(str(onnx_path) + ".json")
    onnx_part = Path(str(onnx_path) + ".part")
    json_part = Path(str(json_path) + ".part")

    def notify(pct: int, detail: str) -> None:
        if on_progress:
            on_progress(pct, detail)

    label = entry["label"]
    short_name = label.split(" (", 1)[0]
    timeout = httpx.Timeout(connect=15.0, read=60.0, write=30.0, pool=15.0)
    try:
        notify(2, f"{short_name} yapılandırma dosyası indiriliyor…")
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            _stream_to_file(client, entry["json_url"], json_part)
            try:
                parsed = json.loads(json_part.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ValueError("Yapılandırma (.onnx.json) geçersiz") from exc
            if not isinstance(parsed, dict):
                raise ValueError("Yapılandırma (.onnx.json) sözlük değil")

            last_pct = 4
            last_emit = 0.0
            notify(5, f"{short_name} ses modeli indiriliyor…")

            def on_onnx_chunk(done: int, total: int) -> None:
                nonlocal last_pct, last_emit
                now = time.monotonic()
                if total > 0:
                    pct = min(98, max(5, 5 + int((done / total) * 93)))
                    mb_done = done / (1024 * 1024)
                    mb_total = total / (1024 * 1024)
                    detail = f"{short_name} indiriliyor… {mb_done:.1f} / {mb_total:.1f} MB"
                else:
                    pct = min(95, last_pct + 1) if (now - last_emit) >= 0.4 else last_pct
                    mb_done = done / (1024 * 1024)
                    detail = f"{short_name} indiriliyor… {mb_done:.1f} MB"
                if pct >= last_pct + 2 or (now - last_emit) >= 0.15:
                    last_pct = pct
                    last_emit = now
                    notify(pct, detail)

            _stream_to_file(client, entry["onnx_url"], onnx_part, progress_cb=on_onnx_chunk)

        if not onnx_part.is_file() or onnx_part.stat().st_size == 0:
            raise ValueError("İndirilen .onnx dosyası boş")
        with onnx_part.open("rb") as fh:
            head = fh.read(16).lstrip()
        if head.startswith(b"<"):
            raise ValueError("Geçersiz model dosyası (HTML yanıtı alındı)")

        os.replace(json_part, json_path)
        os.replace(onnx_part, onnx_path)
        notify(100, f"{label} hazır.")
        return onnx_path
    except Exception:
        onnx_part.unlink(missing_ok=True)
        json_part.unlink(missing_ok=True)
        raise


def zonos_server_alive() -> bool:
    base = settings.zonos_url.rstrip("/")
    for path in ("/health", "/"):
        try:
            resp = httpx.get(base + path, timeout=0.6)
            if resp.status_code < 500 and resp.status_code != 404:
                return True
        except (httpx.HTTPError, ImportError):
            # HTTPX'in isteğe bağlı SOCKS desteği kurulu olmayabilir.
            return False
    return False


def zonos_available() -> bool:
    return zonos_server_alive() or (
        (settings.zonos_server.is_file() or settings.zonos_cli.is_file()) and settings.zonos_model.is_file()
    )


def zonos_status() -> dict[str, Any]:
    """ZONOS3-Mini kurulum ve erişilebilirlik durumunu özetler."""
    alive = zonos_server_alive()
    binary = settings.zonos_server.is_file() or settings.zonos_cli.is_file()
    model = settings.zonos_model.is_file()
    ready = alive or (binary and model)
    detail = (
        "ZONOS3-Mini hazır."
        if ready
        else "ZONOS3-Mini kurulu değil (kurulum: scripts/setup_zonos3.ps1 -InstallTools); otomatik Piper kullanılıyor."
    )
    return {
        "ready": ready,
        "server_alive": alive,
        "binary_installed": binary,
        "model_installed": model,
        "detail": detail,
    }


def start_zonos_server(timeout: float = 20.0) -> subprocess.Popen | None:
    """Kuruluysa yerel ZONOS3-Mini HTTP sunucusunu arka planda başlatır."""
    if not (settings.zonos_server.is_file() and settings.zonos_model.is_file()):
        return None
    if zonos_server_alive():
        return None
    port = settings.zonos_url.rstrip("/").rsplit(":", 1)[-1].split("/", 1)[0]
    if not port.isdigit():
        port = "1919"
    cmd = [str(settings.zonos_server), str(settings.zonos_model), "--port", port]
    log_path = settings.data_dir / "zonos3-server.log"
    try:
        with log_path.open("w", encoding="utf-8") as log_file:
            proc = subprocess.Popen(
                cmd,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                creationflags=NO_WINDOW,
                cwd=str(settings.zonos_server.parent),
            )
    except OSError:
        log.warning("ZONOS3-Mini sunucusu başlatılamadı.", exc_info=True)
        return None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            log.warning("ZONOS3-Mini sunucusu beklenmeden kapandı; ayrıntı: %s", log_path)
            return None
        if zonos_server_alive():
            log.info("ZONOS3-Mini sunucusu hazır (port %s).", port)
            return proc
        time.sleep(0.4)
    proc.terminate()
    log.warning("ZONOS3-Mini sunucusu zamanında yanıt vermedi; Piper yedeği kullanılacak.")
    return None


def _wav_bytes_to_pcm(raw: bytes) -> tuple[np.ndarray, int]:
    buf = io.BytesIO(raw)
    with wave.open(buf, "rb") as wav:
        rate = wav.getframerate()
        channels = wav.getnchannels()
        frames = wav.readframes(wav.getnframes())
    data = np.frombuffer(frames, dtype="<i2")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1).astype("<i2")
    return data, rate


TURKISH_ASR_PROMPT = (
    "Zyros, bilgisayar asistanı. Türkçe komutlar: Spotify, YouTube, Chrome, "
    "VS Code, WhatsApp, Discord, ayarlar, ekranı oku, hava durumu, hatırlatıcı, "
    "saat kaç, dosya aç, ses aç, kapat."
)
_HALLUCINATION_EXACT = {
    "altyazi m k", "altyazi", "izlediginiz icin tesekkurler",
    "izlediginiz icin tesekkur ederim", "izlediginiz icin tesekkur ederiz",
    "izlediginiz icin cok tesekkurler", "begendiginiz icin tesekkurler",
    "abone olmayi unutmayin", "abone olmayi ve begenmeyi unutmayin",
    "bir sonraki videoda gorusmek uzere", "devam edecek", "muzik",
}
_HALLUCINATION_SUBSTRINGS = (
    "izlediginiz icin",
    "abone olmayi",
    "kanala abone",
    "begenmeyi unutmayin",
    "bildirimleri acmayi",
    "bir sonraki videoda",
    "videoyu begendiyseniz",
    "yorum yapmayi unutmayin",
    "altyazi m k",
    "turkce altyazi",
    "altyazi cevirisi",
)
_ASR_ORDER = ("large-v3-turbo", "large", "medium", "small", "base", "tiny")


def _asr_label(path: Path) -> str:
    text = f"{path.parent.name}/{path.name}".lower()
    for tag in _ASR_ORDER:
        if tag in text:
            return f"Whisper {tag}"
    bin_path = path / "model.bin"
    try:
        mb = bin_path.stat().st_size / 1_000_000
    except OSError:
        return f"Whisper ({path.name})"
    if mb >= 700:
        return "Whisper medium/large"
    if mb >= 350:
        return "Whisper small"
    return f"Whisper ({path.name})"


def _asr_priority(path: Path) -> tuple[int, str]:
    text = f"{path.parent.name}/{path.name}".lower()
    for idx, tag in enumerate(_ASR_ORDER):
        if tag in text:
            return (idx, str(path).lower())
    return (len(_ASR_ORDER), str(path).lower())


def find_asr_models(asr_dir: Path | None = None) -> list[dict[str, str]]:
    """Kullanılabilir yerel Whisper modellerini bulur; büyük/turbo profilleri öne alır."""
    base = asr_dir or settings.asr_dir
    raw: list[Path] = []
    profiles_dir = base.parent / "asr-profiles"
    if profiles_dir.is_dir():
        for sub in sorted(profiles_dir.iterdir()):
            if not sub.is_dir():
                continue
            for cand in (sub / "asr", sub):
                if (cand / "model.bin").is_file():
                    raw.append(cand)
                    break
    if (base / "model.bin").is_file():
        raw.append(base)
    if asr_dir is None:
        portable = settings.data_dir / "models" / "asr"
        if portable.is_dir():
            if (portable / "model.bin").is_file():
                raw.append(portable)
            for sub in sorted(portable.iterdir()):
                if sub.is_dir() and (sub / "model.bin").is_file():
                    raw.append(sub)
    seen: set[str] = set()
    unique: list[Path] = []
    for cand in raw:
        key = str(cand.resolve()).lower()
        if key not in seen:
            seen.add(key)
            unique.append(cand)
    unique.sort(key=_asr_priority)
    return [{"name": _asr_label(p), "path": str(p)} for p in unique]


def current_asr_model(asr_dir: Path | None = None) -> Path:
    chosen = prefs.load().get("asr_model")
    if chosen and (Path(chosen) / "model.bin").is_file():
        return Path(chosen)
    models = find_asr_models(asr_dir)
    if models:
        return Path(models[0]["path"])
    return asr_dir or settings.asr_dir


def _has_cuda_runtime() -> bool:
    """Windows'ta CTranslate2 CUDA çalıştırma DLL'lerinin (cublas64_12) erişilebilirliğini kontrol eder."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        for dll in ("cublas64_12.dll", "cublasLt64_12.dll"):
            ctypes.WinDLL(dll)
        return True
    except OSError:
        return False


def choose_asr_device() -> tuple[str, str]:
    pref = settings.asr_device.strip().lower()
    if pref == "cpu":
        return ("cpu", "int8")
    if pref == "cuda":
        return ("cuda", "int8_float16")
    try:
        import ctranslate2
        from zyros import telemetry
        if ctranslate2.get_cuda_device_count() > 0 and _has_cuda_runtime():
            info = telemetry.gpu()
            if info and (info["total_gb"] - info["used_gb"]) >= 2.5:
                return ("cuda", "int8_float16")
    except Exception:
        pass
    return ("cpu", "int8")


def prepare_audio(samples: np.ndarray) -> np.ndarray:
    """DC kaymasını temizler, sessiz uğultuyu eler, ses düzeyini dengeler ve son hece için sessizlik ekler."""
    x = np.asarray(samples, dtype=np.float32).reshape(-1)
    if x.size == 0:
        return x
    if not np.isfinite(x).all():
        x = np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0)
    x = x - float(np.mean(x))
    peak = float(np.max(np.abs(x)))
    rms = float(np.sqrt(np.mean(x * x)))
    if peak < 0.005 or rms < 0.0015:
        return np.zeros(0, dtype=np.float32)
    if peak > 1e-4:
        if peak < 0.85:
            x = np.clip(x * min(20.0, 0.85 / peak), -1.0, 1.0)
        elif peak > 0.98:
            x = np.clip(x * (0.85 / peak), -1.0, 1.0)
    pad = np.zeros(int(RATE * 0.15), dtype=np.float32)
    return np.concatenate([x, pad])


def _is_hallucination_text(text: str) -> bool:
    from zyros.voice.wake import normalize
    norm = normalize(text)
    if not norm:
        return True
    if norm in _HALLUCINATION_EXACT:
        return True
    return any(p in norm for p in _HALLUCINATION_SUBSTRINGS)


def _is_hallucination(seg: Any, text: str) -> bool:
    from zyros.voice.wake import normalize
    norm = normalize(text)
    if not norm:
        return True
    no_speech = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
    avg_lp = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
    comp = float(getattr(seg, "compression_ratio", 0.0) or 0.0)
    if no_speech > 0.65:
        return True
    if avg_lp < -1.15 and no_speech > 0.35:
        return True
    if comp > 2.4:
        return True
    if _is_hallucination_text(text):
        return True
    if norm in ("tesekkur ederim", "tesekkurler") and no_speech > 0.35:
        return True
    return False


class Recognizer:
    def __init__(self, model_dir: Path | None = None) -> None:
        self._lock = threading.Lock()
        self.model_dir = model_dir or current_asr_model()
        self.device = "cpu"
        self.model = self._load_model(self.model_dir)

    @property
    def label(self) -> str:
        return _asr_label(self.model_dir)

    def _load_model(self, path: Path):
        from faster_whisper import WhisperModel
        dev, comp = choose_asr_device()
        threads = min(8, os.cpu_count() or 4)
        try:
            model = WhisperModel(str(path), device=dev, compute_type=comp,
                                 cpu_threads=threads, local_files_only=True)
            self.device = dev
            return model
        except Exception:
            if dev == "cpu":
                raise
            log.warning("ASR CUDA yüklemesi başarısız, CPU int8 kullanılıyor.", exc_info=True)
            self.device = "cpu"
            return WhisperModel(str(path), device="cpu", compute_type="int8",
                                cpu_threads=threads, local_files_only=True)

    def reload(self, model_dir: Path) -> str:
        new_model = self._load_model(model_dir)
        with self._lock:
            self.model = new_model
            self.model_dir = model_dir
        return self.label

    def transcribe(self, samples: np.ndarray) -> str:
        audio = prepare_audio(samples)
        if audio.size == 0:
            return ""

        def _run_transcribe() -> tuple[list[str], list[str]]:
            if self.device == "cpu":
                lbl = self.label.lower()
                beam = 1 if ("large" in lbl or "turbo" in lbl) else 2
            else:
                beam = 5
            segments, _ = self.model.transcribe(
                audio, language=language.ACTIVE, beam_size=beam,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 400, "speech_pad_ms": 250, "threshold": 0.45},
                condition_on_previous_text=False, temperature=0.0,
                no_speech_threshold=0.6, log_prob_threshold=-1.0,
                compression_ratio_threshold=2.4, initial_prompt=("Zyros, open the workspace. Open tasks. Stop." if language.ENGLISH else TURKISH_ASR_PROMPT),
            )
            raw_parts: list[str] = []
            parts: list[str] = []
            for seg in segments:
                txt = seg.text.strip()
                if not txt:
                    continue
                raw_parts.append(txt)
                if not _is_hallucination(seg, txt):
                    parts.append(txt)
            return raw_parts, parts

        with self._lock:
            try:
                raw_parts, parts = _run_transcribe()
            except Exception as exc:
                if self.device == "cpu":
                    raise
                log.warning("ASR CUDA çalıştırma hatası (%s); CPU int8'e geçiliyor.", exc)
                from faster_whisper import WhisperModel
                threads = min(8, os.cpu_count() or 4)
                fallback = WhisperModel(
                    str(self.model_dir), device="cpu", compute_type="int8",
                    cpu_threads=threads, local_files_only=True,
                )
                self.model = fallback
                self.device = "cpu"
                raw_parts, parts = _run_transcribe()
        raw_full = " ".join(raw_parts).strip()
        full = " ".join(parts).strip()
        if not full or _is_hallucination_text(raw_full) or _is_hallucination_text(full):
            return ""
        return full


_ABBREV = re.compile(r"\b(?:Dr|Prof|Doç|Sn|Av|Örn|vb|vs|No|[A-ZÇĞİÖŞÜ])\.$", re.I)


def sentences(text: str) -> list[str]:
    out = []
    pos = 0
    for boundary in re.finditer(r"(?<=[.!?…])\s+|\n+", text):
        piece = text[pos:boundary.start()].strip()
        if "\n" not in boundary.group(0) and _ABBREV.search(piece):
            continue
        if piece:
            out.append(piece)
        pos = boundary.end()
    if tail := text[pos:].strip():
        out.append(tail)
    return out


_FENCED_CODE_RE = re.compile(r"(```|~~~).*?(?:\1|$)", re.S)
_THINK_RE = re.compile(r"<think>.*?</think>", re.I | re.S)
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9_-]*(?:\s+[^<>]*)?/?>", re.S)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(https?://[^)]+\)")
_JSON_LIKE_RE = re.compile(r'\{[^{}]*"[^"\n]+"\s*:[^{}]*\}|\[[^\[\]]*"[^"\n]+"\s*:[^\[\]]*\]')
_CODE_LINE_RE = re.compile(
    r"^\s*(?:def |class |import |from \S+ import |return\b|async def |const |let |var |function |"
    r"SELECT |INSERT |UPDATE |DELETE |CREATE TABLE|//|/\*|\*/|PS>|C:\\>|>>>|\$\s).*$",
    re.MULTILINE,
)
_EMOJI_MOD_RE = re.compile(r"[0-9#*]\uFE0F?\u20E3|[\uFE0E\uFE0F\u20E3\u200D]")
_STRIP_CATS = frozenset({"So", "Sk", "Cf"})
_KEEP_SYMBOLS = frozenset({"°"})


_MONTHS = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
           "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")


def _spoken_date(match):
    from datetime import date
    try:
        d = date(int(match[3]), int(match[2]), int(match[1]))
    except ValueError:
        return match[0]
    return f"{d.day} {_MONTHS[d.month - 1]} {d.year}"


def spoken_units(text: str) -> str:
    text = re.sub(r"(?<![\w.])(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\w|\.\d)", _spoken_date, text)
    text = re.sub(r"(?i)\bsaat\s+([01]?\d|2[0-3]):([0-5]\d)(?!\w|:\d)",
                  lambda m: f"saat {int(m[1])}" + ("" if m[2] == "00" else " " + m[2]), text)
    text = re.sub(r"(?<!\w)(-?\d+(?:,\d+)?)\s*°C\b", r"\1 derece Celsius", text)
    text = re.sub(r"(?<!\w)(\d+(?:,\d+)?)\s*(km/h|kg|km|cm|mm|ml)\b",
                  lambda m: m[1] + " " + {"kg": "kilogram", "km": "kilometre", "cm": "santimetre",
                                         "mm": "milimetre", "ml": "mililitre", "km/h": "kilometre bölü saat"}[m[2]], text)
    text = re.sub(r"(?<!\w)%\s*(\d+(?:,\d+)?)", r"yüzde \1", text)
    text = re.sub(r"(?<![\w.])(\d+(?:,\d+)?)\s*₺", r"\1 Türk lirası", text)
    text = re.sub(r"\b(\d+(?:,\d+)?)\s*(GB|MB|KB)\b",
                  lambda m: m[1] + " " + {"GB": "gigabayt", "MB": "megabayt", "KB": "kilobayt"}[m[2]], text)
    return text


def clean_for_speech(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = _THINK_RE.sub(" ", text)
    text = re.split(r"<think>", text, maxsplit=1, flags=re.I)[0]
    text = _FENCED_CODE_RE.sub(" ", text)
    text = _INLINE_CODE_RE.sub(" ", text)
    text = _HTML_TAG_RE.sub(" ", text)
    for _ in range(3):
        updated = _JSON_LIKE_RE.sub(" ", text)
        if updated == text:
            break
        text = updated
    text = _CODE_LINE_RE.sub(" ", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = re.sub(r"https?://\S+", "bağlantı", text)
    text = _EMOJI_MOD_RE.sub(" ", text)
    text = "".join(" " if (unicodedata.category(ch) in _STRIP_CATS and ch not in _KEEP_SYMBOLS) else ch for ch in text)
    text = re.sub(r"[*_#`>|~]+", " ", text)
    text = re.sub(r"\(\s*\)|\[\s*\]", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"[ \t]+([,.;:!?])", r"\1", text)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


class SentenceBuffer:
    """Akış halindeki LLM yanıtını <think>/kod bloklarını atlayarak cümlelere böler."""

    _BOUNDARY = re.compile(r"(?<=[.!?…,;:])\s+|\n+")
    _THINK_OPEN = re.compile(r"<think>", re.I)

    def __init__(self) -> None:
        self._buf = ""

    def _split_ready(self) -> tuple[str, str]:
        text = _THINK_RE.sub(" ", self._buf)
        text = re.sub(r"(```|~~~).*?\1", " ", text, flags=re.S)
        cut = len(text)
        m_think = self._THINK_OPEN.search(text)
        if m_think:
            cut = min(cut, m_think.start())
        for fence in ("```", "~~~"):
            idx = text.find(fence)
            if idx != -1:
                cut = min(cut, idx)
        # A code span may arrive over multiple tokens, including sentence boundaries.
        ready = _INLINE_CODE_RE.sub(" ", text[:cut])
        last = ready.rsplit("\n", 1)[-1]
        if '`' in last:
            start = len(ready) - len(last) + last.index('`')
            return ready[:start], ready[start:] + text[cut:]
        return ready, text[cut:]

    def feed(self, chunk: str) -> list[str]:
        if not chunk:
            return []
        self._buf += chunk
        ready, tail = self._split_ready()
        out: list[str] = []
        pos = 0
        for m in self._BOUNDARY.finditer(ready):
            raw_sent = ready[pos:m.start()]
            if "\n" not in m.group(0):
                if _ABBREV.search(raw_sent):
                    continue
                if raw_sent.endswith((",", ";", ":")) and len(raw_sent) < 46:
                    continue
            cleaned = clean_for_speech(raw_sent)
            if not cleaned:
                pos = m.end()
                continue
            if "\n" in m.group(0) or len(cleaned) >= 10:
                out.append(cleaned)
                pos = m.end()
        self._buf = ready[pos:] + tail
        return out

    def flush(self) -> list[str]:
        text = self._buf
        m_think = self._THINK_OPEN.search(text)
        if m_think:
            text = text[:m_think.start()]
        self._buf = ""
        ready = _INLINE_CODE_RE.sub(" ", _FENCED_CODE_RE.sub(" ", text))
        cleaned = clean_for_speech(ready.split('`', 1)[0])
        return sentences(cleaned) if cleaned else []


class SpeechStream:
    """Akış sırasında tamamlanan her cümleyi beklemeden sırayla seslendirir."""

    def __init__(
        self,
        speaker: Speaker,
        on_level: Callable[[float], None] | None = None,
        on_sentence: Callable[[str], None] | None = None,
    ) -> None:
        self._speaker = speaker
        self._turn = speaker._turn
        self._on_level = on_level
        self._on_sentence = on_sentence
        self._buf = SentenceBuffer()
        self._q: queue.Queue[str | None] = queue.Queue()
        self._closed = False
        self.spoke_any = False
        self._thread = threading.Thread(target=self._worker, name="tts-stream", daemon=True)
        self._thread.start()

    def push(self, delta: str) -> None:
        if self._closed or self._turn is not self._speaker._turn:
            return
        for sent in self._buf.feed(delta):
            self._q.put(sent)

    def finish(self) -> bool:
        if not self._closed:
            self._closed = True
            if self._turn is self._speaker._turn:
                for sent in self._buf.flush():
                    self._q.put(sent)
            self._q.put(None)
        self._thread.join(timeout=120)
        return self.spoke_any

    def _sentences(self) -> Iterable[str]:
        while self._turn is self._speaker._turn:
            try:
                sentence = self._q.get(timeout=0.1)
            except queue.Empty:
                continue
            if sentence is None:
                return
            yield sentence

    def _worker(self) -> None:
        import sounddevice as sd
        with self._speaker._lock:
            self._speaker._stop.clear()
            if self._turn is not self._speaker._turn:
                return
            self._speaker.speaking.set()
            try:
                def started(sent):
                    self.spoke_any = True
                    if self._on_sentence:
                        self._on_sentence(sent)

                self._speaker._speak(sd, self._sentences(), self._on_level, started)
            except Exception:
                log.exception("Akışlı seslendirme hatası")
            finally:
                self._speaker.speaking.clear()
                if self._on_level:
                    self._on_level(0.0)


class Speaker:
    def __init__(self) -> None:
        from piper import PiperVoice
        self.engine = current_tts_engine()
        self.voice_path = current_piper_voice()
        self.voice = PiperVoice.load(str(self.voice_path), use_cuda=False)
        self._stop = threading.Event()
        self._turn = object()  # İptalden sonra yeni akış eski durdurma bayrağını devralmaz.
        self._lock = threading.Lock()  # aynı anda tek konuşma
        self.speaking = threading.Event()
        self._zonos_warned = False
        self._zonos_retry_after = 0.0
        self._zonos_proc: subprocess.Popen | None = None
        if self.engine == "zonos3":
            self._ensure_zonos_server()

    def _ensure_zonos_server(self) -> None:
        if getattr(self, "engine", "piper") != "zonos3":
            return
        proc = getattr(self, "_zonos_proc", None)
        if proc is not None and proc.poll() is None:
            return
        self._zonos_proc = start_zonos_server()
        if self._zonos_proc is None and not zonos_server_alive():
            has_local = settings.zonos_server.is_file() or settings.zonos_cli.is_file()
            cooldown = ZONOS_RETRY_COOLDOWN if has_local else ZONOS_UNINSTALLED_COOLDOWN
            self._zonos_retry_after = time.monotonic() + cooldown

    @property
    def label(self) -> str:
        if getattr(self, "engine", "piper") == "zonos3":
            if time.monotonic() < getattr(self, "_zonos_retry_after", 0.0):
                return "ZONOS3-Mini · Piper yedek"
            return "ZONOS3-Mini" if zonos_available() else "ZONOS3-Mini · Piper yedek"
        vp = getattr(self, "voice_path", settings.tts_voice)
        return f"Piper · {_voice_display_name(vp)}"

    def reload(self, engine: str | None = None, voice_path: Path | None = None) -> str:
        from piper import PiperVoice
        with self._lock:
            if engine in TTS_ENGINES:
                self.engine = engine
                self._zonos_warned = False
                self._zonos_retry_after = 0.0
                if engine == "zonos3":
                    self._ensure_zonos_server()
            if voice_path and voice_path.is_file() and voice_path.resolve() != self.voice_path.resolve():
                self.voice = PiperVoice.load(str(voice_path), use_cuda=False)
                self.voice_path = voice_path
            return self.label

    def close(self) -> None:
        self.stop()
        proc = getattr(self, "_zonos_proc", None)
        self._zonos_proc = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def _synthesize_piper(self, text: str) -> tuple[np.ndarray, int]:
        from piper.config import SynthesisConfig
        config = SynthesisConfig(**dialogue.profile.piper_options(settings.tts_length_scale))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            self.voice.synthesize_wav(text, wav, syn_config=config)
        return _wav_bytes_to_pcm(buf.getvalue())

    def _synthesize_zonos_http(self, text: str) -> tuple[np.ndarray, int]:
        payload: dict[str, object] = {"text": text, "language": "tr", "stream": False}
        ref = settings.zonos_ref_audio.strip()
        if ref and Path(ref).is_file():
            payload["speaker_audio_base64"] = base64.b64encode(Path(ref).read_bytes()).decode("ascii")
        url = f"{settings.zonos_url.rstrip('/')}/v2/generate"
        resp = httpx.post(url, json=payload, timeout=httpx.Timeout(connect=1.0, read=90.0, write=15.0, pool=5.0))
        resp.raise_for_status()
        return _wav_bytes_to_pcm(resp.content)

    def _synthesize_zonos_cli(self, text: str) -> tuple[np.ndarray, int]:
        fd, tmp = tempfile.mkstemp(suffix=".wav", prefix="zyros-zonos-")
        os.close(fd)
        out_path = Path(tmp)
        try:
            cmd = [str(settings.zonos_cli), str(settings.zonos_model), "--tts", text, str(out_path)]
            ref = settings.zonos_ref_audio.strip()
            if ref and Path(ref).is_file():
                cmd += ["--clone", ref]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90, creationflags=NO_WINDOW)
            if proc.returncode != 0 or not out_path.is_file():
                raise RuntimeError(proc.stderr.strip()[:200] or "zonos3-cli başarısız")
            return _wav_bytes_to_pcm(out_path.read_bytes())
        finally:
            try:
                out_path.unlink(missing_ok=True)
            except OSError:
                pass

    def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        if getattr(self, "engine", "piper") == "zonos3":
            if time.monotonic() >= getattr(self, "_zonos_retry_after", 0.0):
                try:
                    return self._synthesize_zonos_http(text)
                except Exception as exc:
                    if settings.zonos_cli.is_file() and settings.zonos_model.is_file():
                        try:
                            return self._synthesize_zonos_cli(text)
                        except Exception as cli_exc:
                            exc = cli_exc
                    has_local = settings.zonos_server.is_file() or settings.zonos_cli.is_file()
                    cooldown = ZONOS_RETRY_COOLDOWN if has_local else ZONOS_UNINSTALLED_COOLDOWN
                    self._zonos_retry_after = time.monotonic() + cooldown
                    if not getattr(self, "_zonos_warned", False):
                        self._zonos_warned = True
                        log.warning("ZONOS3-Mini erişilemedi (%s); Piper sesine geçiliyor.", exc)
        return self._synthesize_piper(text)

    def open_stream(
        self,
        on_level: Callable[[float], None] | None = None,
        on_sentence: Callable[[str], None] | None = None,
    ) -> SpeechStream:
        return SpeechStream(self, on_level=on_level, on_sentence=on_sentence)

    def say(self, text: str, on_level=None) -> None:
        """Metni cümle cümle seslendirir; stop() ile kesilebilir. on_level(0..1) HUD animasyonu içindir."""
        import sounddevice as sd
        turn = self._turn
        with self._lock:
            if turn is not self._turn:
                return
            self._stop.clear()
            self.speaking.set()
            self._say_locked(sd, text, on_level)

    def _say_locked(self, sd, text: str, on_level) -> None:
        try:
            self._speak(sd, sentences(clean_for_speech(text)), on_level)
        finally:
            self.speaking.clear()
            if on_level:
                on_level(0.0)

    def _speak(self, sd, parts: Iterable[str], on_level, on_sentence=None) -> None:
        """Oynatma sürerken en fazla bir sonraki cümleyi hazırla."""
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="tts-play") as player:
            playing = None
            for sentence in parts:
                if self._stop.is_set():
                    break
                audio, rate = self.synthesize(sentence if language.ENGLISH else spoken_units(sentence))
                if playing is not None:
                    playing.result()
                if self._stop.is_set():
                    break
                if on_sentence:
                    on_sentence(sentence)
                playing = player.submit(self._play, sd, audio, rate, on_level)
            if playing is not None:
                playing.result()

    def _play(self, sd, audio: np.ndarray, rate: int, on_level) -> None:
        if rate <= 0 or not len(audio):
            raise ValueError("Boş veya geçersiz konuşma sesi.")
        try:
            output = sd.OutputStream(samplerate=rate, channels=1, dtype="int16")
        except sd.PortAudioError:
            native = int(sd.query_devices(kind="output")["default_samplerate"])
            if native == rate or native <= 0 or self._stop.is_set():
                raise
            count = max(1, round(len(audio) * native / rate))
            audio = np.interp(np.arange(count) * rate / native,
                              np.arange(len(audio)), audio.reshape(-1)).astype(np.int16)
            rate = native
            output = sd.OutputStream(samplerate=rate, channels=1, dtype="int16")
        block = max(1, rate // 20)
        with output as stream:
            for start in range(0, len(audio), block):
                if self._stop.is_set():
                    stream.abort()
                    return
                chunk = audio[start:start + block]
                if dialogue.profile.echo:
                    dialogue.playback.output(chunk, rate)
                stream.write(chunk.reshape(-1, 1))
                if start == 0:
                    dialogue.timings.mark("audio")
                if on_level:
                    on_level(min(1.0, float(np.sqrt(np.mean((chunk / 32768.0) ** 2))) * 6))

    def stop(self) -> None:
        self._turn = object()
        self._stop.set()


def build_chime(kind: str = "wake", rate: int = 24000) -> np.ndarray:
    """Uyandırma veya bildirim için kısa, yumuşak harmonik ses dalgası üretir."""
    def _tone(freq: float, dur_s: float, amp: float) -> np.ndarray:
        n = max(1, int(rate * dur_s))
        t = np.arange(n, dtype=np.float32) / float(rate)
        env = np.hanning(n).astype(np.float32)
        wave_s = np.sin(2.0 * np.pi * freq * t) + 0.25 * np.sin(4.0 * np.pi * freq * t)
        return (wave_s * env * amp).astype(np.float32)

    if kind == "done":
        return _tone(660.0, 0.08, 0.14)
    gap = np.zeros(int(rate * 0.015), dtype=np.float32)
    return np.concatenate([_tone(587.33, 0.07, 0.18), gap, _tone(880.0, 0.095, 0.18)])


def play_chime(kind: str = "wake") -> bool:
    """Anlık onay sesini engellemeden (non-blocking) çalar."""
    try:
        import sounddevice as sd
        wave_arr = build_chime(kind, rate=24000)
        sd.play(wave_arr, samplerate=24000, blocking=False)
        return True
    except Exception:
        return False

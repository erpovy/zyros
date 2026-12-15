"""Yerel toplantı dökümü, görev çıkarma ve süre sınırına bağlı WAV kaydı."""
import json
import os
from pathlib import Path
import re
import wave

TASK = re.compile(r"\b(?:görev|aksiyon|yapılacak\w*|sorumlu|todo|action item|teslim|son tarih|"
                  r"\w+(?:acak|ecek)(?:tır|tir|lar|ler)?|\w+(?:acağım|eceğim|acağız|eceğiz)|"
                  r"\w+(?:malı|meli)(?:yız|yiz)?|will|must|needs? to)\b", re.I)


def _tasks(text):
    sentences = (s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text))
    matches = list(dict.fromkeys(s[:350] for s in sentences if TASK.search(s)))
    if not matches:
        return "Belirgin görev ifadesi bulunamadı."
    return "Olası görevler\n" + "\n".join(f"- {s}" for s in matches[:20])


def _model_dir():
    root = Path(os.getenv("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    pref = root / "prefs.json"
    if pref.is_file():
        chosen = json.loads(pref.read_text(encoding="utf-8")).get("asr_model")
        if chosen and (Path(chosen) / "model.bin").is_file():
            return Path(chosen)
    configured = Path(os.getenv("ZYROS_ASR_DIR") or r"E:\QairaData\models\speech-chat\asr")
    portable = root / "models" / "asr"
    for folder in (configured, portable, *portable.glob("*/"), *configured.parent.glob("asr-profiles/*/")):
        if (folder / "model.bin").is_file():
            return folder
    return None


def _transcribe(source):
    model_dir = _model_dir()
    if not model_dir:
        return "HATA: Yerel Whisper modeli bulunamadı. ZYROS_ASR_DIR ayarını kontrol edin."
    from faster_whisper import WhisperModel
    model = WhisperModel(str(model_dir), device="cpu", compute_type="int8", local_files_only=True)
    segments, _ = model.transcribe(str(source), beam_size=1, vad_filter=True)
    lines = [s.text.strip() for s in segments if s.text.strip()]
    if not lines:
        return "HATA: Kayıtta konuşma bulunamadı."
    text = " ".join(lines)
    return f"{_tasks(text)}\n\nDöküm\n{text}"


def _record(out, seconds):
    import sounddevice as sd
    audio = sd.rec(seconds * 16000, samplerate=16000, channels=1, dtype="int16", blocking=True)
    with out.open("xb") as stream, wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        wav.writeframes(audio.tobytes())
    return f"{seconds} saniyelik WAV kaydedildi • {out}. Döküm için transcribe kullanın."


def run(action: str = "", text: str = "", path: str = "", destination: str = "",
        seconds: int = 0, consent: bool = False) -> str:
    try:
        if action == "tasks":
            return _tasks(text) if text.strip() else "HATA: Toplantı metni gerekli."
        if action == "record":
            if consent is not True or type(seconds) is not int or not 1 <= seconds <= 120:
                return "HATA: Katılımcıların açık kayıt izni ve 1–120 saniye arasında süre gerekli."
            out = Path(destination).expanduser()
            if out.suffix.lower() != ".wav" or out.exists() or not out.parent.is_dir():
                return "HATA: Var olan bir klasörde yeni .wav hedefi gerekli."
            return _record(out, seconds)
        if action == "transcribe":
            source = Path(path).expanduser()
            if source.suffix.lower() not in {".wav", ".flac", ".mp3", ".ogg", ".m4a", ".mp4", ".webm"} or not source.is_file():
                return "HATA: Geçerli bir yerel ses veya video dosyası seçin."
            return _transcribe(source)
        return "HATA: tasks, transcribe veya record seçin."
    except Exception as exc:
        return f"HATA: Toplantı işlemi tamamlanamadı ({type(exc).__name__})."

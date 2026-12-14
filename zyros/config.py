"""Zyros ayarları. Ortam değişkenleri veya proje kökündeki .env dosyası ile değiştirilir."""
from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

IS_FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
ROOT = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent.parent


def _default_user_dir(sub: str) -> str:
    if IS_FROZEN and not (ROOT / ".portable").exists():
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".zyros")) / "Zyros"
        return str(base / sub)
    return str(ROOT / sub)


def _resolve_writable_dir(env_name: str, sub: str) -> Path:
    explicit = os.environ.get(env_name, "").strip()
    if explicit:
        p = Path(explicit)
        p.mkdir(parents=True, exist_ok=True)
        return p
    candidates = [
        Path(_default_user_dir(sub)),
        ROOT / sub,
        Path(tempfile.gettempdir()) / "Zyros" / sub,
    ]
    for cand in candidates:
        try:
            cand.mkdir(parents=True, exist_ok=True)
            return cand
        except OSError:
            continue
    return Path(tempfile.gettempdir()) / "Zyros" / sub


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        val = value.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        os.environ.setdefault(key.strip(), val)


_load_dotenv(ROOT / ".env")


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    name: str = _env("ZYROS_NAME", "Zyros")
    # "local": ücretsiz yerel model (varsayılan). "gemini": ücretsiz katman, GEMINI_API_KEY ister.
    # "claude" ücretlidir, sadece açıkça seçilirse.
    brain: str = _env("ZYROS_BRAIN", "local")
    gemini_model: str = _env("ZYROS_GEMINI_MODEL", "gemini-4-hydrogen")
    claude_model: str = _env("ZYROS_CLAUDE_MODEL", "claude-opus-5-5")
    claude_effort: str = _env("ZYROS_CLAUDE_EFFORT", "medium")
    llama_url: str = _env("ZYROS_LLAMA_URL", "http://127.0.0.1:8090")
    llama_server: Path = Path(_env("ZYROS_LLAMA_SERVER", r"E:\QairaData\bin\llama.cpp\llama-server.exe"))
    llama_model: Path = Path(_env("ZYROS_LLAMA_MODEL", r"E:\QairaData\models\gemma-4-E4B-it-Q4_K_M.gguf"))
    llama_ctx: int = int(_env("ZYROS_LLAMA_CTX", "16384"))
    llama_batch: int = int(_env("ZYROS_LLAMA_BATCH", "1024"))
    llama_ubatch: int = int(_env("ZYROS_LLAMA_UBATCH", "256"))
    llama_kv_type: str = _env("ZYROS_LLAMA_KV_TYPE", "auto")
    llama_threads: int = int(_env("ZYROS_LLAMA_THREADS", "0"))
    llama_cpu_moe: int = int(_env("ZYROS_LLAMA_CPU_MOE", "0"))
    llama_thinking: bool = _env("ZYROS_LOCAL_THINKING", "0").strip().lower() in ("1", "true", "yes", "on")
    # Ayarlar panelinde listelenecek GGUF modellerinin arandığı klasörler (";" ile ayrılır).
    model_dirs: tuple[Path, ...] = field(default_factory=lambda: tuple(
        Path(p) for p in _env("ZYROS_MODEL_DIRS", r"E:\QairaData\models;E:\QairaData\EXMODELS").split(";") if p.strip()))
    asr_dir: Path = Path(_env("ZYROS_ASR_DIR", r"E:\QairaData\models\speech-chat\asr"))
    asr_device: str = _env("ZYROS_ASR_DEVICE", "auto")
    tts_engine: str = _env("ZYROS_TTS_ENGINE", "piper")
    tts_dir: Path = Path(_env("ZYROS_TTS_DIR", r"E:\QairaData\models\speech-chat\tts"))
    tts_voice: Path = Path(_env("ZYROS_TTS_VOICE", r"E:\QairaData\models\speech-chat\tts\fahrettin\tr_TR-fahrettin-medium.onnx"))
    tts_length_scale: float = float(_env("ZYROS_TTS_LENGTH_SCALE", "1.05"))
    zonos_url: str = _env("ZYROS_ZONOS_URL", "http://127.0.0.1:1919")
    zonos_server: Path = Path(_env("ZYROS_ZONOS_SERVER", r"E:\QairaData\bin\zonos3\zonos3-server.exe"))
    zonos_cli: Path = Path(_env("ZYROS_ZONOS_CLI", r"E:\QairaData\bin\zonos3\zonos3-cli.exe"))
    zonos_model: Path = Path(_env("ZYROS_ZONOS_MODEL", r"E:\QairaData\models\speech-chat\zonos3\backbone-ptq.gguf"))
    zonos_ref_audio: str = _env("ZYROS_ZONOS_REF_AUDIO", "")
    data_dir: Path = field(default_factory=lambda: _resolve_writable_dir("ZYROS_DATA_DIR", "data"))
    skills_dir: Path = field(default_factory=lambda: _resolve_writable_dir("ZYROS_SKILLS_DIR", "skills"))
    wake_words: tuple[str, ...] = field(default_factory=lambda: tuple(
        w.strip() for w in _env(
            "ZYROS_WAKE_WORDS",
            "zyros,ziros,zairos,zayros,sayros,ziroz,zyroz,zeyros,cyros,siros,"
            "zayrus,zayruz,zayroz,zyrus,cyrus,sirus,siroz,ziro,zayro,"
            "ziyros,ziyroz,xiros,zaros,zayras,zayris,zeyris",
        ).split(",") if w.strip()
    ))
    hotkey: str = _env("ZYROS_HOTKEY", "ctrl+alt+z")
    select_hotkey: str = _env("ZYROS_SELECT_HOTKEY", "ctrl+alt+x")
    max_tool_steps: int = int(_env("ZYROS_MAX_TOOL_STEPS", "25"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "zyros.db"


settings = Settings()

"""İsteğe bağlı model yönlendirme, yerel kaynak yönetimi ve görev ölçümleri."""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import sqlite3
from contextlib import closing
import time
from pathlib import Path

import psutil

from zyros.brain.base import TASK_CANCELLED_REPLY, Brain, EventSink, UnconfiguredBrain
from zyros.config import settings
from zyros.fastpath import cache_stats
from zyros.tools.registry import Registry
from zyros.voice.wake import normalize

log = logging.getLogger(__name__)
PROFILES = {
    "default": ("Standart", ""),
    "work": ("İş", "Sonuçları, sorumluları ve tarihleri öne çıkar. Profesyonel ve kısa konuş."),
    "gaming": ("Oyun", "Tek cümleyle yanıt ver. Açık oyunun odağını izinsiz değiştirme."),
    "coding": ("Yazılım", "Önce mevcut kodu incele, küçük değişiklikler yap ve test sonuçlarını belirt."),
    "design": ("Tasarım", "Görsel hiyerarşi, renk, okunabilirlik ve erişilebilirliği değerlendir."),
    "personal": ("Kişisel", "Günlük plan ve tercihleri gözet. Sade ve samimi bir dil kullan."),
}
_CLOUD = ("gemini", "claude")
_RATES = tuple(f"{provider}_{side}" for provider in _CLOUD for side in ("input", "output"))
_DEFAULTS = {"mode": "manual", "profile": "default", "adaptive": False, "idle_minutes": 0,
             "cloud_min_words": 0,
             "monthly_tokens": 0, "monthly_usd": 0,
             **dict.fromkeys(_RATES)}
_PRIVATE = re.compile(
    r"\b(?:gizli|ozel|kisisel|yerel|cevrimdisi|bulut\w* (?:gonderme|kullanma)|offline|private|"
    r"sifre|parola|password|secret|api ?(?:key|anahtar)|anahtarim|token|bearer|iban|banka|kartim|"
    r"kredi kart|kimli[kg]|sagli[kg]|tibbi|maas|e ?posta|e ?mail|mailim|adresim|telefonum|rehberim|"
    r"ekran|pano|dosya|klasor|belge|hafiza|gecmis|notlarim|takvim|bilgi tabani|secili metin|"
    r"masaustu|mesajlarim|hesabim|ozgecmis|screenshot|clipboard|confidential|"
    r"sk [a-z0-9]{10}|aiza[a-z0-9]{10})"
)
_SENSITIVE_PATTERN = re.compile(r"@|[a-zA-Z]:[\\/]|\\{2}|(?:\d[\s()-]*){7}|/(?:home|Users|etc)/")
_COMPLEX = re.compile(
    r"\b(?:analiz|arastir|karsilastir|strateji|mimari|tasarla|planla|ayrintili|detayli|"
    r"rapor|algoritma|kod yaz|kodla|debug|refactor|gelistir|adim adim|optimize|incele)"
)


def choose_route(choice: str, command: str, mode: str, attachments: bool = False,
                 cloud_min_words: int = 0) -> tuple[str, str]:
    """Hiçbir seçim kullanıcı tarafından seçilmemiş bir bulut sağlayıcısına yükseltilmez."""
    if mode == "manual":
        return choice, "Elle seçilen model"
    if mode != "auto" or choice not in _CLOUD:
        return "local", "Yalnızca yerel model"
    norm = " ".join(normalize(command).split())
    if attachments or _PRIVATE.search(norm) or _SENSITIVE_PATTERN.search(command):
        return "local", "Ek veya hassas içerik"
    count = len(norm.split())
    if count < cloud_min_words:
        return "local", "Bulut için belirlenen kelime eşiğinin altında"
    if _COMPLEX.search(norm) or count >= 30:
        return choice, "Kapsamlı görev"
    return "local", "Kısa görev"


def _validated(data: dict) -> dict:
    if not isinstance(data, dict) or data.keys() - _DEFAULTS.keys():
        raise ValueError("Geçersiz yönlendirme ayarı.")
    out = {**_DEFAULTS, **data}
    if out["mode"] not in ("manual", "auto", "private") or out["profile"] not in tuple(PROFILES):
        raise ValueError("Model seçimi veya profil geçersiz.")
    if type(out["adaptive"]) is not bool:
        raise ValueError("Uyarlama seçimi geçersiz.")
    if type(out["idle_minutes"]) is not int or not 0 <= out["idle_minutes"] <= 1440:
        raise ValueError("Boşta kalma süresi 0 ile 1440 dakika arasında olmalı.")
    if type(out["cloud_min_words"]) is not int or not 0 <= out["cloud_min_words"] <= 500:
        raise ValueError("Bulut eşiği 0 ile 500 kelime arasında olmalı.")
    for name in _RATES:
        value = out[name]
        if value is not None and (type(value) not in (int, float) or not 0 <= value <= 1_000_000):
            raise ValueError("Birim ücret sıfır veya pozitif bir sayı olmalı.")
    if (type(out["monthly_tokens"]) is not int or not 0 <= out["monthly_tokens"] <= 10**10
            or type(out["monthly_usd"]) not in (float, int) or not 0 <= out["monthly_usd"] <= 10**6):
        raise ValueError("Aylık limit geçersiz.")
    return out


def _read(path: Path) -> dict:
    try:
        return _validated(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return _DEFAULTS.copy()
    except (OSError, ValueError):
        # Bozulan bir gizlilik ayarı bulut erişimini kendiliğinden açmasın.
        log.warning("Model tercihleri okunamadı, yerel yönlendirme etkin.")
        return {**_DEFAULTS, "mode": "private"}


def _gpu_status() -> dict:
    exe = shutil.which("nvidia-smi")
    if exe:
        try:
            proc = subprocess.run(
                [exe, "--query-gpu=name,memory.total,memory.used,utilization.gpu", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            name, total, used, load = proc.stdout.splitlines()[0].split(",")
            return {"name": name.strip(), "vram": round(int(total) / 1024, 1),
                    "free": round((int(total) - int(used)) / 1024, 1), "load": int(load)}
        except (IndexError, OSError, ValueError, subprocess.SubprocessError):
            pass
    return {}


def resource_limits(cpu: float, cores: int, ram: float, available: float, gpu: dict, profile: str) -> dict:
    """Donanım kapasitesinden model öner, anlık baskıya göre sonraki çalışma sınırlarını belirle."""
    vram = gpu.get("vram", 0)
    if ram >= 16 and vram >= 12 and cores >= 4:
        model = "Gemma 4 12B · Q4"
    elif ram >= 12 or (vram >= 6 and ram >= 8):
        model = "Gemma 4 E4B · Q4"
    else:
        model = "1–3B · Q4 GGUF"
    busy = (cpu >= 80 or available < max(3, ram * .15) or gpu.get("load", 0) >= 85
            or (vram and gpu.get("free", vram) < 1.5) or profile == "gaming")
    limited = busy or ram < 12 or cores < 4
    return {
        "model": model,
        "level": "Tasarruf" if limited else "Dengeli",
        "threads": max(1, cores // 2 if busy else cores - 1),
        "context": 8192 if limited else 16384,
        "batch": 256 if limited else 1024,
        "ubatch": 64 if limited else 256,
        "tokens": 1024 if busy else 2048 if limited else 4096,
    }


def hardware_info(profile: str) -> dict:
    mem = psutil.virtual_memory()
    ram, free = round(mem.total / 1024**3, 1), round(mem.available / 1024**3, 1)
    cores = psutil.cpu_count(logical=False) or os.cpu_count() or 1
    cpu = psutil.cpu_percent(interval=.05)
    gpu = _gpu_status()
    return {"cpu": cpu, "cores": cores, "ram": ram, "free": free, "gpu": gpu,
            **resource_limits(cpu, cores, ram, free, gpu, profile)}


def launch_limits(data_dir: Path) -> dict:
    config = _read(data_dir / "routing.json")
    return hardware_info(config["profile"]) if config["adaptive"] else {}


def _is_local_url() -> bool:
    return bool(re.fullmatch(r"https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?/?",
                             settings.llama_url, re.I))


class RoutingManager:
    def __init__(self, data_dir: Path) -> None:
        self._path = Path(data_dir) / "routing.json"
        self._config = _read(self._path)
        self._lock = threading.RLock()
        self._local: Brain | None = None
        self._cloud: Brain | None = None
        self._primary: Brain | None = None
        self.active: Brain | None = None
        self._last_local = time.monotonic()
        self._last: dict = {}
        self._hardware: dict = {}
        self._sampled = 0.0
        self._reset_pending = False

    def monthly(self, provider=None, incoming=0, outgoing=0):
        month = time.strftime("%Y-%m")
        with closing(sqlite3.connect(self._path.with_name("usage.db"), timeout=5)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS totals(month TEXT PRIMARY KEY, tokens INTEGER, usd REAL, unknown INTEGER)")
            if provider in _CLOUD:
                a, b = (self._config[f"{provider}_{k}"] for k in ("input", "output"))
                unknown = a is None or b is None
                cost = 0 if unknown else (incoming*a + outgoing*b)/1e6
                db.execute("""INSERT INTO totals VALUES(?,?,?,?) ON CONFLICT(month) DO UPDATE SET
                    tokens=tokens+excluded.tokens, usd=usd+excluded.usd, unknown=unknown+excluded.unknown""",
                    (month, incoming+outgoing, cost, int(unknown)))
            tokens, usd, unknown = db.execute("SELECT tokens,usd,unknown FROM totals WHERE month=?", (month,)).fetchone() or (0,0,0)
        return dict(month=month, tokens=tokens, usd=usd, unknown=unknown)

    def _limit(self, provider):
        cfg = self._config
        if provider not in _CLOUD or not (cfg["monthly_tokens"] or cfg["monthly_usd"]):
            return ""
        spent = self.monthly()
        if cfg["monthly_tokens"] and spent["tokens"] >= cfg["monthly_tokens"]:
            return "Aylık bulut token limiti doldu."
        if cfg["monthly_usd"]:
            if any(cfg[f"{provider}_{k}"] is None for k in ("input", "output")):
                return "USD sınırı için model ücretlerini girin."
            if spent["usd"] >= cfg["monthly_usd"]:
                return "Aylık bulut harcama limiti doldu."
        return ""

    def prefix(self) -> str:
        name, guidance = PROFILES[self._config["profile"]]
        return f"[Profil · {name}] {guidance}\n" if guidance else ""

    def _sample(self, refresh: bool = False) -> dict:
        if refresh or not self._hardware or time.monotonic() - self._sampled > 10:
            profile = self._config["profile"]
            sample = hardware_info(profile)
            if profile == self._config["profile"]:
                self._hardware = sample
                self._sampled = time.monotonic()
            return sample
        return self._hardware

    def action(self, action: str, payload: dict | None = None) -> dict:
        message = ""
        if action == "save":
            if not isinstance(payload, dict):
                return {"ok": False, "message": "Geçersiz yönlendirme ayarı."}
            if not self._lock.acquire(blocking=False):
                return {"ok": False, "message": "Görevin bitmesini bekleyin."}
            try:
                config = _validated({**self._config, **payload})
                self._path.parent.mkdir(exist_ok=True, parents=True)
                temp = self._path.with_suffix(".tmp")
                temp.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
                temp.replace(self._path)
                mode_changed = config["mode"] != self._config["mode"]
                self._config = config
                self._hardware = {}
                if mode_changed:
                    self.reset()
                message = "Model tercihleri kaydedildi."
            except (ValueError, TypeError) as exc:
                return {"ok": False, "message": str(exc)}
            except OSError:
                return {"ok": False, "message": "Model tercihleri kaydedilemedi."}
            finally:
                self._lock.release()
        elif action != "state":
            return {"ok": False, "message": "Geçersiz işlem."}
        refresh = action == "state" and isinstance(payload, dict) and payload.get("refresh") is True
        return {"ok": True, "message": message, "settings": self._config.copy(), "hardware": self._sample(refresh),
                "profiles": {key: {"name": name, "guide": guide} for key, (name, guide) in PROFILES.items()},
                "usage": self.last_usage(), "cache": cache_stats()}

    def cancel(self) -> None:
        active = self.active
        if active is not None:
            active.cancel()

    def reset(self) -> None:
        """Model/konuşma geçişinde ikincil geçmişi ve kendi yerel sürecimizi bırak."""
        self._reset_pending = True
        if not self._lock.acquire(blocking=False):
            return
        try:
            if self._local is not None:
                try:
                    self._local.close()
                except (OSError, subprocess.SubprocessError):
                    log.warning("Yardımcı yerel model kapatılamadı.", exc_info=True)
            self._local = self._cloud = self._primary = None
            self._last_local = time.monotonic()
            self._reset_pending = False
        finally:
            self._lock.release()

    def tick(self, brain: Brain | None) -> None:
        minutes = self._config["idle_minutes"]
        if not minutes or not self._lock.acquire(blocking=False):
            return
        try:
            if self.active is None and time.monotonic() - self._last_local >= minutes * 60:
                target = self._local or brain
                if getattr(target, "model_path", None) and target.unload():
                    log.info("Boşta kalan yerel model bellekten çıkarıldı.")
        finally:
            self._lock.release()

    def _local_brain(self, selected: Brain) -> Brain:
        if self._local is None:
            from zyros.brain.local import LocalBrain
            self._local = LocalBrain(selected.registry, selected.facts, selected.confirm, replace_server=False)
        return self._local

    def _isolated_cloud(self, selected: Brain) -> Brain:
        if self._cloud is None or self._primary is not selected:
            # SDK istemcisini kullan, fakat yerel geçmişi, belleği ve masaüstü araçlarını paylaşma.
            cloud = copy.copy(selected)
            cloud.messages = []
            cloud._cancel = threading.Event()
            cloud._active_stream = None
            cloud.isolated = True
            cloud.facts = lambda: ""
            allowed = Registry()
            registry = getattr(selected, "registry", None)
            if registry is not None:
                allowed.policy_check = registry.policy_check
                allowed.before_tool = registry.before_tool
                allowed.after_tool = registry.after_tool
                for name in ("get_datetime", "web_search"):
                    tool = registry.get(name)
                    if tool:
                        allowed.add(tool)
            cloud.registry = allowed
            self._primary, self._cloud = selected, cloud
        return self._cloud

    def see(self, brain: Brain, choice: str, prompt: str, image: str) -> str:
        with self._lock:
            if self._reset_pending and self.active is None:
                self.reset()
            target = self.active or brain
            private = self._config["mode"] != "manual"
            if private and self.active is None and choice in _CLOUD and _is_local_url():
                target = self._local_brain(brain)
            if private and (not getattr(target, "model_path", None) or not _is_local_url()):
                raise RuntimeError("Bu yönlendirmede ekran yalnızca yerel modelle incelenebilir.")
            if getattr(target, "model_path", None):
                target.loopback_only = private
                self._last_local = time.monotonic()
            if choice not in _CLOUD or private:
                return target.see(prompt, image)
            if reason := self._limit(choice):
                raise RuntimeError(reason)
            if self.active is not None:
                return target.see(prompt, image)
            target.start_usage()
            target.usage_sink = lambda a, b: self.monthly(choice, a, b)
            try:
                return target.see(prompt, image)
            finally:
                target.usage_sink = None

    def last_usage(self) -> dict:
        return self._last.copy()

    def record_fast(self, ms: int) -> None:
        self._last = {"provider": "fast", "model": "Hızlı komut", "reason": "Doğrudan araç", "ms": ms,
                      "calls": 0, "input_tokens": 0, "output_tokens": 0, "cost": 0.0, "estimated": False}

    def _record(self, brain: Brain | None, provider: str, reason: str, start: float) -> None:
        stats = getattr(brain, "usage", {}) if brain is self.active else {}
        model = getattr(brain, "label", "Model yüklenemedi")
        cost = 0.0
        if provider in _CLOUD and brain is not None and not isinstance(brain, UnconfiguredBrain):
            model = settings.claude_model if provider == "claude" else settings.gemini_model
            incoming, outgoing = self._config[f"{provider}_input"], self._config[f"{provider}_output"]
            if incoming is None or outgoing is None or not stats.get("calls"):
                cost = None
            else:
                cost = round((incoming * stats["input_tokens"] + outgoing * stats["output_tokens"]) / 1e6, 8)
        self._last = {"provider": provider, "model": model, "reason": reason, "cost": cost,
                      "ms": round((time.monotonic() - start) * 1000), "estimated": False, "calls": 0,
                      "input_tokens": 0, "output_tokens": 0, **stats}

    def respond(self, brain: Brain, choice: str, command: str, applied: str, emit: EventSink,
                images: list[str] | None = None, attachments: bool = False, cancel_event: threading.Event | None = None,
                cloud_prompt: str | None = None) -> str:
        with self._lock:
            if self._reset_pending:
                self.reset()
            self._last = {}
            start = time.monotonic()
            mode = self._config["mode"]
            provider, reason = choose_route(choice, command, mode, attachments or bool(images),
                                            self._config["cloud_min_words"])
            limit = self._limit(provider)
            if limit:
                if mode != "auto":
                    return "HATA: " + limit
                provider, reason = "local", limit
            target = None
            try:
                if cancel_event and cancel_event.is_set():
                    return TASK_CANCELLED_REPLY
                if provider == "local" and mode != "manual" and not _is_local_url():
                    return "HATA: Yerel model adresi bu bilgisayarda değil. İstek gönderilmedi."
                if isinstance(brain, UnconfiguredBrain):
                    target = brain
                elif provider == "local":
                    try:
                        target = brain if choice == "local" else self._local_brain(brain)
                        if hasattr(target, "ensure_ready"):
                            target.ensure_ready()
                    except (OSError, RuntimeError, subprocess.SubprocessError):
                        log.warning("Yerel model açılamadı.", exc_info=True)
                        return "HATA: Yerel model açılamadı. Ayarlar’dan modeli kontrol edin. İstek buluta gönderilmedi."
                    if images and mode != "manual" and not getattr(target, "mmproj", None):
                        return "HATA: Görüntü destekli yerel model gerekiyor. Görsel buluta gönderilmedi."
                    if hasattr(target, "model_path"):
                        target.loopback_only = mode != "manual"
                        target.token_limit = self._sample()["tokens"] if self._config["adaptive"] else 4096
                elif mode == "auto":
                    target = self._isolated_cloud(brain)
                    applied = cloud_prompt if cloud_prompt is not None else self.prefix() + command
                else:
                    target = brain
                self.active = target
                if provider in _CLOUD:
                    target.usage_sink = lambda a, b: self.monthly(provider, a, b)
                    target.limit_check = lambda: self._limit(provider)
                if hasattr(target, "start_usage"):
                    target.start_usage()
                if mode != "manual":
                    emit("log", {"text": f"{reason} · {target.label}"})
                if cancel_event and cancel_event.is_set():
                    return TASK_CANCELLED_REPLY
                if images:
                    return target.respond(applied, emit, images=images)
                return target.respond(applied, emit)
            finally:
                self._record(target, provider, reason, start)
                if target is not None and provider in _CLOUD:
                    target.usage_sink = target.limit_check = None
                self.active = None
                if provider == "local":
                    self._last_local = time.monotonic()
                if self._reset_pending:
                    self.reset()

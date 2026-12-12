"""Yerel beyin: llama.cpp llama-server (OpenAI uyumlu) üzerinde gemma-4 ile araç döngüsü.

Sunucu çalışmıyorsa Qaira'nın ayarlarıyla başlatılır (GPU, q8 KV, --jinja araç çağrıları).
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import subprocess
from pathlib import Path
import time
from typing import Any

import httpx

from zyros import prefs
from zyros.brain.base import LOOP_ABORT_REPLY, Brain, EventSink, ToolLoopGuard, image_media_type
from zyros.brain.prompt import stamp, system_prompt
from zyros.config import settings

log = logging.getLogger(__name__)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
START_TIMEOUT = 120
MAX_HISTORY_MESSAGES = 40
MIN_MODEL_BYTES = 100 * 1024 ** 2   # daha küçük .gguf dosyaları (ör. mmproj, test) model değildir
STOP_TIMEOUT = 15


def current_model() -> Path:
    """HUD'da seçilen yerel model; seçim yoksa veya dosya kaybolduysa varsayılan."""
    chosen = prefs.load().get("local_model")
    return Path(chosen) if chosen and Path(chosen).is_file() else settings.llama_model


def find_models() -> list[dict[str, Any]]:
    """Model klasörlerindeki sohbet modellerini (.gguf) listeler."""
    seen: dict[str, dict[str, Any]] = {}
    for folder in settings.model_dirs:
        if not folder.is_dir():
            continue
        for path in folder.rglob("*.gguf"):
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if path.name.lower().startswith("mmproj") or size < MIN_MODEL_BYTES:
                continue
            seen[str(path).lower()] = {"path": str(path), "name": path.stem, "size_gb": round(size / 1024 ** 3, 1)}
    return sorted(seen.values(), key=lambda m: m["name"].lower())


def find_mmproj(model: Path) -> Path | None:
    """Modelin yanındaki görüntü projektörü (mmproj-*.gguf); adı modelin adını içermeli."""
    key = re.sub(r"[-._](q\d.*|iq\d.*|f16|bf16|f32)$", "", model.stem.lower())
    for candidate in sorted(model.parent.glob("mmproj*.gguf")):
        if key and key in candidate.stem.lower():
            return candidate
    return None


def _existing_api_key() -> str:
    key_file = settings.data_dir / "llama.key"
    try:
        return key_file.read_text(encoding="utf-8").strip() if key_file.is_file() else ""
    except OSError:
        return ""


def local_api_key() -> str:
    """Yerel llama-server için kalıcı yerel erişim anahtarı döndürür."""
    existing = _existing_api_key()
    if existing:
        return existing
    token = secrets.token_urlsafe(24)
    try:
        (settings.data_dir / "llama.key").write_text(token, encoding="utf-8")
    except OSError:
        pass
    return token


def served_model() -> str | None:
    """Çalışan llama-server'ın yüklediği model dosyası (bilinmiyorsa None)."""
    key = _existing_api_key()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        resp = httpx.get(f"{settings.llama_url}/props", headers=headers, timeout=2)
        if resp.status_code != 200:
            return None
        return resp.json().get("model_path")
    except (httpx.HTTPError, ValueError):
        return None


def server_alive() -> bool:
    try:
        return httpx.get(f"{settings.llama_url}/health", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def _stop_zyros_server(port: str) -> bool:
    """Aynı portta kalmış eski Zyros llama-server sürecini sonlandırır."""
    import psutil
    stopped = False
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmdline = " ".join(proc.info.get("cmdline") or [])
            if "zyros-local" in cmdline and str(port) in cmdline:
                proc.terminate()
                try:
                    proc.wait(STOP_TIMEOUT)
                except psutil.TimeoutExpired:
                    proc.kill()
                stopped = True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    if stopped:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and server_alive():
            time.sleep(0.2)
    return stopped


def start_server(model: Path, mmproj: Path | None = None, api_key: str = "") -> subprocess.Popen | None:
    port = settings.llama_url.rsplit(":", 1)[-1].strip("/")
    if server_alive():
        running = served_model()
        if running and Path(running).resolve() == model.resolve():
            return None
        _stop_zyros_server(port)
        if server_alive():
            if running:
                raise RuntimeError(f"{port} portunda başka bir model çalışıyor ({Path(running).stem}); önce onu kapat.")
            raise RuntimeError(f"{port} portunda başka bir sunucu çalışıyor (erişim reddedildi); önce onu kapat.")
    if not settings.llama_server.exists() or not model.is_file():
        raise RuntimeError(f"Yerel model bulunamadı: {settings.llama_server} / {model}")
    # -ngl verilmez: --fit katmanları GPU belleğine sığacak kadar yerleştirir (büyük modeller de açılır).
    cmd = [str(settings.llama_server), "-m", str(model), "--host", "127.0.0.1", "--port", port,
           "-c", str(settings.llama_ctx), "--fit", "on", "-np", "1", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0",
           "-b", "256", "-ub", "64", "--jinja", "--reasoning-format", "deepseek", "--alias", "zyros-local"]
    cmd += ["--mmproj", str(mmproj)] if mmproj else ["--no-mmproj"]
    if api_key:
        cmd += ["--api-key", api_key]
    with (settings.data_dir / "llama-server.log").open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(cmd, stdout=log_file, stderr=subprocess.STDOUT, creationflags=NO_WINDOW,
                                cwd=str(settings.llama_server.parent))
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"llama-server kapandı; ayrıntı: {settings.data_dir / 'llama-server.log'}")
        if server_alive():
            return proc
        time.sleep(1)
    proc.terminate()
    raise RuntimeError("llama-server zamanında hazır olmadı.")


class LocalBrain(Brain):
    """OpenAI uyumlu /chat/completions araç döngüsü; alt sınıflar uç noktayı değiştirir."""
    label = "Yerel (gemma-4)"
    model = "zyros-local"

    @property
    def endpoint(self) -> str:
        return f"{settings.llama_url}/v1/chat/completions"

    def headers(self) -> dict[str, str]:
        token = getattr(self, "_api_key", "")
        return {"Authorization": f"Bearer {token}"} if token else {}

    def __init__(self, registry, facts, confirm) -> None:
        super().__init__(registry, facts, confirm)
        self.model_path = current_model()
        self.label = f"Yerel ({self.model_path.stem})"
        self.mmproj = find_mmproj(self.model_path)
        token = local_api_key()
        self.process = start_server(self.model_path, self.mmproj, api_key=token)
        self._api_key = token
        self.messages: list[dict[str, Any]] = []

    def reset(self) -> None:
        self.messages = []

    def close(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(STOP_TIMEOUT)  # port boşalsın; yeni model hemen başlatılabilsin
            except subprocess.TimeoutExpired:
                self.process.kill()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and server_alive():
                time.sleep(0.15)
        else:
            _stop_zyros_server(settings.llama_url.rsplit(":", 1)[-1].strip("/"))

    def _tools(self) -> list[dict[str, Any]]:
        return [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in self.registry.all()]

    def _call(self) -> dict[str, Any]:
        body = {"model": self.model, "messages": [{"role": "system", "content": system_prompt(self.facts())}, *self.messages],
                "tools": self._tools(), "temperature": 0.4, "top_p": 0.95, "max_tokens": 4096}
        resp = httpx.post(self.endpoint, json=body, headers=self.headers(), timeout=300)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]

    def vision_error_message(self) -> str:
        return (f"{self.label} görüntüyü işleyemedi; bu model ekranı göremiyor olabilir "
                "(yerelde görüntü destekli model: gemma-4-E4B). "
                "look_at_screen aracını tekrar çağırma; ekranı okumak için read_screen_text veya list_screen_elements kullan.")

    def see(self, prompt: str, image_b64: str) -> str:
        body = {"model": self.model, "max_tokens": 800, "temperature": 0.2,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{image_media_type(image_b64)};base64,{image_b64}"}}]}]}
        try:
            resp = httpx.post(self.endpoint, json=body, headers=self.headers(), timeout=180)
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            log.error("Görüntü isteği reddedildi: %s %s", exc.response.status_code, exc.response.text[:300])
            if exc.response.status_code in (401, 403, 429):
                raise RuntimeError(self.error_message(exc)) from exc
            raise RuntimeError(self.vision_error_message()) from exc
        except httpx.HTTPError as exc:
            log.error("Görüntü isteği başarısız: %s", exc)
            raise RuntimeError(self.error_message(exc)) from exc
        choices = resp.json().get("choices") or []
        if not choices:
            raise RuntimeError(f"{self.label} görüntü için boş yanıt döndürdü.")
        return (choices[0]["message"].get("content") or "").strip()

    def error_message(self, exc: httpx.HTTPError) -> str:
        if isinstance(exc, httpx.HTTPStatusError):
            if exc.response.status_code == 401:
                return "Yerel model sunucusu yetki hatası verdi (401). Ayarlar'dan modeli yeniden seç."
            return f"Yerel model sunucusu hata verdi (HTTP {exc.response.status_code})."
        return "Yerel modelle bağlantı kurulamadı."

    def respond(self, text: str, emit: EventSink) -> str:
        if len(self.messages) > MAX_HISTORY_MESSAGES:
            self.reset()
        self.messages.append({"role": "user", "content": stamp(text)})
        guard = ToolLoopGuard()
        for _ in range(settings.max_tool_steps):
            try:
                message = self._call()
            except httpx.HTTPError as exc:
                self.reset()
                log.error("%s hatası: %s", self.label, exc)
                return self.error_message(exc)
            calls = message.get("tool_calls") or []
            self.messages.append({"role": "assistant", "content": message.get("content") or "",
                                  **({"tool_calls": calls} if calls else {})})
            if not calls:
                return (message.get("content") or "").strip() or "Tamam."
            had_block = False
            executed_any = False
            for call in calls:
                fn = call.get("function") or {}
                name = fn.get("name") or ""
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except (json.JSONDecodeError, TypeError):
                    args = None
                emit("tool", {"name": name, "args": args})
                if not isinstance(args, dict):
                    output = "HATA: argümanlar geçerli JSON değil."
                    guard.record(name, args, output)
                else:
                    blocked = guard.check(name, args)
                    if blocked is not None:
                        had_block = True
                        output = blocked
                        log.warning("Araç tekrar döngüsü engellendi: %s", name)
                    else:
                        executed_any = True
                        output = self.registry.execute(name, args, self.confirm)
                        guard.record(name, args, output)
                emit("tool_result", {"name": name, "result": output[:1200]})
                self.messages.append({"role": "tool", "tool_call_id": call.get("id", name), "content": output})
            if guard.end_step(had_block, executed_any):
                self.messages.append({"role": "assistant", "content": LOOP_ABORT_REPLY})
                return LOOP_ABORT_REPLY
        self.reset()
        return "Adım sınırına ulaştım; görev yarım kalmış olabilir."

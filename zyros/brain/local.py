"""Yerel beyin: llama.cpp llama-server (OpenAI uyumlu) üzerinde gemma-4 ile araç döngüsü.

Sunucu çalışmıyorsa Qaira'nın ayarlarıyla başlatılır (GPU, q8 KV, --jinja araç çağrıları).
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import subprocess
import threading
from pathlib import Path
import time
from typing import Any, Callable

import httpx

_ORIG_HTTPX_POST = httpx.post

from zyros import prefs
from zyros.brain.base import (
    LOOP_ABORT_REPLY,
    TASK_CANCELLED_REPLY,
    Brain,
    EventSink,
    FailedReply,
    TaskCancelled,
    ToolLoopGuard,
    build_seed_messages,
    compact_messages,
    image_media_type,
)
from zyros.brain.prompt import stamp
from zyros.config import settings
from zyros.voice.wake import normalize

log = logging.getLogger(__name__)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
START_TIMEOUT = 120
MAX_HISTORY_MESSAGES = 40
KEEP_RECENT_MESSAGES = 16
MIN_MODEL_BYTES = 100 * 1024 ** 2   # daha küçük .gguf dosyaları (ör. mmproj, test) model değildir
STOP_TIMEOUT = 15
TOOL_SCHEMA_BUDGET = 23900


def current_llama_server() -> Path:
    """Kullanılacak llama-server.exe yolunu döndürür (tercih, varsayılan veya taşınabilir klasör)."""
    chosen = prefs.load().get("llama_server")
    if chosen and Path(chosen).is_file():
        return Path(chosen)
    if settings.llama_server.is_file():
        return settings.llama_server
    portable = None
    data_dir = getattr(settings, "data_dir", None)
    if data_dir is not None:
        portable = data_dir / "bin" / "llama.cpp" / "llama-server.exe"
    if portable is not None and portable.is_file():
        return portable
    return settings.llama_server


def current_model() -> Path:
    """HUD'da seçilen yerel model; seçim yoksa veya dosya kaybolduysa ilk bulunan model."""
    chosen = prefs.load().get("local_model")
    if chosen and Path(chosen).is_file():
        return Path(chosen)
    if settings.llama_model.is_file():
        return settings.llama_model
    found = find_models()
    if found:
        return Path(found[0]["path"])
    return settings.llama_model


_SKIP_MODEL_DIRS = frozenset({"blobs", ".git", ".venv", "__pycache__", "node_modules"})


def _iter_gguf(folder: Path, max_depth: int = 3) -> tuple[list[tuple[Path, int]], list[Path]]:
    models: list[tuple[Path, int]] = []
    mmprojs: list[Path] = []
    base = str(folder)
    base_sep = base.rstrip("\\/").count(os.sep)
    for root, dirnames, filenames in os.walk(base):
        depth = root.rstrip("\\/").count(os.sep) - base_sep
        if depth >= max_depth:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_MODEL_DIRS]
        for fname in filenames:
            low = fname.lower()
            if not low.endswith(".gguf"):
                continue
            p = Path(root) / fname
            if low.startswith("mmproj"):
                mmprojs.append(p)
                continue
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if size >= MIN_MODEL_BYTES:
                models.append((p, size))
    return models, mmprojs


def _match_mmproj(model: Path, mmprojs: list[Path]) -> Path | None:
    key = re.sub(r"[-._](q\d.*|iq\d.*|f16|bf16|f32)$", "", model.stem.lower())
    base_key = re.sub(r"[-._](it|instruct|chat)$", "", key)
    same_dir = [p for p in mmprojs if p.parent == model.parent]
    for candidate in same_dir:
        low = candidate.stem.lower()
        if key and (key in low or (base_key and base_key in low)):
            return candidate
    if len(same_dir) == 1:
        parent_low = model.parent.name.lower()
        if key and (key in parent_low or (base_key and base_key in parent_low)):
            return same_dir[0]
    for candidate in mmprojs:
        low = candidate.stem.lower()
        if key and (key in low or (base_key and base_key in low)):
            return candidate
    return None


def find_models() -> list[dict[str, Any]]:
    """Model klasörlerindeki sohbet modellerini (.gguf) listeler."""
    seen: dict[str, dict[str, Any]] = {}
    vram_gb = _gpu_vram_gb()
    folders = list(settings.model_dirs)
    data_dir = getattr(settings, "data_dir", None)
    if data_dir is not None:
        folders.append(data_dir / "models" / "llm")
    found_models: list[tuple[Path, int]] = []
    found_mmprojs: list[Path] = []
    for folder in folders:
        if not folder.is_dir():
            continue
        m_list, mm_list = _iter_gguf(folder)
        found_models.extend(m_list)
        found_mmprojs.extend(mm_list)
    found_mmprojs.sort()
    for path, size in found_models:
        size_gb = round(size / 1024 ** 3, 1)
        seen[str(path).lower()] = {
            "path": str(path),
            "name": path.stem,
            "size_gb": size_gb,
            "vision": _match_mmproj(path, found_mmprojs) is not None,
            "vram_warning": bool(vram_gb and (size / 1024 ** 3) >= vram_gb * 0.85),
        }
    return sorted(seen.values(), key=lambda m: m["name"].lower())


def find_mmproj(model: Path) -> Path | None:
    """Modelin yanındaki görüntü projektörü (mmproj-*.gguf); adı modelin adını içermeli."""
    key = re.sub(r"[-._](q\d.*|iq\d.*|f16|bf16|f32)$", "", model.stem.lower())
    base_key = re.sub(r"[-._](it|instruct|chat)$", "", key)
    for candidate in sorted(model.parent.glob("mmproj*.gguf")):
        low = candidate.stem.lower()
        if key and (key in low or (base_key and base_key in low)):
            return candidate
    same_dir = sorted(model.parent.glob("mmproj*.gguf"))
    if len(same_dir) == 1:
        parent_low = model.parent.name.lower()
        if key and (key in parent_low or (base_key and base_key in parent_low)):
            return same_dir[0]
    search_dirs: list[Path] = []
    if model.parent.parent != model.parent and model.parent.parent.is_dir():
        search_dirs.append(model.parent.parent)
    for folder in settings.model_dirs:
        if folder.is_dir() and folder not in search_dirs:
            search_dirs.append(folder)
    for folder in search_dirs:
        _, mm_list = _iter_gguf(folder)
        for candidate in sorted(mm_list):
            low = candidate.stem.lower()
            if key and (key in low or (base_key and base_key in low)):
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
        return httpx.get(f"{settings.llama_url}/health", timeout=0.5).status_code == 200
    except httpx.HTTPError:
        return False


def _stop_zyros_server(port: str) -> bool:
    """Aynı portta kalmış eski Zyros llama-server sürecini sonlandırır."""
    import psutil
    key = _existing_api_key()
    if not key:
        return False
    stopped = False
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if (proc.info.get("name") or "").lower() not in {"llama-server.exe", "llama-server"}:
                continue
            args = proc.cmdline()
            pairs = set(zip(args, args[1:]))
            if {("--alias", "zyros-local"), ("--port", str(port)), ("--api-key", key)} <= pairs:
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


def _physical_threads() -> int:
    if settings.llama_threads > 0:
        return settings.llama_threads
    try:
        import psutil
        physical = psutil.cpu_count(logical=False)
        if physical:
            return max(2, int(physical))
    except Exception:
        pass
    return max(2, (os.cpu_count() or 4) // 2)


def _gpu_vram_gb() -> float | None:
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2, creationflags=NO_WINDOW,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        mib = float(proc.stdout.strip().splitlines()[0].strip())
        return mib / 1024.0
    except Exception:
        return None


def choose_kv_and_ctx(model: Path, vram_gb: float | None, mmproj: Path | None = None) -> tuple[str, int]:
    """Model (+ varsa mmproj) boyutu VRAM sınırına yakınsa KV önbelleğini q4_0'a sıkıştırıp bellek açar."""
    kv = (settings.llama_kv_type or "auto").strip().lower()
    if kv != "auto":
        return kv, settings.llama_ctx
    try:
        size_gb = model.stat().st_size / (1024 ** 3)
    except OSError:
        size_gb = 0.0
    if mmproj is not None:
        try:
            size_gb += (mmproj.stat().st_size / (1024 ** 3)) + 0.4
        except OSError:
            pass
    if vram_gb and size_gb >= vram_gb * 0.65:
        return "q4_0", min(settings.llama_ctx, 12288)
    return "q8_0", settings.llama_ctx


def start_server(model: Path, mmproj: Path | None = None, api_key: str = "",
                 *, replace_server: bool = True) -> subprocess.Popen | None:
    port = settings.llama_url.rsplit(":", 1)[-1].strip("/")
    if server_alive():
        running = served_model()
        if running and Path(running).resolve() == model.resolve():
            return None
        if replace_server and running:
            _stop_zyros_server(port)
        if server_alive():
            if running:
                raise RuntimeError(f"{port} portunda başka bir model çalışıyor ({Path(running).stem}); önce onu kapat.")
            raise RuntimeError(f"{port} portunda başka bir sunucu çalışıyor (erişim reddedildi); önce onu kapat.")
    exe = current_llama_server()
    if not exe.exists() or not model.is_file():
        raise RuntimeError(f"Yerel model bulunamadı: {exe} / {model}")
    kv_type, ctx = choose_kv_and_ctx(model, _gpu_vram_gb(), mmproj=mmproj)
    threads = _physical_threads()
    batch, ubatch = settings.llama_batch, settings.llama_ubatch
    from zyros.routing import launch_limits
    limits = launch_limits(settings.data_dir)
    if limits:
        ctx = min(ctx, limits["context"])
        if settings.llama_threads <= 0:
            threads = min(threads, limits["threads"])
        batch = min(batch, limits["batch"])
        ubatch = min(batch, ubatch, limits["ubatch"])
    # -ngl verilmez: --fit katmanları GPU belleğine sığacak kadar yerleştirir (büyük modeller de açılır).
    cmd = [str(exe), "-m", str(model), "--host", "127.0.0.1", "--port", port,
           "-c", str(ctx), "-t", str(threads), "--fit", "on", "-np", "1", "-fa", "on",
           "-ctk", kv_type, "-ctv", kv_type,
           "-b", str(batch), "-ub", str(ubatch),
           "--jinja", "--reasoning-format", "deepseek", "--alias", "zyros-local"]
    if settings.llama_cpu_moe > 0:
        cmd += ["--n-cpu-moe", str(settings.llama_cpu_moe)]
    cmd += ["--mmproj", str(mmproj)] if mmproj else ["--no-mmproj"]
    if api_key:
        cmd += ["--api-key", api_key]
    log.info("llama-server: %s (ctx=%d, kv=%s, b=%d/%d, t=%d)",
             model.name, ctx, kv_type, batch, ubatch, threads)
    if os.getenv("ZYROS_LLAMA_CPU_ONLY") != "1":
        try:
            return _launch_server(cmd, exe)
        except TimeoutError:
            log.warning("Yerel model zaman aşımına uğradı. CPU ile yeniden deneniyor.")
    cpu_cmd = cmd.copy()
    cpu_cmd[cpu_cmd.index("--fit") + 1] = "off"
    cpu_cmd.extend(["--device", "none", "-ngl", "0", "--no-mmproj-offload"])
    try:
        return _launch_server(cpu_cmd, exe, cpu=True)
    except TimeoutError as exc:
        raise RuntimeError("llama-server CPU ile zamanında hazır olmadı.") from exc


def _launch_server(cmd: list[str], exe: Path, *, cpu: bool = False) -> subprocess.Popen:
    with (settings.data_dir / "llama-server.log").open("a" if cpu else "w", encoding="utf-8") as log_file:
        if cpu:
            log_file.write("\n--- CPU ---\n")
            log_file.flush()
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT, creationflags=NO_WINDOW,
                                cwd=str(exe.parent))
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"llama-server kapandı; ayrıntı: {settings.data_dir / 'llama-server.log'}")
        if server_alive():
            return proc
        time.sleep(0.25)
    proc.terminate()
    try:
        proc.wait(timeout=STOP_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("llama-server durdurulamadı. Yeniden başlatılmadı.") from exc
    raise TimeoutError("llama-server zamanında hazır olmadı.")


def _short_desc(text: str, limit: int) -> str:
    """Araç veya parametre açıklamasını bilgi kaybı olmadan kısaltır."""
    clean = " ".join(str(text or "").split())
    clean = re.sub(r"^\[Öğrenilmiş yetenek\]\s*", "", clean)
    clean = re.split(r"\s*\((?:ör\.?|örn\.?|varsayılan:?|örneğin)\b", clean, maxsplit=1, flags=re.I)[0].strip()
    dot = clean.find(". ")
    if 15 <= dot < limit:
        return clean[: dot + 1]
    if len(clean) <= limit:
        return clean
    cut = clean[:limit].rsplit(" ", 1)[0].rstrip(" ,;:")
    return (cut if len(cut) >= limit // 2 else clean[: limit - 1].rstrip()) + "…"


def _compact_parameters(params: dict[str, Any]) -> dict[str, Any]:
    """Yerel modelin bağlamını şişirmemek için parametre şemasını sadeleştirir."""
    props = params.get("properties")
    if not isinstance(props, dict):
        return params
    compact_props: dict[str, Any] = {}
    for key, spec in props.items():
        if not isinstance(spec, dict):
            compact_props[key] = spec
            continue
        item: dict[str, Any] = {}
        if key == "algo" and "description" in spec:
            item["description"] = spec["description"]
        for keep in ("type", "enum", "items", "default"):
            if keep in spec:
                item[keep] = spec[keep]
        compact_props[key] = item
    out = dict(params)
    out["properties"] = compact_props
    if out.get("required") == []:
        del out["required"]
    return out


def _tools_compact_entry(tool) -> dict[str, Any]:
    fn = {"name": tool.name, "description": _short_desc(tool.description, 56)}
    params = _compact_parameters(tool.parameters)
    # OpenAI biçiminde parametresiz işlevlerde parameters isteğe bağlıdır.
    if params != {"type": "object", "properties": {}}:
        fn["parameters"] = params
    return {"type": "function", "function": fn}


def _tool_terms(text: str) -> set[str]:
    return {s[:5] for s in normalize(text).split() if len(s) >= 3}


def _turn_catalog(tools, terms, requested, budget):
    """Bağlamı korurken diğer araçların şemalarını da seçilebilir tut."""
    common = {"search_knowledge", "get_datetime", "web_search", "open_app", "remember",
              "run_workflow", "manage_automations", "list_screen_elements", "read_screen_text",
              "click_element", "type_into", "list_dir", "read_file", "write_file"}

    def priority(entry):
        fn = entry["function"]
        name = fn["name"]
        score = 4 * len(terms & _tool_terms(name)) + len(terms & _tool_terms(fn["description"]))
        return (name == requested, score, name in common)

    # Şeması o turda sığmayan araçlar, adıyla bir sonraki çağrıya alınabilir.
    names = [t["function"]["name"] for t in tools]
    more = {"type": "function", "function": {
        "name": "load_tool", "description": "Listede olmayan aracı adıyla yükle, sonraki çağrıda kullan.",
        "parameters": {"type": "object", "properties": {"name": {"type": "string", "enum": names}},
                       "required": ["name"]}}}
    room = budget - len(json.dumps([more], ensure_ascii=False))
    selected = []
    for entry in sorted(tools, key=priority, reverse=True):
        cost = len(json.dumps(entry, ensure_ascii=False)) + 2
        if cost <= room or entry["function"]["name"] == requested:
            selected.append(entry)
            names.remove(entry["function"]["name"])
            room -= cost
    return selected + [more] if names else selected


class LocalBrain(Brain):
    """OpenAI uyumlu /chat/completions araç döngüsü; alt sınıflar uç noktayı değiştirir."""
    label = "Yerel (gemma-4)"
    model = "zyros-local"
    compact_catalog = True

    @property
    def endpoint(self) -> str:
        return f"{settings.llama_url}/v1/chat/completions"

    def headers(self) -> dict[str, str]:
        token = getattr(self, "_api_key", "")
        return {"Authorization": f"Bearer {token}"} if token else {}

    def _network_options(self) -> dict[str, bool]:
        # Özel isteklerin ortam değişkenleriyle yapılandırılmış bir vekil sunucuya gitmesini engelle.
        return {"trust_env": False} if getattr(self, "loopback_only", False) else {}

    def __init__(self, registry, facts, confirm, *, replace_server: bool = True) -> None:
        super().__init__(registry, facts, confirm)
        self.model_path = current_model()
        self.label = f"Yerel ({self.model_path.stem})"
        self.mmproj = find_mmproj(self.model_path)
        token = local_api_key()
        self._server_lock = threading.RLock()
        self._sleeping = False
        self.process = start_server(self.model_path, self.mmproj, api_key=token, replace_server=replace_server)
        self._api_key = token
        self.messages: list[dict[str, Any]] = []

    def reset(self) -> None:
        self.messages = []

    def seed_history(self, rows: list[tuple[str, str, str]]) -> None:
        self.messages = build_seed_messages(rows)

    def close(self) -> None:
        # Gemini ve mevcut bir sunucuya bağlanan istemciler sürecin sahibi değildir.
        if not hasattr(self, "_server_lock"):
            return
        with self._server_lock:
            self.unload()
            self._sleeping = False

    def unload(self) -> bool:
        """Yalnızca kendimizin başlattığı modeli durdur, konuşmayı koru."""
        if not hasattr(self, "_server_lock"):
            return False
        with self._server_lock:
            if not self.process or self.process.poll() is not None:
                return False
            self.process.terminate()
            try:
                self.process.wait(STOP_TIMEOUT)  # port boşalsın; yeni model hemen başlatılabilsin
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(STOP_TIMEOUT)
            self.process = None
            self._sleeping = True
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and server_alive():
                time.sleep(0.15)
            return True

    def ensure_ready(self) -> None:
        if not getattr(self, "_sleeping", False):
            return
        with self._server_lock:
            if self._sleeping:
                self.process = start_server(self.model_path, self.mmproj, api_key=self._api_key, replace_server=False)
                self._sleeping = False

    def _tools(self) -> list[dict[str, Any]]:
        tools = [_tools_compact_entry(t) for t in self.registry.all()]
        if not self.compact_catalog:
            return tools
        size = len(json.dumps(tools, ensure_ascii=False))
        if getattr(self, "model_path", None):
            limited = settings.llama_ctx <= 8192 or getattr(self, "token_limit", 4096) <= 2048
            budget = 11500 if limited else 19400
            if size > budget:
                return _turn_catalog(tools, getattr(self, "_terms", set()), getattr(self, "_requested", ""), budget)
        if size > TOOL_SCHEMA_BUDGET:
            # Önce adı ve eylemleri açıklayıcı olan yeteneklerin açıklamalarını
            # çıkar. Tipler, seçimler ve zorunlu parametreler daima korunur.
            functions = [t["function"] for t in tools]
            functions.sort(key=lambda f: (f["name"].startswith("skill_"), len(f["name"])), reverse=True)
            for fn in functions:
                desc = fn.pop("description")
                size -= len('"description": , ') + len(json.dumps(desc, ensure_ascii=False))
                if size <= TOOL_SCHEMA_BUDGET:
                    break
        return tools

    def _extra_body(self) -> dict[str, Any]:
        if settings.llama_thinking:
            return {}
        return {"chat_template_kwargs": {"enable_thinking": False}}

    def _call(self) -> dict[str, Any]:
        body = {"model": self.model, "messages": [{"role": "system", "content": self._system_prompt()}, *self.messages],
                "tools": self._tools(), "temperature": 0.4, "top_p": 0.95, "max_tokens": getattr(self, "token_limit", 4096),
                **self._extra_body()}
        resp = httpx.post(self.endpoint, json=body, headers=self.headers(), timeout=300, **self._network_options())
        resp.raise_for_status()
        payload = resp.json()
        message = payload["choices"][0]["message"]
        self._count_usage(payload.get("usage"), body, message)
        return message

    def _stream_call(
        self,
        on_delta: Callable[[str], None],
        on_thinking: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        body = {"model": self.model, "messages": [{"role": "system", "content": self._system_prompt()}, *self.messages],
                "tools": self._tools(), "temperature": 0.4, "top_p": 0.95, "max_tokens": getattr(self, "token_limit", 4096),
                "stream": True, "stream_options": {"include_usage": True},
                **self._extra_body()}
        usage = None
        content_parts: list[str] = []
        tool_calls_by_idx: dict[int, dict[str, Any]] = {}
        pending = ""
        in_think = False

        def emit_visible(chunk: str) -> None:
            if chunk:
                content_parts.append(chunk)
                on_delta(chunk)

        def emit_reason(chunk: str) -> None:
            if chunk and on_thinking:
                on_thinking(chunk)

        def route_content(chunk: str, flush: bool = False) -> None:
            nonlocal pending, in_think
            pending += chunk
            while pending:
                low = pending.lower()
                if in_think:
                    end = low.find("</think>")
                    if end != -1:
                        emit_reason(pending[:end])
                        in_think = False
                        pending = pending[end + 8:]
                        continue
                    if not flush:
                        lt = pending.rfind("<")
                        if lt != -1 and len(pending) - lt < 8:
                            emit_reason(pending[:lt])
                            pending = pending[lt:]
                            return
                    emit_reason(pending)
                    pending = ""
                else:
                    start = low.find("<think>")
                    if start != -1:
                        emit_visible(pending[:start])
                        in_think = True
                        pending = pending[start + 7:]
                        continue
                    if not flush:
                        lt = pending.rfind("<")
                        if lt != -1 and len(pending) - lt < 7:
                            emit_visible(pending[:lt])
                            pending = pending[lt:]
                            return
                    emit_visible(pending)
                    pending = ""

        try:
            with httpx.stream("POST", self.endpoint, json=body, headers=self.headers(), timeout=300,
                              **self._network_options()) as resp:
                self._active_stream = resp
                resp.raise_for_status()
                for raw_line in resp.iter_lines():
                    if self.is_cancelled():
                        raise TaskCancelled()
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    usage = chunk.get("usage") or usage
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    reason = delta.get("reasoning_content")
                    if reason:
                        emit_reason(reason)
                    piece = delta.get("content")
                    if piece:
                        route_content(piece)
                    for tc in delta.get("tool_calls") or []:
                        idx = int(tc.get("index", 0))
                        entry = tool_calls_by_idx.setdefault(
                            idx, {"id": tc.get("id") or f"call_{idx}", "type": tc.get("type") or "function",
                                  "function": {"name": "", "arguments": ""}},
                        )
                        if tc.get("id"):
                            entry["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            entry["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            entry["function"]["arguments"] += fn["arguments"]
        except (httpx.HTTPError, RuntimeError):
            if self.is_cancelled():
                raise TaskCancelled()
            raise
        finally:
            self._active_stream = None
        if self.is_cancelled():
            raise TaskCancelled()
        route_content("", flush=True)
        calls = [tool_calls_by_idx[i] for i in sorted(tool_calls_by_idx)]
        message = {"content": "".join(content_parts), **({"tool_calls": calls} if calls else {})}
        self._count_usage(usage, body, message)
        return message

    def vision_error_message(self) -> str:
        return (f"{self.label} görüntüyü işleyemedi; bu model ekranı göremiyor olabilir "
                "(yerelde görüntü destekli model: gemma-4-E4B). "
                "look_at_screen aracını tekrar çağırma; ekranı okumak için read_screen_text veya list_screen_elements kullan.")

    def see(self, prompt: str, image_b64: str) -> str:
        self.ensure_ready()
        body = {"model": self.model, "max_tokens": 800, "temperature": 0.2,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{image_media_type(image_b64)};base64,{image_b64}"}}]}]}
        try:
            resp = httpx.post(self.endpoint, json=body, headers=self.headers(), timeout=180, **self._network_options())
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            log.error("Görüntü isteği reddedildi: %s %s", exc.response.status_code, exc.response.text[:300])
            if exc.response.status_code in (401, 403, 429):
                raise RuntimeError(self.error_message(exc)) from exc
            raise RuntimeError(self.vision_error_message()) from exc
        except httpx.HTTPError as exc:
            log.error("Görüntü isteği başarısız: %s", exc)
            raise RuntimeError(self.error_message(exc)) from exc
        payload = resp.json()
        choices = payload.get("choices") or []
        if not choices:
            raise RuntimeError(f"{self.label} görüntü için boş yanıt döndürdü.")
        self._count_usage(payload.get("usage"), body, choices[0]["message"])
        return (choices[0]["message"].get("content") or "").strip()

    def error_message(self, exc: httpx.HTTPError) -> str:
        if isinstance(exc, httpx.HTTPStatusError):
            if exc.response.status_code == 401:
                return "Yerel model sunucusu yetki hatası verdi (401). Ayarlar'dan modeli yeniden seç."
            return f"Yerel model sunucusu hata verdi (HTTP {exc.response.status_code})."
        return "Yerel modelle bağlantı kurulamadı."

    def respond(self, text: str, emit: EventSink, images: list[str] | None = None) -> str:
        self.clear_cancel()
        self.ensure_ready()
        self._terms = _tool_terms(text[:1200])
        self._requested = ""
        if len(self.messages) > MAX_HISTORY_MESSAGES:
            self.messages = compact_messages(self.messages, MAX_HISTORY_MESSAGES, KEEP_RECENT_MESSAGES)
        turn_start = len(self.messages)
        if images:
            content: Any = [
                {"type": "text", "text": stamp(text)},
                *[
                    {"type": "image_url", "image_url": {"url": f"data:{image_media_type(b64)};base64,{b64}"}}
                    for b64 in images
                ],
            ]
            self.messages.append({"role": "user", "content": content})
        else:
            self.messages.append({"role": "user", "content": stamp(text)})
        guard = ToolLoopGuard()
        retried_call = False
        can_stream = (
            httpx.post is _ORIG_HTTPX_POST
            and "_call" not in self.__dict__
            and type(self)._call is LocalBrain._call
        )
        try:
            for _ in range(settings.max_tool_steps):
                if self.is_cancelled():
                    raise TaskCancelled()
                try:
                    check = getattr(self, "limit_check", None)
                    if check and (reason := check()):
                        return "HATA: " + reason
                    message = (self._stream_call(
                        lambda chunk: emit("reply_delta", {"text": chunk}),
                        on_thinking=lambda chunk: emit("thinking_delta", {"text": chunk}),
                    ) if can_stream else self._call())
                except TaskCancelled:
                    raise
                except httpx.HTTPError as exc:
                    if self.is_cancelled():
                        raise TaskCancelled() from exc
                    self.reset()
                    log.error("%s hatası: %s", self.label, exc)
                    return FailedReply(self.error_message(exc))
                if self.is_cancelled():
                    raise TaskCancelled()
                if retried_call and len(self.messages) == turn_start + 1:
                    self.messages[-1]["content"] = original
                calls = message.get("tool_calls") or []
                # Never execute calls parsed from prose. Request a structured call
                # once, before any tool has run, through the normal permission path.
                reply = (message.get("content") or "").strip()
                if (not calls and not images and type(self) is LocalBrain
                        and len(self.messages) == turn_start + 1
                        and re.search(r"(?:\bskill_\w+\s*\(.*\)|(?:aracını|aracı|aracıyla) "
                                      r"(?:kullanıyorum|çağırıyorum|çalıştırıyorum))[.!…]*$", reply, re.I)):
                    if retried_call:
                        failure = "Araç çağrısı gerçekleşmedi. İşlem yapılmadı."
                        self.messages.append({"role": "assistant", "content": failure})
                        return FailedReply(failure)
                    retried_call = True
                    original = self.messages[-1]["content"]
                    self.messages[-1]["content"] = original + "\nAraç gerekiyorsa metin yazmak yerine tool_calls kullan."
                    continue
                self.messages.append({"role": "assistant", "content": message.get("content") or "",
                                      **({"tool_calls": calls} if calls else {})})
                if not calls:
                    return (message.get("content") or "").strip() or "Tamam."
                had_block = False
                executed_any = False
                for call in calls:
                    if self.is_cancelled():
                        raise TaskCancelled()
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
                            if name == "load_tool" and getattr(self, "model_path", None):
                                wanted = str(args.get("name", ""))
                                if self.registry.get(wanted):
                                    self._requested = wanted
                                    output = f"{wanted} hazır. Şimdi parametreleriyle çağır."
                                else:
                                    output = "HATA: Araç bulunamadı."
                            else:
                                output = self.registry.execute(name, args, self.confirm)
                            guard.record(name, args, output)
                    emit("tool_result", {"name": name, "result": output[:1200]})
                    self.messages.append({"role": "tool", "tool_call_id": call.get("id", name), "content": output})
                    if self.is_cancelled():
                        raise TaskCancelled()
                if guard.end_step(had_block, executed_any):
                    self.messages.append({"role": "assistant", "content": LOOP_ABORT_REPLY})
                    return FailedReply(LOOP_ABORT_REPLY)
            self.reset()
            return FailedReply("Adım sınırına ulaştım, görev yarım kalmış olabilir.")
        except TaskCancelled:
            del self.messages[turn_start:]
            return TASK_CANCELLED_REPLY

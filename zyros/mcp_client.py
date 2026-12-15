"""MCP (Model Context Protocol) JSON-RPC 2.0 istemcisi (stdio ve HTTP/SSE)."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import re
import subprocess
import threading
from pathlib import Path
from typing import Any

import httpx

from zyros.tools.registry import Registry, Tool, schema

log = logging.getLogger(__name__)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PROTOCOL_VERSION = "2024-11-05"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_") or "srv"


def _extract_mcp_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if not isinstance(result, dict):
        return json.dumps(result, ensure_ascii=False, default=str)
    content = result.get("content")
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text" and item.get("text") is not None:
                    parts.append(str(item["text"]))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False, default=str))
            else:
                parts.append(str(item))
        text = "\n".join(parts).strip()
        if result.get("isError"):
            return f"HATA: {text}"
        return text or "Tamam."
    return json.dumps(result, ensure_ascii=False, default=str)


class StdioMcpClient:
    """Alt süreç stdin/stdout üzerinde satır tabanlı JSON-RPC 2.0 MCP istemcisi."""

    def __init__(self, command: str, args: list[str] | None = None, env: dict[str, str] | None = None) -> None:
        self.command = command
        self.args = list(args or [])
        self.env = dict(env or {})
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._reader: threading.Thread | None = None
        self._closed = False

    def connect(self) -> None:
        merged_env = os.environ.copy()
        merged_env.update(self.env)
        self._proc = subprocess.Popen(
            [self.command, *self.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=merged_env,
            creationflags=NO_WINDOW,
        )
        self._reader = threading.Thread(target=self._read_loop, name="mcp-stdio", daemon=True)
        self._reader.start()
        self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "Zyros", "version": "1.2.0"},
        })
        self.notify("notifications/initialized", {})

    def _read_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                rid = msg.get("id")
                if rid is not None:
                    with self._lock:
                        q = self._pending.get(int(rid))
                    if q is not None:
                        q.put(msg)
        except Exception:
            pass

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            return
        payload = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        with self._lock:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 15.0) -> Any:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise RuntimeError("MCP stdio bağlantısı kapalı.")
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        with self._lock:
            rid = self._next_id
            self._next_id += 1
            self._pending[rid] = q
            payload: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
            if params is not None:
                payload["params"] = params
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        try:
            resp = q.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError(f"MCP isteği zaman aşımına uğradı: {method}") from exc
        finally:
            with self._lock:
                self._pending.pop(rid, None)
        if "error" in resp and resp["error"] is not None:
            err = resp["error"]
            raise RuntimeError(str(err.get("message") if isinstance(err, dict) else err))
        return resp.get("result")

    def list_tools(self) -> list[dict[str, Any]]:
        res = self.request("tools/list", {})
        tools = res.get("tools") if isinstance(res, dict) else []
        return tools if isinstance(tools, list) else []

    def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        res = self.request("tools/call", {"name": name, "arguments": arguments}, timeout=30.0)
        return _extract_mcp_text(res)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


class HttpMcpClient:
    """Streamable HTTP / SSE JSON-RPC 2.0 MCP istemcisi."""

    def __init__(self, url: str, headers: dict[str, str] | None = None) -> None:
        self.url = url.strip()
        self.headers = dict(headers or {})
        self._session_id = ""
        self._next_id = 1
        self._lock = threading.Lock()

    def connect(self) -> None:
        self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "Zyros", "version": "1.2.0"},
        })
        self._post_json({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, expect_response=False)

    def _post_json(self, payload: dict[str, Any], expect_response: bool = True, timeout: float = 20.0) -> dict[str, Any]:
        hdrs = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **self.headers,
        }
        if self._session_id:
            hdrs["Mcp-Session-Id"] = self._session_id
        resp = httpx.post(self.url, json=payload, headers=hdrs, timeout=timeout)
        resp.raise_for_status()
        sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid
        if not expect_response or not resp.text.strip():
            return {}
        ctype = (resp.headers.get("content-type") or "").lower()
        if "text/event-stream" in ctype or resp.text.lstrip().startswith("data:"):
            last_obj: dict[str, Any] = {}
            for ln in resp.text.splitlines():
                if ln.startswith("data:"):
                    raw = ln[5:].strip()
                    if raw and raw != "[DONE]":
                        try:
                            last_obj = json.loads(raw)
                        except ValueError:
                            continue
            return last_obj
        return resp.json()

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> Any:
        with self._lock:
            rid = self._next_id
            self._next_id += 1
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            payload["params"] = params
        resp = self._post_json(payload, expect_response=True, timeout=timeout)
        if "error" in resp and resp["error"] is not None:
            err = resp["error"]
            raise RuntimeError(str(err.get("message") if isinstance(err, dict) else err))
        return resp.get("result")

    def list_tools(self) -> list[dict[str, Any]]:
        res = self.request("tools/list", {})
        tools = res.get("tools") if isinstance(res, dict) else []
        return tools if isinstance(tools, list) else []

    def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        res = self.request("tools/call", {"name": name, "arguments": arguments}, timeout=30.0)
        return _extract_mcp_text(res)

    def close(self) -> None:
        return None


def _bind_tool(client, name):
    def invoke(**arguments):
        return client.call_tool(name, arguments)
    return invoke


class McpManager:
    """Yapılandırılmış MCP sunucularını yönetir ve araçlarını Zyros Registry'sine kaydeder."""

    def __init__(self, data_dir: Path, registry: Registry) -> None:
        self.data_dir = Path(data_dir)
        self.config_path = self.data_dir / "mcp_servers.json"
        self.registry = registry
        self._lock = threading.Lock()
        self._clients: dict[str, StdioMcpClient | HttpMcpClient] = {}
        self._tool_names: dict[str, list[str]] = {}
        self._status: dict[str, dict[str, Any]] = {}

    def _read_config(self) -> dict[str, dict[str, Any]]:
        if not self.config_path.is_file():
            return {}
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        servers = raw.get("servers") if isinstance(raw, dict) else {}
        return servers if isinstance(servers, dict) else {}

    def _write_config(self, servers: dict[str, dict[str, Any]]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"servers": servers}, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.config_path)

    def list_servers(self) -> list[dict[str, Any]]:
        servers = self._read_config()
        out: list[dict[str, Any]] = []
        for name, cfg in servers.items():
            st = self._status.get(name, {})
            out.append({
                "name": name,
                "transport": cfg.get("transport", "stdio"),
                "target": cfg.get("url") if cfg.get("transport") == "http" else " ".join(
                    [str(cfg.get("command") or ""), *[str(a) for a in (cfg.get("args") or [])]]
                ).strip(),
                "enabled": bool(cfg.get("enabled", True)),
                "connected": bool(st.get("connected", False)),
                "tools": int(st.get("tools", 0)),
                "error": str(st.get("error") or ""),
            })
        return out

    def add_server(
        self,
        name: str,
        transport: str = "stdio",
        command: str = "",
        args: list[str] | None = None,
        url: str = "",
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        clean = str(name or "").strip()
        if not clean:
            raise ValueError("MCP sunucu adı gerekli.")
        tr = transport.strip().lower()
        if tr not in ("stdio", "http"):
            raise ValueError("transport 'stdio' veya 'http' olmalı.")
        cfg: dict[str, Any] = {"transport": tr, "enabled": True}
        if tr == "stdio":
            if not command.strip():
                raise ValueError("stdio MCP sunucusu için command gerekli.")
            cfg["command"] = command.strip()
            cfg["args"] = list(args or [])
            if env:
                cfg["env"] = dict(env)
        else:
            if not url.strip():
                raise ValueError("http MCP sunucusu için url gerekli.")
            cfg["url"] = url.strip()
        servers = self._read_config()
        servers[clean] = cfg
        self._write_config(servers)
        return self.reload_server(clean)

    def remove_server(self, name: str) -> bool:
        clean = str(name or "").strip()
        servers = self._read_config()
        if clean not in servers:
            return False
        servers.pop(clean)
        self._write_config(servers)
        self._disconnect_one(clean)
        return True

    def toggle_server(self, name: str, enabled: bool | None = None) -> dict[str, Any]:
        clean = str(name or "").strip()
        servers = self._read_config()
        if clean not in servers:
            raise ValueError(f"Sunucu bulunamadı: {clean}")
        cur = bool(servers[clean].get("enabled", True))
        servers[clean]["enabled"] = (not cur) if enabled is None else bool(enabled)
        self._write_config(servers)
        return self.reload_server(clean)

    def _disconnect_one(self, name: str) -> None:
        with self._lock:
            for key in self._tool_names.pop(name, []):
                self.registry.remove(key)
            client = self._clients.pop(name, None)
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        self._status[name] = {"connected": False, "tools": 0, "error": ""}

    def reload_server(self, name: str) -> dict[str, Any]:
        servers = self._read_config()
        self._disconnect_one(name)
        cfg = servers.get(name)
        if not cfg or not cfg.get("enabled", True):
            return {"name": name, "connected": False, "tools": 0, "error": ""}
        try:
            tr = str(cfg.get("transport") or "stdio").lower()
            client: StdioMcpClient | HttpMcpClient
            if tr == "http":
                client = HttpMcpClient(str(cfg.get("url") or ""), headers=cfg.get("headers"))
            else:
                client = StdioMcpClient(
                    str(cfg.get("command") or ""),
                    args=[str(a) for a in (cfg.get("args") or [])],
                    env=cfg.get("env"),
                )
            client.connect()
            tools = client.list_tools()
            s_slug = _slug(name)
            identity = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()
            registered = []
            for spec in tools:
                if not isinstance(spec, dict):
                    continue
                tname = str(spec.get("name") or "").strip()
                if not tname:
                    continue
                reg_name = f"mcp_{s_slug}_{_slug(tname)}"
                desc = str(spec.get("description") or f"MCP aracı ({name}/{tname})").strip()
                params = spec.get("inputSchema") or {"type": "object", "properties": {}, "required": []}
                if not isinstance(params, dict):
                    params = {"type": "object", "properties": {}, "required": []}
                if self.registry.get(reg_name):
                    log.warning("Çakışan MCP aracı atlandı: %s", reg_name)
                    continue
                self.registry.add(Tool(
                    reg_name,
                    desc,
                    params,
                    _bind_tool(client, tname),
                    mutating=True,
                    scan_args=True,
                    permission_key=f"{reg_name}:{identity}:{tname}",
                ))
                registered.append(reg_name)
            with self._lock:
                self._clients[name] = client
                self._tool_names[name] = registered
            st = {"name": name, "connected": True, "tools": len(registered), "error": ""}
            self._status[name] = st
            return st
        except Exception as exc:
            st = {"name": name, "connected": False, "tools": 0, "error": str(exc)}
            self._status[name] = st
            return st

    def reload_all(self) -> list[dict[str, Any]]:
        servers = self._read_config()
        results: list[dict[str, Any]] = []
        for name in list(servers):
            results.append(self.reload_server(name))
        return results

    def close_all(self) -> None:
        with self._lock:
            names = list(self._clients)
        for name in names:
            self._disconnect_one(name)

    def register(self, reg: Registry) -> None:
        str_ = {"type": "string"}

        def _manage(
            action: str = "list",
            name: str = "",
            transport: str = "stdio",
            command: str = "",
            args: list[str] | None = None,
            url: str = "",
        ) -> Any:
            act = (action or "list").strip().lower()
            if act == "list":
                return self.list_servers() or "Kayıtlı MCP sunucusu yok."
            if act == "add":
                st = self.add_server(name, transport=transport, command=command, args=args, url=url)
                if st.get("connected"):
                    return f"MCP sunucusu bağlandı ({name}): {st['tools']} araç eklendi."
                return f"MCP sunucusu eklendi ama bağlanamadı: {st.get('error')}"
            if act == "remove":
                return f"MCP sunucusu silindi: {name}" if self.remove_server(name) else "Sunucu bulunamadı."
            if act == "toggle":
                st = self.toggle_server(name)
                return f"MCP sunucusu güncellendi ({name}): bağlı={st['connected']}, araç={st['tools']}."
            if act == "reload":
                return self.reload_all()
            return "HATA: geçersiz action (list|add|remove|toggle|reload)."

        reg.add(Tool(
            "manage_mcp",
            "Harici MCP (stdio/http) sunucularını ve araçlarını yönetir.",
            schema({
                "action": {"type": "string", "enum": ["list", "add", "remove", "toggle", "reload"]},
                "name": str_,
                "transport": {"type": "string", "enum": ["stdio", "http"]},
                "command": str_,
                "args": {"type": "array", "items": str_},
                "url": str_,
            }, ["action"]),
            _manage,
            mutating=True,
        ))

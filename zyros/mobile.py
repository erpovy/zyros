"""İsteğe bağlı, tek cihazlık yerel HTTPS bağlantısı ve onaylı not aktarımı."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import io
import ipaddress
import json
import re
import secrets
import socket
import ssl
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

PAIR_SECONDS = 120
SESSION_SECONDS = 30 * 60
MAX_ITEMS = 32
MAX_TEXT = 2000
_LAN = tuple(ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_SECRET = re.compile(
    r"api[_ -]?key|password|parola|şifre|secret|token|authorization|bearer\s|private key"
    r"|sk-[\w-]{16}|AIza[\w-]{20}|gh[pousr]_[\w-]{16}|github_pat_|AKIA[A-Z0-9]{16}",
    re.I,
)
_FILES = {
    "/": ("mobile-client.html", "text/html"),
    "/mobile-client.css": ("mobile-client.css", "text/css"),
    "/mobile-client.js": ("mobile-client.js", "text/javascript"),
}


def _addresses() -> list[str]:
    import psutil

    addresses = {
        entry.address
        for entries in psutil.net_if_addrs().values()
        for entry in entries
        if entry.family == socket.AF_INET
        and any(ipaddress.ip_address(entry.address) in net for net in _LAN)
    }
    return sorted(addresses) + ["127.0.0.1"]


def _tls(host: str) -> tuple[ssl.SSLContext, str]:
    """Her açılışa özel anahtar. Sertifika deposu ve güvenlik duvarı değişmez."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Zyros")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(host))]), False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
        .sign(key, hashes.SHA256())
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    password = secrets.token_bytes(32).hex().encode()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "session.pem"
        path.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(password),
        ) + cert.public_bytes(serialization.Encoding.PEM))
        context.load_cert_chain(path, password=password)
    return context, cert.fingerprint(hashes.SHA256()).hex(":").upper()


def _check_local_certificate(address: tuple[str, int], expected: str) -> str:
    """Read only the TLS certificate. Never send credentials to the probe."""
    try:
        pem = ssl.get_server_certificate(address, timeout=3)
        der = ssl.PEM_cert_to_DER_cert(pem)
    except (OSError, ValueError):
        return "Yerel HTTPS sertifikası doğrulanamadı."
    if secrets.compare_digest(hashlib.sha256(der).digest().hex(":").upper(), expected):
        return ""
    from cryptography import x509

    try:
        issuer = x509.load_der_x509_certificate(der).issuer.rfc4514_string()
    except ValueError:
        issuer = ""
    hint = " Avast Web/Mail Shield imzası görüldü." if "Avast Web/Mail Shield" in issuer else ""
    return "Bu bilgisayardaki HTTPS sertifikası Zyros ile eşleşmiyor." + hint


def _qr(url: str) -> str:
    import qrcode

    buf = io.BytesIO()
    qrcode.make(url, box_size=5).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _text(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= MAX_TEXT:
        raise ValueError(f"1–{MAX_TEXT} karakter girin.")
    if any(unicodedata.category(c).startswith("C") and c not in "\r\n\t" for c in value):
        raise ValueError("Gizli kontrol karakterleri kabul edilmiyor.")
    if _SECRET.search(value):
        raise ValueError("Hassas bilgi içerebilecek metin aktarılamaz.")
    return " ".join(value.split())


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False
    timeout = 0.25

    def __init__(self, host: str, bridge: MobileBridge):
        self.bridge = bridge
        self.slots = threading.BoundedSemaphore(12)
        self.context, self.fingerprint = _tls(host)
        super().__init__((host, 0), _Handler)
        self.authority = f"{host}:{self.server_port}"
        self.url = "https://" + self.authority

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        # TLS anlaşmasını dinleyici iş parçacığı dışında ve süre sınırıyla yap.
        try:
            request.settimeout(5)
            with self.context.wrap_socket(request, server_side=True) as conn:
                self.finish_request(conn, client_address)
        except OSError:
            pass
        finally:
            request.close()
            self.slots.release()


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    server_version = "Zyros"
    sys_version = ""

    def log_message(self, *args):
        pass

    def _send(self, code: int, body: bytes, content_type: str):
        self.send_response(code)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, **data):
        self._send(code, json.dumps(data).encode(), "application/json")

    def _reject_post(self, code: int):
        self._json(code)
        # Windows'ta okunmamış TLS kayıtlarıyla kapatmak, gönderilen yanıtı da
        # kaybettirebiliyor. Hatalı gövdeyi işlemeden sınırlı miktarda tüket.
        self.close_connection = True
        try:
            remaining = min(int(self.headers.get("Content-Length", "0")), 65536)
            deadline = time.monotonic() + 0.25
            while remaining > 0 and (timeout := deadline - time.monotonic()) > 0:
                self.connection.settimeout(timeout)
                block = self.rfile.read1(min(remaining, 8192))
                if not block:
                    break
                remaining -= len(block)
        except (OSError, ValueError):
            pass

    def do_GET(self):
        if self.path not in _FILES or self.headers.get("Host") != self.server.authority:
            return self._json(404)
        filename, mime = _FILES[self.path]
        self._send(200, (Path(__file__).parent / "hud" / filename).read_bytes(), mime)

    def do_POST(self):
        if (self.path != "/api" or self.headers.get("Host") != self.server.authority
                or self.headers.get("Origin") != self.server.url):
            return self._reject_post(403)
        if (self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers
                or len(self.headers.get_all("Content-Length", [])) != 1):
            return self._reject_post(400)
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 16384:
                return self._reject_post(413)
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                return self._json(400)
        except (ValueError, RecursionError):
            return self._json(400)
        try:
            result = self.server.bridge._phone(
                self.server, self.client_address[0], self.headers.get("Authorization", ""), payload,
            )
        except PermissionError:
            return self._json(401, error="Kod geçersiz veya bağlantı sona erdi.")
        except ValueError as exc:
            return self._json(400, error=str(exc))
        self._json(200, **result)


@dataclass
class _Item:
    kind: str
    text: str
    status: str = "pending"
    job: str = ""
    result: str = ""
    shared: bool = False


class MobileBridge:
    """Masaüstü API'si ile telefonun dar yetkili API'si birbirinden ayrıdır."""

    def __init__(self, data_dir: Path, submit: Callable[[str], str],
                 status: Callable[[str], dict | None] | None = None):
        self._notes = Path(data_dir).resolve() / "notes"
        self._submit = submit
        self._status = status
        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._server: _Server | None = None
        self._items: dict[str, _Item] = {}
        self._reset()

    def _reset(self):
        self._server = None
        self._items.clear()
        self._token = self._code = self._peer = self._qr = self._session = ""
        self._deadline = 0.0
        self._attempts = 0
        self._tls_warning = ""
        self._checking = False
        self._browser_verified = False

    def _active(self) -> bool:
        if self._server and time.monotonic() >= self._deadline:
            self._reset()
        return self._server is not None

    def _serve(self, server: _Server):
        with server:
            while True:
                with self._lock:
                    if server is not self._server or not self._active():
                        return
                server.handle_request()

    def _start(self, host: str):
        if self._active() or host not in _addresses():
            raise ValueError("Bağlantıyı kapatıp bilgisayarın yerel ağ adresini seçin.")
        server = _Server(host, self)
        try:
            self._qr = _qr(server.url)
            self._server = server
            self._session = secrets.token_hex(16)
            self._code = f"{secrets.randbelow(10**10):010d}"
            self._deadline = time.monotonic() + PAIR_SECONDS
            self._worker = threading.Thread(target=self._serve, args=(server,), name="zyros-mobile", daemon=True)
            self._worker.start()
        except Exception:
            server.server_close()
            self._reset()
            raise

    def start_checked(self, host: str, browser_certificate: Callable[[str], str] | None = None) -> dict:
        """Probe the desktop path without blocking the listener on the bridge lock."""
        with self._lock:
            state = self.action("start", {"host": host})
            if not state.get("active"):
                return state
            server = self._server
            self._checking = True
            self._tls_warning = "Yerel HTTPS sertifikası denetleniyor…"
        warning = _check_local_certificate(server.server_address, server.fingerprint)
        # A desktop TLS inspector may replace the leaf only for non-browser clients.
        # A second path is valid solely with the exact certificate generated here.
        verified = False
        if warning and browser_certificate:
            try:
                pem = browser_certificate(server.url + "/")
                der = ssl.PEM_cert_to_DER_cert(pem)
                if secrets.compare_digest(hashlib.sha256(der).digest().hex(":").upper(), server.fingerprint):
                    verified = True
                    warning = ""
            except (OSError, ValueError, RuntimeError, TypeError):
                pass
        with self._lock:
            if not self._active() or self._server is not server:
                return {"ok": False, "error": "Eşleştirme oturumu değişti."}
            if warning and host == "127.0.0.1":
                self._reset()
                return {"ok": False, "error": warning + " Oturum kapatıldı. Telefon için yerel ağ adresini seçin."}
            self._checking = False
            self._browser_verified = verified
            self._tls_warning = warning
            return {"ok": True, **self._snapshot(desktop=True)}

    def stop(self):
        with self._lock:
            self._reset()
            worker, self._worker = self._worker, None
        if worker and worker is not threading.current_thread():
            worker.join(timeout=1)

    def _add(self, item: _Item):
        if len(self._items) >= MAX_ITEMS:
            raise ValueError("Oturum doldu. Yeni bir bağlantı açın.")
        self._items[secrets.token_hex(12)] = item

    def _refresh(self, item: _Item):
        if self._status is None or item.status not in ("queued", "running", "paused"):
            return
        try:
            data = self._status(item.job) or {}
        except Exception:
            return
        if data.get("status") in ("queued", "running", "paused", "done", "failed", "cancelled"):
            item.status = data["status"]
            if item.status == "done":
                result = str(data.get("result") or "")
                item.result = result[:8000] + ("…" if len(result) > 8000 else "")

    def _snapshot(self, desktop: bool) -> dict:
        if not self._active():
            return {"active": False, "hosts": _addresses()} if desktop else {"active": False}
        rows = []
        for nonce, item in reversed(self._items.items()):
            self._refresh(item)
            row = {"kind": item.kind, "text": item.text, "status": item.status, "shared": item.shared}
            if desktop:
                row.update(id=nonce, blocked=bool(_SECRET.search(item.result)))
            if desktop or item.shared:
                row["result"] = item.result
            rows.append(row)
        data = {"active": True, "seconds": max(0, int(self._deadline - time.monotonic())), "items": rows}
        if desktop:
            data.update(url=self._server.url, peer=self._peer, session=self._session,
                        code="" if self._tls_warning else self._code, needs_verification=bool(self._tls_warning),
                        fingerprint=self._server.fingerprint, qr=self._qr, tls_warning=self._tls_warning,
                        browser_verified=self._browser_verified)
        return data

    def _phone(self, server: _Server, peer: str, auth: str, payload: dict) -> dict:
        with self._lock:
            if server is not self._server or not self._active():
                raise PermissionError
            action = payload.get("action")
            if action == "pair" and self._tls_warning:
                raise PermissionError
            if action == "pair" and self._code:
                code = str(payload.get("code", ""))
                if not code.isascii() or not secrets.compare_digest(code, self._code):
                    self._attempts += 1
                    if self._attempts >= 5:
                        self._reset()
                    raise PermissionError
                self._code = self._qr = ""
                self._peer = peer
                self._token = secrets.token_urlsafe(32)
                self._deadline = time.monotonic() + SESSION_SECONDS
                return {"token": self._token}
            if not self._token or self._peer != peer or not auth.isascii() or not secrets.compare_digest(
                auth, "Bearer " + self._token
            ):
                raise PermissionError
            if action == "disconnect":
                self._reset()
            elif action in ("task", "note"):
                self._add(_Item(action, _text(payload.get("text"))))
            elif action != "state":
                raise ValueError("İzin verilmeyen işlem.")
            return self._snapshot(desktop=False)

    def _day_path(self, day: str) -> Path:
        if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            raise ValueError("Gün seçin.")
        path = self._notes / (dt.date.fromisoformat(day).isoformat() + ".md")
        if path.resolve() != path or (path.exists() and path.stat().st_nlink > 1):
            raise ValueError("Bağlantı dosyaları aktarılamaz.")
        return path

    def _entries(self, day: str) -> list[str]:
        path = self._day_path(day)
        if not path.is_file():
            return []
        if path.stat().st_size > 1_000_000:
            raise ValueError("Günlük not dosyası çok büyük.")
        entries = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("- "):
                try:
                    entries.append(_text(line[2:]))
                except ValueError:
                    continue
        return entries

    def _approve(self, item: _Item):
        if item.kind == "note":
            now = dt.datetime.now()
            day = now.date().isoformat()
            path = self._day_path(day)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                prefix = f"# {day} Notları\n\n" if not fh.tell() else "\n"
                fh.write(f"{prefix}- [{now:%H:%M}] {item.text} #mobil\n")
            item.status = "saved"
            return
        item.status = "queued"
        try:
            item.job = self._submit(item.text)
            if not item.job:
                item.status = "failed"
        except Exception:
            item.status = "failed"

    def action(self, action: str, payload: dict | None = None) -> dict:
        """Yalnızca yerel HUD çağırır. Ağ istekleri bu yönteme yönlendirilmez."""
        if action == "stop":
            self.stop()
        payload = payload or {}
        if not isinstance(payload, dict):
            return {"ok": False, "error": "Geçersiz istek."}
        with self._lock:
            try:
                if action == "start":
                    self._start(payload.get("host"))
                elif action == "verify_phone":
                    if (not self._active() or self._checking or not self._tls_warning
                            or payload.get("session") != self._session):
                        raise ValueError("Doğrulama için güncel oturumu bekleyin.")
                    observed = re.sub(r"[:\s-]", "", str(payload.get("fingerprint", ""))).upper()
                    if not re.fullmatch("[0-9A-F]{64}", observed) or not secrets.compare_digest(
                            observed, self._server.fingerprint.replace(":", "")):
                        raise ValueError("Parmak izi eşleşmedi. Kodu girmeyin ve bağlantıyı kapatın.")
                    self._tls_warning = ""
                elif action not in ("state", "stop"):
                    if not self._active() or not self._peer or payload.get("session") != self._session:
                        raise ValueError("Önce telefonu eşleştirin.")
                    if action in ("notes", "share_note"):
                        entries = self._entries(payload.get("day"))
                        if action == "notes":
                            return {"ok": True, "notes": entries}
                        text = payload.get("text")
                        if text not in entries:
                            raise ValueError("Not değişti. Listeyi yenileyin.")
                        self._add(_Item("outgoing", text, "sent", shared=True))
                    else:
                        item = self._items.get(str(payload.get("id")))
                        if item and item.status == "pending" and action == "approve":
                            self._approve(item)
                        elif item and item.status == "pending" and action == "reject":
                            item.status = "rejected"
                        elif (item and action == "share_result" and item.status == "done"
                              and item.result and not _SECRET.search(item.result)):
                            item.shared = True
                        else:
                            raise ValueError("İşlem bu kayıt için geçerli değil.")
                return {"ok": True, **self._snapshot(desktop=True)}
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            except ImportError:
                return {"ok": False, "error": "Mobil bağlantı için cryptography ve qrcode paketlerini kurun."}
            except OSError:
                return {"ok": False, "error": "Bağlantı veya günlük dosyası açılamadı."}

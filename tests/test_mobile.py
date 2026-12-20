"""Mobil kontrolün gerçek HTTPS akışını yalnızca loopback üzerinde doğrular."""
import datetime as dt
import hashlib
import http.client
import json
import os
import io
from types import SimpleNamespace
import ssl
from urllib.parse import urlsplit

import pytest

from zyros import mobile


class MemoryTransport:
    """Test-only HTTPS transport with real TLS records and no network sockets."""

    def __init__(self, server, context):
        self.server = server
        incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.client = context.wrap_bio(incoming, outgoing, server_hostname="127.0.0.1")
        self.peer = server.context.wrap_bio(outgoing, incoming, server_side=True)
        pending = [self.client, self.peer]
        for _ in range(10):
            for side in pending.copy():
                try:
                    side.do_handshake()
                    pending.remove(side)
                except ssl.SSLWantReadError:
                    pass
            if not pending:
                break
        assert not pending
        assert hashlib.sha256(self.client.getpeercert(True)).digest().hex(":").upper() == server.fingerprint
        self.request = io.BytesIO()

    def sendall(self, data):
        self.client.write(data)
        remaining = len(data)
        while remaining:
            remaining -= self.request.write(self.peer.read(remaining))

    def makefile(self, *args):
        self.request.seek(0)
        channel = SimpleNamespace(makefile=lambda *a: self.request, sendall=self.peer.write,
                                  settimeout=lambda timeout: None)
        self.server.finish_request(channel, ("127.0.0.1", 0))
        result = io.BytesIO()
        try:
            while True:
                result.write(self.client.read())
        except ssl.SSLWantReadError:
            result.seek(0)
            return result

    def close(self):
        pass


class Client:
    def __init__(self, desktop):
        url = urlsplit(desktop["url"])
        assert url.hostname == "127.0.0.1"
        self.authority = url.netloc
        self.origin = desktop["url"]
        self.server = desktop.get("_test_server")
        pem = self.server.test_pem if self.server else ssl.get_server_certificate((url.hostname, url.port), timeout=3)
        fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).digest().hex(":").upper()
        assert fingerprint == desktop["fingerprint"]
        self.context = ssl.create_default_context(cadata=pem)
        self.token = ""

    def request(self, path="/api", data=None, **headers):
        conn = http.client.HTTPSConnection(self.authority, context=self.context, timeout=3)
        if self.server:
            conn.sock = MemoryTransport(self.server, self.context)
        try:
            if data is None:
                conn.request("GET", path, headers=headers)
            else:
                defaults = {"Origin": self.origin, "Content-Type": "application/json"}
                if self.token:
                    defaults["Authorization"] = "Bearer " + self.token
                conn.request("POST", path, body=json.dumps(data), headers={**defaults, **headers})
            response = conn.getresponse()
            assert response.getheader("Cache-Control") == "no-store"
            body = response.read().decode()
            return response.status, json.loads(body) if data is not None else body
        finally:
            conn.close()

    def post(self, action, **payload):
        return self.request(data={"action": action, **payload})

    def pair(self, desktop):
        status, data = self.post("pair", code=desktop["code"])
        assert status == 200
        self.token = data["token"]
        assert len(self.token) > 32


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(mobile, "_addresses", lambda: ["127.0.0.1"])
    jobs = []

    def submit(text):
        jobs.append(text)
        return str(len(jobs))

    results = {}
    bridge = mobile.MobileBridge(tmp_path, submit, results.get)
    # İsteğe bağlı izole test hattı. TLS, parmak izi, HTTP ve eşleştirme
    # kontrolleri aynıdır. CI varsayılan olarak gerçek dinleyiciyi sınar.
    if os.getenv("ZYROS_TEST_MEMORY_TLS") == "1":
        original = ssl.SSLContext.load_cert_chain

        def capture_cert(context, path, **kwargs):
            original(context, path, **kwargs)
            context.test_pem = path.read_text("ascii").split("-----END ENCRYPTED PRIVATE KEY-----")[-1].strip()

        monkeypatch.setattr(ssl.SSLContext, "load_cert_chain", capture_cert)
    try:
        yield bridge, jobs, results
    finally:
        bridge.stop()


def start(bridge):
    desktop = bridge.action("start", {"host": "127.0.0.1"})
    assert desktop["ok"] and desktop["active"]
    assert desktop["qr"].startswith("data:image/png;base64,")
    if os.getenv("ZYROS_TEST_MEMORY_TLS") == "1":
        desktop["_test_server"] = bridge._server
        bridge._server.test_pem = bridge._server.context.test_pem
    return desktop, Client(desktop)


def test_off_by_default_and_only_selected_lan_address(app, tmp_path):
    bridge, _, _ = app
    assert not bridge.action("state")["active"]
    for host in ("0.0.0.0", "1.2.3.4", "::", "localhost", "../notes", None):
        assert not bridge.action("start", {"host": host})["ok"]
    assert not list(tmp_path.iterdir())
    assert not bridge.action("approve", {"id": "1"})["ok"]


def test_tls_assets_authentication_and_origin_checks(app):
    bridge, jobs, _ = app
    desktop, phone = start(bridge)
    for path in ("/", "/mobile-client.css", "/mobile-client.js"):
        status, body = phone.request(path)
        assert status == 200 and body and desktop["code"] not in body
    for path in ("/mobile.js", "/index.html", "/../prefs.json", "/api", "/notes/2026-01-01.md"):
        assert phone.request(path)[0] == 404
    pair = {"action": "pair", "code": desktop["code"]}
    assert phone.request(data=pair, Origin="https://other.invalid")[0] == 403
    assert phone.request(data=pair, Host="other.invalid")[0] == 403
    assert phone.request(data=pair, **{"Content-Type": "text/plain"})[0] == 400
    assert phone.post("state")[0] == 401
    assert phone.post("task", text="test")[0] == 401
    assert phone.post("pair", code="hatalı")[0] == 401
    phone.pair(desktop)
    assert not bridge.action("state")["code"]
    stranger = Client(desktop)
    assert stranger.post("pair", code=desktop["code"])[0] == 401
    assert stranger.post("state")[0] == 401
    assert stranger.request(data={"action": "state"}, Authorization="Bearer fake")[0] == 401
    for action in ("start", "approve", "notes", "share_result", "status", "share_note"):
        assert phone.post(action)[0] == 400
    for text in ("", " \n", 123, "a" * 2001, "test\u202egizli", "API_KEY=özel"):
        assert phone.post("task", text=text)[0] == 400
    for length in (17000, 32769, 49000):
        assert phone.post("task", text="a" * length)[0] == 413
    assert not jobs and not bridge.action("state")["items"]


def test_task_approval_and_separate_result_release(app):
    bridge, jobs, results = app
    desktop, phone = start(bridge)
    phone.pair(desktop)
    assert phone.post("task", text="Görev bir")[0] == 200
    item = bridge.action("state")["items"][0]
    assert item["status"] == "pending" and not jobs
    key = {"session": desktop["session"], "id": item["id"]}
    assert not bridge.action("approve", {**key, "session": "old"})["ok"]
    assert not bridge.action("share_result", key)["ok"]
    assert phone.post("approve", **key)[0] == 400
    assert not jobs
    assert bridge.action("approve", key)["ok"]
    assert not bridge.action("approve", key)["ok"]
    assert jobs == ["Görev bir"]
    results["1"] = {"status": "paused"}
    assert phone.post("state")[1]["items"][0]["status"] == "paused"
    results["1"] = {"status": "running"}
    assert phone.post("state")[1]["items"][0]["status"] == "running"
    results["1"] = {"status": "done", "result": "Özel yanıt", "debug": "gizli"}
    state = phone.post("state")[1]
    assert state["items"][0]["status"] == "done"
    assert "result" not in state["items"][0] and "id" not in state["items"][0]
    assert not ({"session", "token", "code", "peer", "hosts"} & set(state))
    assert bridge.action("state")["items"][0]["result"] == "Özel yanıt"
    results["1"]["result"] = "sonradan değişti"
    assert bridge.action("share_result", key)["ok"]
    released = phone.post("state")[1]["items"][0]
    assert released["result"] == "Özel yanıt" and "debug" not in released
    phone.post("task", text="Görev iki")
    key["id"] = bridge.action("state")["items"][0]["id"]
    assert bridge.action("reject", key)["ok"]
    assert not bridge.action("approve", key)["ok"]
    assert jobs == ["Görev bir"]
    phone.post("task", text="Görev üç")
    key["id"] = bridge.action("state")["items"][0]["id"]
    assert bridge.action("approve", key)["ok"]
    results["2"] = {"status": "done", "result": "password=1234"}
    assert bridge.action("state")["items"][0]["blocked"]
    assert not bridge.action("share_result", key)["ok"]
    assert "result" not in phone.post("state")[1]["items"][0]


def test_notes_require_explicit_selection_and_append_only(app, tmp_path):
    bridge, jobs, _ = app
    desktop, phone = start(bridge)
    phone.pair(desktop)
    day = dt.date.today().isoformat()
    payload = {"session": desktop["session"], "day": day}
    notes = tmp_path / "notes"
    notes.mkdir()
    path = notes / f"{day}.md"
    original = "# Notlar\n- Alışveriş\n- Özel not\n- token: gizli\n"
    path.write_text(original, encoding="utf-8")
    assert not bridge.action("notes", {**payload, "day": "../prefs"})["ok"]
    assert bridge.action("notes", payload)["notes"] == ["Alışveriş", "Özel not"]
    assert phone.post("state")[1]["items"] == []
    for text in ("token: gizli", "Dosyada olmayan satır"):
        assert not bridge.action("share_note", {**payload, "text": text})["ok"]
    assert bridge.action("share_note", {**payload, "text": "Alışveriş"})["ok"]
    state = phone.post("state")[1]
    assert [item["text"] for item in state["items"]] == ["Alışveriş"]
    assert phone.post("note", text="Süt al\n- [ ] Ekmek al")[0] == 200
    assert path.read_text(encoding="utf-8") == original
    key = {**payload, "id": bridge.action("state")["items"][0]["id"]}
    assert bridge.action("approve", key)["ok"]
    assert not bridge.action("approve", key)["ok"]
    new = path.read_text(encoding="utf-8")
    assert new.startswith(original) and new.endswith("Süt al - [ ] Ekmek al #mobil\n")
    assert not jobs


def test_attempt_limit_expiry_revocation_and_token_rotation(app, monkeypatch):
    bridge, _, _ = app
    desktop, phone = start(bridge)
    for _ in range(5):
        assert phone.post("pair", code="x")[0] == 401
    assert not bridge.action("state")["active"]
    monkeypatch.setattr(mobile, "PAIR_SECONDS", 0)
    assert not bridge.action("start", {"host": "127.0.0.1"})["active"]
    monkeypatch.setattr(mobile, "PAIR_SECONDS", 120)
    desktop, phone = start(bridge)
    phone.pair(desktop)
    phone.post("task", text="bekleyen")
    bridge.stop()
    assert not bridge.action("state")["active"]
    new, second = start(bridge)
    assert new["session"] != desktop["session"] and not new["items"]
    second.pair(new)
    assert second.request(data={"action": "state"}, Authorization="Bearer " + phone.token)[0] == 401
    assert second.post("disconnect")[1] == {"active": False}
    assert not bridge.action("state")["active"]
    monkeypatch.setattr(mobile, "SESSION_SECONDS", 0)
    desktop, phone = start(bridge)
    phone.pair(desktop)
    assert not bridge.action("state")["active"]


def test_local_probe_rejects_changed_certificate(app, monkeypatch):
    bridge, _, _ = app
    monkeypatch.setattr(mobile, "_check_local_certificate", lambda *_: "Uyuşmazlık")
    result = bridge.start_checked("127.0.0.1")
    assert not result["ok"] and "code" not in result
    assert not bridge.action("state")["active"]


def test_checked_start_without_interception(app, monkeypatch):
    bridge, _, _ = app
    monkeypatch.setattr(mobile, "_check_local_certificate", lambda *_: "")
    state = bridge.start_checked("127.0.0.1")
    assert state["code"] and not state["needs_verification"]


def test_phone_verification_is_desktop_only_and_session_bound(app, monkeypatch):
    bridge, _, _ = app
    # Bind only to loopback while exercising the LAN warning branch.
    monkeypatch.setattr(mobile, "_addresses", lambda: ["192.168.1.7"])
    server = mobile._Server
    monkeypatch.setattr(mobile, "_Server", lambda host, owner: server("127.0.0.1", owner))
    monkeypatch.setattr(mobile, "_check_local_certificate", lambda *_: "Uyuşmazlık")
    state = bridge.start_checked("192.168.1.7")
    assert state["needs_verification"] and not state["code"]
    assert not bridge.action("state")["code"]
    with pytest.raises(PermissionError):
        bridge._phone(bridge._server, "127.0.0.1", "", {"action": "pair", "code": bridge._code})
    payload = {"session": state["session"], "fingerprint": state["fingerprint"].lower().replace(":", " ")}
    assert not bridge.action("verify_phone", {**payload, "session": "old"})["ok"]
    for invalid in ("", "a" * 64, state["fingerprint"][:-1]):
        assert not bridge.action("verify_phone", {**payload, "fingerprint": invalid})["ok"]
    assert not bridge.action("state")["code"]
    assert bridge.action("verify_phone", payload)["code"]
    assert not bridge.action("verify_phone", payload)["ok"]


def test_probe_hashes_der_not_pem(monkeypatch):
    der = b"sample"
    monkeypatch.setattr(ssl, "get_server_certificate", lambda *a, **kw: ssl.DER_cert_to_PEM_cert(der))
    expected = hashlib.sha256(der).digest().hex(":").upper()
    assert not mobile._check_local_certificate(("127.0.0.1", 443), expected)
    assert mobile._check_local_certificate(("127.0.0.1", 443), "wrong")


def test_browser_recovery_requires_exact_leaf(app, monkeypatch):
    bridge, _, _ = app
    original = ssl.SSLContext.load_cert_chain
    leaves = []

    def capture(context, path, **kw):
        original(context, path, **kw)
        leaves.append(path.read_text("ascii").split("-----END ENCRYPTED PRIVATE KEY-----")[-1].strip())

    monkeypatch.setattr(ssl.SSLContext, "load_cert_chain", capture)
    monkeypatch.setattr(mobile, "_check_local_certificate", lambda *_: "Changed leaf")
    seen = []
    def browser(url):
        seen.append(url)
        return leaves[-1]

    state = bridge.start_checked("127.0.0.1", browser)
    assert state["browser_verified"] and state["code"] and seen == [state["url"] + "/"]
    assert "browser_verified" not in bridge._snapshot(False)
    bridge.stop()
    stale = bridge.start_checked("127.0.0.1", lambda url: leaves[0])
    assert not stale["ok"] and "code" not in stale
    assert not bridge.action("state")["active"]


def test_browser_failure_closes_local_session(app, monkeypatch):
    bridge, _, _ = app
    monkeypatch.setattr(mobile, "_check_local_certificate", lambda *_: "Changed leaf")

    def timeout(url):
        raise TimeoutError()

    for probe in (timeout, lambda url: "", lambda url: "invalid"):
        result = bridge.start_checked("127.0.0.1", probe)
        assert not result["ok"] and "code" not in result

    def cancelled(url):
        bridge.stop()
        return ""

    assert not bridge.start_checked("127.0.0.1", cancelled)["ok"]
    assert not bridge.action("state")["active"]

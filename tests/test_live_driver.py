"""Integration test (automatic on Windows CI, opt-in locally) against a clean browser profile and a loopback page."""
import json
import os
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from zyros.builtin_skills.tarayici_asistan import skill


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("""<input id="q"><a href="/docs">Belge</a>
            <p hidden>Gizli</p>
            <script>setTimeout(() => document.body.insertAdjacentHTML('beforeend',
            '<p>Ürün</p><table><tr><td>Çelik</td><td>25</td></tr></table>'), 800)</script>""".encode())


def test_live_driver(monkeypatch, tmp_path):
    driver = os.getenv("ZYROS_TEST_DRIVER")
    if not driver and os.getenv("GITHUB_ACTIONS") == "true" and os.name == "nt":
        driver = shutil.which("chromedriver") or shutil.which("geckodriver")
        assert driver, "Windows CI requires ChromeDriver or GeckoDriver"
    if not driver:
        pytest.skip("Set ZYROS_TEST_DRIVER to ChromeDriver, EdgeDriver or GeckoDriver")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with ThreadingHTTPServer(("127.0.0.1", 0), Page) as server, httpx.Client(trust_env=False, timeout=30) as client:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        proc = subprocess.Popen([driver, f"--port={port}"],
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        base = f"http://127.0.0.1:{port}"
        sid = None
        try:
            for _ in range(80):
                try:
                    if client.get(base+"/status").is_success:
                        break
                except httpx.ConnectError:
                    time.sleep(.1)
            options = {"args": ["--headless=new", "--disable-gpu", "--disable-extensions", "--no-first-run", "--disable-background-networking",
                                f"--user-data-dir={tmp_path / 'profile'}"]}
            if os.getenv("ZYROS_TEST_CHROME"):
                options["binary"] = os.environ["ZYROS_TEST_CHROME"]
            caps = {"browserName": "chrome", "goog:chromeOptions": options}
            if "msedgedriver" in os.path.basename(driver).lower():
                caps = {"browserName": "MicrosoftEdge", "ms:edgeOptions": options}
            if "geckodriver" in os.path.basename(driver).lower():
                caps = {"browserName": "firefox", "moz:firefoxOptions": {"args": ["-headless"]}}
            response = client.post(base+"/session", json={"capabilities": {"alwaysMatch": caps}})
            assert response.is_success, response.text
            sid = response.json()["value"]["sessionId"]
            monkeypatch.setenv("ZYROS_WEBDRIVER_SESSION", sid)
            monkeypatch.setenv("ZYROS_WEBDRIVER_URL", base)
            url = f"http://127.0.0.1:{server.server_port}/"
            assert url in skill.run("open", url)
            assert url in skill.run("wait", url, selector="table")
            assert json.loads(skill.run("extract", url, selector="p"))["rows"] == ["Ürün"]
            assert json.loads(skill.run("links", url))["rows"] == [["Belge", url+"docs"]]
            assert json.loads(skill.run("table", url))["rows"] == [["Çelik", "25"]]
            assert "doğrulandı" in skill.run("fill", url, selector="#q", text="Örnek")
            assert skill.run("fill", url, selector="#q", text="Tekrar").startswith("HATA")
            assert skill.run("table", url+"other").startswith("HATA")
        finally:
            try:
                if sid:
                    client.delete(base+"/session/"+sid)
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                server.shutdown()

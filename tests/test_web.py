import json
import threading

import httpx
import pytest
from openpyxl import load_workbook

from zyros import web
from zyros.builtin_skills.tarayici_asistan import skill as browser
from zyros.tools.registry import Registry

SITE = "https://example.org/"
TABLE = """<title>Fiyat</title><table>
<tr><th rowspan="2">Ürün</th><th colspan="2">Fiyat</th></tr>
<tr><td>TL</td><td>USD</td></tr><tr><td>=1+1</td><td>50</td><td>2</td></tr>
</table>"""


@pytest.fixture
def network(monkeypatch):
    calls = []
    def handler(req):
        calls.append(req.url.path)
        assert req.headers["host"] == "example.org"
        assert req.extensions["sni_hostname"] == "example.org"
        if req.url.path == "/retry" and calls.count("/retry") == 1:
            return httpx.Response(503)
        if req.url.path == "/go":
            return httpx.Response(302, headers={"location": "/table"})
        if req.url.path == "/local":
            return httpx.Response(302, headers={"location": "http://127.0.0.1/"})
        if req.url.path == "/missing":
            return httpx.Response(404)
        if req.url.path == "/loop":
            return httpx.Response(301, headers={"location": "/loop"})
        if req.url.path == "/pdf":
            return httpx.Response(200, headers={"content-type":"application/pdf"}, content=b"%PDF")
        return httpx.Response(200, headers={"content-type":"text/html; charset=windows-1254"},
                              content=TABLE.encode("cp1254"))
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **k: client(transport=httpx.MockTransport(handler)))
    def resolve(host, *args, **kwargs):
        return [(0, 0, 0, "", ("93.184.216.34" if host == "example.org" else "127.0.0.1", 80))]
    monkeypatch.setattr(web.socket, "getaddrinfo", resolve)
    return calls


def test_columns_and_partial_failure(network):
    report = web.collect([SITE+"go", SITE+"table#test", SITE+"missing"], "tables")
    assert network == ["/go", "/table", "/missing"]
    assert "404" in report["errors"][0]
    assert report["sources"][0]["url"] == SITE+"table"
    assert report["sources"][0]["tables"][0][:2] == [["Ürün","Fiyat","Fiyat"],["Ürün","TL","USD"]]


@pytest.mark.parametrize("path", ["local", "loop", "pdf", "missing"])
def test_no_follow_or_retry(network, path):
    with pytest.raises(ValueError):
        web.collect([SITE+path])
    assert network == ["/"+path]


def test_retry_and_cancel(network):
    assert web.collect([SITE+"retry"])["sources"]
    assert network == ["/retry","/retry"]
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(InterruptedError):
        web.collect([SITE], cancel=cancel)
    assert len(network) == 2


def test_byte_limit(network, monkeypatch):
    monkeypatch.setattr(web, "MAX_BYTES", 5)
    with pytest.raises(ValueError):
        web.collect([SITE])


def test_links_and_hidden_text():
    content = """<main><h1>Doğru</h1><div hidden>gizli</div><script>bad()</script>
      <a href="/a#foo">Bir</a><a href="/a?utm_medium=test">İki</a>
      <a href="javascript:void(0)">Test</a><a href="mailto:a@example.org">Posta</a></main>"""
    assert web.parse(SITE, content, "text/html","links")["links"] == [["Bir",SITE+"a"]]
    text = web.parse(SITE, content, "text/html","text")["text"]
    assert "Doğru" in text and "gizli" not in text and "bad()" not in text


def test_normalize_search_and_keep_query_variants():
    rows = [None, {}, {"url":"file:///tmp"}, {"href":SITE+"a?utm_source=a#test"},
            {"href":SITE+"a"}, {"url":SITE+"a?page=2"}, {"url":SITE+"b"}]
    assert len(web.results(rows, 10)) == 3
    assert len(web.results(rows, 1)) == 1


@pytest.mark.parametrize("value", ["javascript:foo", "https://a:b@host/", "https://host:0",
                                   "https://host:90000", "https://bad host", "file:///local"])
def test_reject_address(value):
    with pytest.raises(ValueError):
        web.url(value)


def test_registry_and_export(network, tmp_path):
    reg = Registry()
    web.register(reg, threading.Event())
    assert reg.get("web_export").mutating and not reg.get("web_research").mutating
    out = tmp_path/"data.xlsx"
    args = dict(urls=[SITE], mode="tables", destination=str(out))
    result = reg.execute("web_export", args, lambda _:True)
    assert out.exists(), result
    book = load_workbook(out)
    assert book.active["C2"].value == SITE
    assert book.worksheets[1]["A3"].data_type == "s"
    assert reg.execute("web_export", args, lambda _:True).startswith("HATA")
    assert network == ["/"]
    dest = tmp_path/"data.json"
    web.export(str(dest), [SITE], "tables")
    assert json.loads(dest.read_text("utf8"))["sources"][0]["tables"][0][2][0] == "=1+1"


@pytest.mark.parametrize("action", ["wait","links","extract","table"])
def test_dynamic_reads(monkeypatch, action):
    responses = iter([None, {"count":2,"rows":[["ok",SITE]]}])
    def command(client, route, params=None):
        if route == "execute/sync":
            assert params["args"][0] == action
            return next(responses)
        return {"url": SITE, "window":"A"}[route]
    monkeypatch.setattr(browser, "_command", command)
    monkeypatch.setattr(browser.time, "sleep", lambda _:None)
    result = browser._read(None, action, SITE, ".item", 1, 3)
    assert SITE in result
    if action != "wait":
        assert json.loads(result)["truncated"]


@pytest.mark.parametrize("changed", ["window","url"])
def test_changed_context_discards_results(monkeypatch, changed):
    active = {"window":"A", "url":SITE}
    def command(client, route, params=None):
        if route == "execute/sync":
            active[changed] += "x"
            return {"count":1, "rows":["unrelated"]}
        return active[route]
    monkeypatch.setattr(browser, "_command", command)
    assert browser._read(None, "extract", SITE, "p", 5, 0).startswith("HATA")


def test_rss(monkeypatch):
    xml = b"<rss><channel><item><title>A</title><link>https://example.org/</link></item></channel></rss>"
    with httpx.Client(transport=httpx.MockTransport(lambda _:httpx.Response(200, content=xml))) as client:
        monkeypatch.setattr(httpx,"stream",lambda *a, **k:client.stream("GET",SITE))
        assert web.rss_search("A", 3)[0]["url"] == SITE

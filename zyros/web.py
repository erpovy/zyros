"""Kaynak adresli, sınırlı web okuma ve tablo dışa aktarma."""
from __future__ import annotations

import codecs
import ipaddress
import json
import os
import re
import socket
import ssl
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from lxml import html, etree

from zyros.tools.registry import Tool, schema

MAX_BYTES = 2 * 1024 * 1024
MAX_URLS = 6
AGENT = "Zyros/3.12 (https://github.com/erpovy/zyros)"


def url(value):
    if not isinstance(value, str) or not value or len(value) > 4096 or re.search(r"[\s\\\x00-\x1f]", value):
        raise ValueError("Geçersiz web adresi.")
    parts = urlsplit(value)
    if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username is not None or parts.port == 0:
        raise ValueError("Kimlik bilgisi içermeyen HTTP(S) adresi gerekli.")
    return str(httpx.URL(value).copy_with(fragment=None))


def identity(value):
    clean = url(value)
    parts = urlsplit(clean)
    query = "&".join(s for s in parts.query.split("&")
                     if not re.match(r"(?i)^(utm_\w+|fbclid|gclid)=", s))
    return parts.netloc, parts.scheme, parts.path or "/", query


def results(rows, limit):
    seen = set()
    found = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            link = url(row.get("href") or row.get("url"))
            key = identity(link)
        except (ValueError, httpx.InvalidURL, UnicodeError):
            continue
        if key in seen:
            continue
        seen.add(key)
        found.append(dict(title=str(row.get("title") or link)[:300], url=link,
                          snippet=str(row.get("body") or row.get("snippet") or "")[:900]))
        if len(found) == limit:
            break
    return found


def rss_search(query, limit):
    with httpx.stream("GET", "https://www.bing.com/search", params={"format": "rss", "q": query},
                      headers={"User-Agent": AGENT}, verify=ssl.create_default_context(), timeout=6) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes(chunk_size=16384):
            if len(data) + len(chunk) > 512_000:
                raise ValueError("Arama yanıtı çok büyük.")
            data.extend(chunk)
    try:
        root = etree.fromstring(bytes(data), parser=etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError:
        return []
    return results((dict(title=node.findtext("title"), url=node.findtext("link"),
                         snippet=node.findtext("description")) for node in root.findall("./channel/item")), limit)


def _endpoint(address):
    parsed = httpx.URL(url(address))
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    addresses = socket.getaddrinfo(parsed.host, port, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(a[4][0]) for a in addresses]
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        raise ValueError("Yalnızca herkese açık web adresleri okunabilir.")
    ip = min(ips, key=lambda i: i.version)
    return parsed.copy_with(host=str(ip)), parsed.netloc.decode("ascii"), parsed.raw_host.decode("ascii")


def _check(cancel, deadline):
    if cancel and cancel.is_set():
        raise InterruptedError("İşlem durduruldu.")
    if time.monotonic() >= deadline:
        raise TimeoutError("Web okuma süresi aşıldı.")


def _download(client, address, cancel, deadline):
    visited = set()
    for _ in range(6):
        _check(cancel, deadline)
        if address in visited:
            raise ValueError("Yönlendirme döngüsü.")
        visited.add(address)
        endpoint, host, sni = _endpoint(address)
        for attempt in range(2):
            _check(cancel, deadline)
            try:
                # Bağlantı doğrulanan IP'ye, TLS doğrulaması özgün alan adına yapılır.
                with client.stream("GET", endpoint, headers={"Host": host, "Cookie": ""},
                                   extensions={"sni_hostname": sni},
                                   timeout=min(10, max(0.1, deadline-time.monotonic()))) as response:
                    if response.is_redirect and "location" in response.headers:
                        address = url(urljoin(address, response.headers["location"]))
                        break
                    if response.status_code in (502, 503, 504) and not attempt and "retry-after" not in response.headers:
                        continue
                    response.raise_for_status()
                    mime = response.headers.get("content-type", "").partition(";")[0].lower().strip()
                    if mime not in {"text/html", "application/xhtml+xml", "text/plain", "text/csv", "application/json", ""}:
                        raise ValueError("HTML veya metin sayfası gerekli.")
                    data = bytearray()
                    for piece in response.iter_bytes(chunk_size=32768):
                        _check(cancel, deadline)
                        if len(data) + len(piece) > MAX_BYTES:
                            raise ValueError("Sayfa 2 MB sınırını aşıyor.")
                        data.extend(piece)
                    return address, decode(bytes(data), response.charset_encoding), mime
            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt:
                    raise
        if cancel and cancel.is_set():
            raise InterruptedError("İşlem durduruldu.")
    raise ValueError("Çok fazla yönlendirme.")


def decode(raw, charset=None):
    match = re.search(rb'(?i)<meta[^>]*charset\s*=\s*["\x27 ]*([\w.-]+)', raw[:4096])
    for enc in ("utf-8-sig" if raw.startswith(codecs.BOM_UTF8) else None, charset,
                match[1].decode("ascii") if match else None, "utf-8", "cp1254"):
        if enc:
            try:
                return raw.decode(enc)
            except (LookupError, UnicodeError, ValueError):
                pass
    return raw.decode("utf-8", "replace")


def clean(text):
    return " ".join(text.split())


def _table(table):
    rows = []
    spans = {}
    size = 0
    for tr in table.xpath("./tr|./thead/tr|./tbody/tr|./tfoot/tr"):
        if len(rows) >= 500:
            raise ValueError("Tablo 500 satırı aşıyor.")
        row = {i: v for i, (end, v) in spans.items() if end > len(rows)}
        col = 0
        for cell in tr.xpath("./th|./td"):
            while col in row:
                col += 1
            width, height = (int(cell.get(k, "1")) for k in ("colspan", "rowspan"))
            if not (1 <= width <= 80-col and 1 <= height <= 500):
                raise ValueError("Geçersiz tablo boyutu.")
            value = clean(" ".join(cell.itertext()))
            for i in range(col, col+width):
                row[i] = value
                if height > 1:
                    spans[i] = (len(rows)+height, value)
            col += width
        if row:
            size += sum(len(v) for v in row.values())
            if size > 500_000:
                raise ValueError("Tablo metni çok büyük.")
            rows.append([row.get(i, "") for i in range(max(row)+1)])
    return rows


def parse(address, text, mime, mode, query=""):
    doc = html.fromstring(text) if mime in ("text/html", "application/xhtml+xml", "") and text.strip() else None
    record = dict(url=address, title="", retrieved=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    if doc is not None:
        for node in doc.xpath("//script|//style|//template|//noscript|//svg|//form|//*[@hidden]|//*[@aria-hidden='true']"):
            if node.getparent() is not None:
                node.drop_tree()
        record["title"] = clean(doc.xpath("string(//title)"))[:300]
    if mode == "links":
        links = []
        base = urljoin(address, doc.xpath("string(//base/@href)")) if doc is not None else address
        seen = set()
        for node in doc.xpath("//a[@href]") if doc is not None else []:
            try:
                target = url(urljoin(base, node.get("href")))
                key = identity(target)
            except (ValueError, httpx.InvalidURL, UnicodeError):
                continue
            if key not in seen and not node.get("href").startswith("#"):
                seen.add(key)
                links.append([clean(node.text_content())[:300], target])
            if len(links) > 200:
                links.pop()
                record["truncated"] = True
                break
        if not links:
            raise ValueError("Bağlantı bulunamadı.")
        record["links"] = links
    elif mode == "tables":
        nodes = doc.xpath("//table[not(.//table)]") if doc is not None else []
        if len(nodes) > 10:
            raise ValueError("Sayfada 10'dan fazla tablo var. Tarayıcıda tek tablo seçin.")
        tables = [_table(t) for t in nodes]
        record["tables"] = [t for t in tables if t]
        if not record["tables"]:
            raise ValueError("HTML tablosu bulunamadı.")
    else:
        if doc is not None:
            roots = doc.xpath("//main|//article") or doc.xpath("//body") or [doc]
            text = "\n".join(" ".join(el.itertext()) for el in roots if not el.xpath("ancestor::main|ancestor::article"))
        text = clean(text)
        if not text:
            raise ValueError("Okunabilir metin bulunamadı.")
        terms = set(re.findall(r"\w+", query.casefold()))
        chunks = [text[i:i+700] for i in range(0, len(text), 700)]
        if terms:
            chunks.sort(key=lambda s: -sum(t in s.casefold() for t in terms))
        record["text"] = "\n".join(chunks[:10])
        record["truncated"] = len(chunks) > 10
    return record


def collect(urls, mode="text", query="", cancel=None, fallback_urls=None):
    if not isinstance(urls, list) or not 1 <= len(urls) <= MAX_URLS or mode not in ("text", "links", "tables"):
        raise ValueError("1–6 adres ve geçerli bir okuma modu gerekli.")
    if fallback_urls is not None and (not isinstance(fallback_urls, list) or len(fallback_urls) > MAX_URLS):
        raise ValueError("En fazla 6 yedek adres gerekli.")
    deadline = time.monotonic() + 55
    pages, errors, seen = [], [], set()
    with httpx.Client(verify=ssl.create_default_context(), trust_env=False,
                      limits=httpx.Limits(max_keepalive_connections=0),
                      headers={"User-Agent": AGENT, "Accept-Encoding": "identity"}) as client:
        for i, source in enumerate(urls + (fallback_urls or []), 1):
            if i > len(urls) and (not errors or len(pages) >= len(urls)):
                break
            _check(cancel, deadline)
            try:
                key = identity(source)
                if key in seen:
                    continue
                seen.add(key)
                address, text, mime = _download(client, url(source), cancel, deadline)
                if identity(address) == key or identity(address) not in seen:
                    pages.append(parse(address, text, mime, mode, query))
                seen.update([key, identity(address)])
            except httpx.HTTPStatusError as e:
                errors.append(f"{i}. kaynak HTTP {e.response.status_code}")
            except (ValueError, httpx.HTTPError, httpx.InvalidURL, socket.gaierror, etree.LxmlError) as e:
                errors.append(f"{i}. kaynak: {str(e)[:120] if isinstance(e, ValueError) else type(e).__name__}")
    _check(cancel, deadline)
    if not pages:
        raise ValueError(" | ".join(errors))
    return dict(sources=pages, errors=errors)


def preview(report):
    pages = report["sources"]
    lines = list(report["errors"])
    for i, item in enumerate(pages, 1):
        content = item.get("text") or json.dumps(item.get("links") or item.get("tables"), ensure_ascii=False)
        limit = 8300 // len(pages)
        lines.append(f'[{i}] {item["title"]} • {item["url"]} • {item["retrieved"]}\n' +
                     content[:limit] + (" […]" if len(content) > limit or item.get("truncated") else ""))
    return "\n\n".join(lines)


def _workbook(report, out, cancel):
    from openpyxl import Workbook
    from zyros.office import append_values, verify_zip
    book = Workbook()
    index = book.active
    index.title = "Kaynaklar"
    index.append(["No", "Başlık", "URL", "UTC", "Metin", "Kısaltıldı"])
    index.freeze_panes = "A2"
    for col in "BCE":
        index.column_dimensions[col].width = 45
    for i, item in enumerate(report["sources"], 1):
        if cancel and cancel.is_set():
            raise InterruptedError("İşlem durduruldu.")
        append_values(index, [i, item["title"], item["url"], item["retrieved"],
                              item.get("text", ""), item.get("truncated", False)])
        data = item.get("tables", [])
        if "links" in item:
            data = [[["Metin", "URL"], *item["links"]]]
        for j, rows in enumerate(data, 1):
            ws = book.create_sheet(f"Kaynak {i}-{j}")
            for row in rows:
                append_values(ws, row)
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
    for err in report["errors"]:
        append_values(index, ["Hata", err])
    book.save(out)
    verify_zip(out)


def _summary(report, out, cancel):
    """Kaynak başına bir önizleme sayfası. Tam veri Excel ve JSON içinde."""
    import textwrap
    from PIL import Image, ImageDraw, ImageFont
    from pypdf import PdfReader
    font = "arial.ttf" if os.name == "nt" else "DejaVuSans.ttf"
    body, title = (ImageFont.truetype(font, size) for size in (19, 28))
    for i, source in enumerate(report["sources"], 1):
        if cancel and cancel.is_set():
            raise InterruptedError("İşlem durduruldu.")
        with Image.new("RGB", (992, 1403), "white") as page:
            draw = ImageDraw.Draw(page)
            draw.rectangle((0, 0, 992, 104), fill="#122840")
            draw.text((50, 32), f"ZYROS    /    Web araştırması    •    {i} / {len(report['sources'])}",
                      font=title, fill="white")
            raw = source.get("text") or ""
            if "links" in source:
                raw = "\n".join("   ".join(row) for row in source["links"][:25])
            if "tables" in source:
                raw = "\n".join("   |   ".join(row) for row in source["tables"][0][:25])
            blocks = [source["title"][:150], source["url"][:180], source["retrieved"], "", raw[:4000]]
            lines = []
            for block in blocks:
                for line in block.split("\n"):
                    lines.extend(textwrap.wrap(line, width=72) or [""])
            for j, line in enumerate(lines[:37]):
                while draw.textlength(line, font=body) > 880:
                    line = line[:-2] + "…"
                draw.text((50, 145 + j*29), line, font=body, fill="#18354f")
            draw.line((50, 1250, 942, 1250), fill="#15947e", width=3)
            draw.text((50, 1280), "Önizleme • Ayrıntılar için veriler.xlsx ve kaynaklar.json dosyalarına bakın.",
                      font=body, fill="#18354f")
            draw.text((50, 1320), f"Okunamayan kaynak sayısı • {len(report['errors'])}",
                      font=body, fill="#18354f")
            page.save(out, "PDF", resolution=120, append=i > 1)
    if len(PdfReader(out).pages) != len(report["sources"]):
        raise ValueError("PDF doğrulanamadı.")


def export(destination, urls, mode="text", query="", cancel=None, fallback_urls=None):
    from zyros.office import verify_zip
    path = Path(destination).expanduser().absolute()
    if path.suffix.lower() not in (".xlsx", ".json", ".zip") or os.path.lexists(path):
        raise ValueError("Yeni bir XLSX, ZIP veya JSON hedefi gerekli.")
    report = collect(urls, mode, query, cancel, fallback_urls)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        out = Path(tmp) / path.name
        if path.suffix.lower() == ".json":
            out.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
        else:
            workbook = out if path.suffix.lower() == ".xlsx" else Path(tmp) / "veriler.xlsx"
            _workbook(report, workbook, cancel)
            if path.suffix.lower() == ".zip":
                from zipfile import ZipFile, ZIP_DEFLATED
                summary = Path(tmp) / "ozet.pdf"
                _summary(report, summary, cancel)
                with ZipFile(out, "x", ZIP_DEFLATED) as archive:
                    archive.write(workbook, "veriler.xlsx")
                    archive.write(summary, "ozet.pdf")
                    archive.writestr("kaynaklar.json", json.dumps(report, ensure_ascii=False))
                verify_zip(out)
        if cancel and cancel.is_set():
            raise InterruptedError("İşlem durduruldu.")
        if os.name == "nt":
            out.rename(path)
        else:
            os.link(out, path)
    limited = sum(bool(item.get("truncated")) for item in report["sources"])
    return f'{len(report["sources"])} kaynak kaydedildi, {limited} kısaltıldı: {path} ' + " | ".join(report["errors"])


def register(reg, cancel):
    fields = {"urls": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_URLS},
              "fallback_urls": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_URLS,
                                "description": "Okunamayan kaynaklar için sırayla denenecek açık alternatif adresler."},
              "mode": {"type": "string", "enum": ["text", "links", "tables"]},
              "query": {"type": "string", "description": "Metinde öncelik verilecek sözcükler"}}
    reg.add(Tool("web_research", "1–6 açık web sayfasından kaynaklı metin, bağlantı veya tablo önizlemesi getirir.",
                 schema(fields, ["urls"]), lambda **kw: preview(collect(**kw, cancel=cancel))))
    reg.add(Tool("web_export", "Web metinlerini, bağlantılarını veya HTML tablolarını kaynaklarıyla yeni XLSX/JSON dosyasına veya PDF özetli ZIP paketine kaydeder.",
                 schema({**fields, "destination": {"type": "string"}}, ["urls", "destination"]),
                 lambda **kw: export(**kw, cancel=cancel), mutating=True, scan_args=True))

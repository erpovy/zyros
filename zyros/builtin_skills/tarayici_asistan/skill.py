"""Yerel W3C WebDriver oturumuna bağlanır. Formları göndermez."""
import json
import time
import os
import re
from urllib.parse import urlsplit
import webbrowser

import httpx

ELEMENT = "element-6066-11e4-a52e-4f735466cecf"


def _web_url(value):
    if not isinstance(value, str) or not value or re.search(r"[\s\\\x00-\x1f]", value):
        return False
    try:
        url = urlsplit(value)
        if url.port == 0:
            return False
    except ValueError:
        return False
    return url.scheme in {"http", "https"} and bool(url.hostname) and url.username is None


def _search(query):
    from ddgs import DDGS
    results = []
    for backend in ("duckduckgo", "brave"):
        try:
            results = DDGS(timeout=5).text(query, backend=backend, max_results=6)
            if results:
                break
        except Exception:
            continue
    rows = []
    seen = set()
    for row in results:
        if not isinstance(row, dict):
            continue
        href = row.get("href")
        if not _web_url(href) or href.split("#")[0] in seen:
            continue
        seen.add(href.split("#")[0])
        rows.append(f"{row.get('title') or href}\n{href}\n{str(row.get('body') or '')[:500]}")
    return "\n\n".join(rows) or "HATA: Sonuç bulunamadı. web_search ile deneyin."


def _command(client, route, params=None):
    result = client.get(route) if params is None else client.post(route, json=params)
    if result.is_error:
        try:
            error = result.json()["value"]["error"]
        except (ValueError, KeyError, TypeError):
            error = None
        if error in {"tab crashed", "no such window", "invalid session id"}:
            raise ConnectionError("Tarayıcı sekmesi veya oturumu kapandı.")
    return result.raise_for_status().json()["value"]


def _element(client, selector):
    items = _command(client, "elements", {"using": "css selector", "value": selector})
    if len(items) != 1:
        raise ValueError("Tek bir alan seçin.")
    element_id = items[0][ELEMENT]
    if not re.fullmatch(r"[A-Za-z0-9._-]+", element_id) or element_id in {".", ".."}:
        raise ValueError("Geçersiz öğe kimliği.")
    return f"element/{element_id}/"


_READ = """
const [mode, selector, limit] = arguments;
const visible = node => node.getClientRects().length > 0 &&
    getComputedStyle(node).visibility === 'visible';
const elements = Array.from(document.querySelectorAll(selector)).filter(visible);
if (!elements.length) return null;
const text = el => (el.innerText || '').trim().slice(0, 1000);
if (mode === 'wait') return {count: elements.length};
if (mode === 'table') {
    if (elements.length !== 1 || elements[0].tagName !== 'TABLE') return {error: 'table'};
    const rows = Array.from(elements[0].rows).filter(visible);
    return {count: rows.length, rows: rows.slice(0,limit).map(
        row => Array.from(row.cells).slice(0,40).map(text))};
}
if (mode === 'links') {
    const links = elements.filter(el => el.tagName === 'A' && /^https?:$/.test(el.protocol));
    return {count: links.length, rows: links.slice(0,limit).map(el => [text(el), el.href])};
}
return {count: elements.length, rows: elements.slice(0,limit).map(text)};
"""


def _read(client, action, address, selector, limit, wait):
    selector = selector.strip() or {"links": "a[href]", "table": "table"}.get(action, "")
    if not selector or len(selector) > 500:
        return "HATA: Geçerli bir CSS seçicisi gerekli."
    handle = _command(client, "window")
    deadline = time.monotonic() + wait
    while True:
        if _command(client, "url") != address or _command(client, "window") != handle:
            return "HATA: Sayfa veya sekme değişti."
        data = _command(client, "execute/sync", {"script": _READ, "args": [action, selector, limit]})
        if _command(client, "url") != address or _command(client, "window") != handle:
            return "HATA: Sayfa veya sekme değişti."
        if data and data.get("error"):
            return "HATA: Tek bir görünür tablo seçin."
        if data and data.get("count"):
            if action == "wait":
                return f"{data['count']} görünür öğe bulundu • {address}"
            rows = data["rows"]
            if action == "links":
                rows = [r for r in rows if _web_url(r[1])]
            if not rows:
                return "HATA: Uygun görünür veri bulunamadı."
            result = {"url": address, "count": data["count"], "rows": []}
            size = len(json.dumps(result, ensure_ascii=False))
            for row in rows:
                size += len(json.dumps(row, ensure_ascii=False)) + 2
                if size > 11000:
                    break
                result["rows"].append(row)
            if not result["rows"]:
                return "HATA: Satır çok uzun. Daha dar bir seçim yapın."
            result["truncated"] = len(result["rows"]) < data["count"]
            return json.dumps(result, ensure_ascii=False)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "HATA: Beklenen görünür öğe bulunamadı."
        time.sleep(min(0.25, remaining))


def _active(client, action, url, selector, text):
    current = _command(client, "url")
    title = _command(client, "title")
    if action == "tabs":
        handles = _command(client, "window/handles")
        active = _command(client, "window")
        rows = [f"{i}. {handle}" + (f" • etkin • {title} • {current}" if handle == active else "")
                for i, handle in enumerate(handles, 1)]
        return "\n".join(rows) or "Açık sekme yok."
    if not _web_url(current) or (url and url != current):
        return "HATA: Etkin HTTP(S) adresini kontrol edin."
    if action == "research":
        content = _command(client, _element(client, "body") + "text")
        if _command(client, "url") != current:
            return "HATA: Okuma sırasında adres değişti."
        return f"{title} • {current}\n{content[:8000]}"
    field = _element(client, selector)
    tag = _command(client, field + "name")
    kind = _command(client, field + "property/type")
    if tag not in {"textarea", "input"} or kind not in {"textarea", "text", "search", "email", "tel", "url"}:
        return "HATA: Yalnız metin alanları doldurulabilir."
    if not _command(client, field + "enabled") or _command(client, field + "property/readOnly"):
        return "HATA: Alan devre dışı veya salt okunur."
    if _command(client, field + "property/value") != "" or _command(client, "url") != url:
        return "HATA: Alan dolu veya sayfa değişti."
    try:
        _command(client, field + "value", {"text": text})
    except Exception:
        return "HATA: Yazma sonucu belirsiz. Tekrar denemeden önce alanı kontrol edin."
    try:
        verified = _command(client, "url") == url and _command(client, field + "property/value") == text
    except Exception:
        verified = False
    if not verified:
        return "HATA: Yazılan metin doğrulanamadı. İşlem tekrarlanmadı."
    return "Metin alana yazıldı ve doğrulandı. Form gönderilmedi."


def run(action: str = "", url: str = "", query: str = "", selector: str = "", text: str = "",
        limit: int = 30, wait: int = 5) -> str:
    try:
        reading = action in ("wait", "extract", "links", "table")
        if not reading and action not in ("tabs", "research", "open", "fill"):
            return "HATA: Geçersiz işlem."
        if reading and (type(limit) is not int or not 1 <= limit <= 100 or type(wait) is not int or not 0 <= wait <= 15):
            return "HATA: limit 1–100, wait 0–15 olmalı."
        if (reading or action in ("open", "fill")) and not _web_url(url):
            return "HATA: Geçerli bir HTTP(S) adresi gerekli."
        if action == "fill" and (not selector.strip() or not 1 <= len(text) <= 3000
                                 or re.search(r"[\x00-\x1f\ue000-\uf8ff]", text)):
            return "HATA: CSS seçicisi ve kontrol tuşu içermeyen tek satırlık metin gerekli."
        if action == "research" and url:
            from zyros.web import collect, preview
            try:
                return preview(collect([url]))
            except (ValueError, TimeoutError) as exc:
                return f"HATA: Sayfa okunamadı ({exc})."
        if action == "research" and query.strip():
            return _search(query.strip())
        session = os.getenv("ZYROS_WEBDRIVER_SESSION", "")
        if action == "open" and not session:
            return "Tarayıcı açıldı." if webbrowser.open(url) else "HATA: Tarayıcı açılamadı."
        base = os.getenv("ZYROS_WEBDRIVER_URL", "http://127.0.0.1:9515").rstrip("/")
        if not re.fullmatch(r"http://(?:localhost|127\.0\.0\.1|\[::1\]):[0-9]{1,5}", base):
            return "HATA: ZYROS_WEBDRIVER_URL yerel bir HTTP adresi ve port olmalı."
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session):
            return "HATA: Yerel WebDriver için ZYROS_WEBDRIVER_SESSION ayarı gerekli."
        with httpx.Client(base_url=f"{base}/session/{session}/", timeout=10, trust_env=False) as client:
            if reading:
                return _read(client, action, url, selector, limit, wait)
            if action == "open":
                _command(client, "url", {"url": url})
                actual = _command(client, "url")
                if not _web_url(actual):
                    return "HATA: Açılan sayfa doğrulanamadı."
                if actual != url:
                    return f"Yönlendirme sonrası açılan adres • {actual}"
                return f"Adres açıldı • {actual}"
            return _active(client, action, url, selector, text)
    except ConnectionError:
        return "HATA: Sekme veya oturum kapandı. WebDriver oturumunu ve etkin sekmeyi kontrol edin."
    except Exception as exc:
        return f"HATA: Tarayıcı işlemi tamamlanamadı ({type(exc).__name__}). Adresi, oturumu ve seçiciyi kontrol edin."

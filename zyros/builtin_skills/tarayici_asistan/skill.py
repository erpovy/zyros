"""Yerel W3C WebDriver oturumuna bağlanır. Formları göndermez."""
import os
import re
from urllib.parse import urlsplit
import webbrowser

import httpx

ELEMENT = "element-6066-11e4-a52e-4f735466cecf"


def _web_url(value):
    if not value or re.search(r"[\s\\\x00-\x1f]", value):
        return False
    url = urlsplit(value)
    return url.scheme in {"http", "https"} and bool(url.hostname) and url.username is None


def _search(query):
    from ddgs import DDGS
    results = DDGS(timeout=10).text(query, max_results=6)
    rows = [f"{row['title']}\n{row['href']}\n{row['body'][:500]}"
            for row in results if _web_url(row.get("href"))]
    return "\n\n".join(rows) or "Sonuç bulunamadı."


def _command(client, route, params=None):
    result = client.get(route) if params is None else client.post(route, json=params)
    return result.raise_for_status().json()["value"]


def _element(client, selector):
    items = _command(client, "elements", {"using": "css selector", "value": selector})
    if len(items) != 1:
        raise ValueError("Tek bir alan seçin.")
    element_id = items[0][ELEMENT]
    if not re.fullmatch(r"[A-Za-z0-9._-]+", element_id) or element_id in {".", ".."}:
        raise ValueError("Geçersiz öğe kimliği.")
    return f"element/{element_id}/"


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
        return f"{title} • {current}\n{content[:8000]}"
    field = _element(client, selector)
    tag = _command(client, field + "name")
    kind = _command(client, field + "property/type")
    if tag not in {"textarea", "input"} or kind not in {"textarea", "text", "search", "email", "tel", "url"}:
        return "HATA: Yalnız metin alanları doldurulabilir."
    if _command(client, field + "property/value") or _command(client, "url") != url:
        return "HATA: Alan dolu veya sayfa değişti."
    _command(client, field + "value", {"text": text})
    return "Metin alana yazıldı. Form gönderilmedi."


def run(action: str = "", url: str = "", query: str = "", selector: str = "", text: str = "") -> str:
    try:
        if action not in ("tabs", "research", "open", "fill"):
            return "HATA: Geçersiz işlem."
        if action in ("open", "fill") and not _web_url(url):
            return "HATA: Geçerli bir HTTP(S) adresi gerekli."
        if action == "fill" and (not selector.strip() or not 1 <= len(text) <= 3000
                                 or re.search(r"[\x00-\x1f\ue000-\uf8ff]", text)):
            return "HATA: CSS seçicisi ve kontrol tuşu içermeyen tek satırlık metin gerekli."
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
            if action == "open":
                _command(client, "url", {"url": url})
                return f"Adres açıldı • {url}"
            return _active(client, action, url, selector, text)
    except Exception as exc:
        return f"HATA: Tarayıcı işlemi tamamlanamadı ({type(exc).__name__}). Adresi, oturumu ve seçiciyi kontrol edin."

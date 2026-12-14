"""RSS/Atom haber okuyucu, kategori başlıkları, arama ve kişisel abonelik yöneticisi."""
from __future__ import annotations

import html as html_lib
import json
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import httpx

HEADERS = {"User-Agent": "Mozilla/5.0 Zyros/1.0"}
BUILTIN_FEEDS: dict[str, list[tuple[str, str]]] = {
    "gundem": [
        ("TRT Haber", "https://www.trthaber.com/sondakika.rss"),
        ("AA Gündem", "https://www.aa.com.tr/tr/rss/default?cat=guncel"),
        ("BBC Türkçe", "https://feeds.bbci.co.uk/turkce/rss.xml"),
    ],
    "teknoloji": [
        ("Webrazzi", "https://webrazzi.com/feed/"),
        ("ShiftDelete", "https://shiftdelete.net/feed"),
        ("Hacker News", "https://hnrss.org/frontpage"),
    ],
    "ekonomi": [
        ("TRT Ekonomi", "https://www.trthaber.com/ekonomi_articles.rss"),
        ("AA Ekonomi", "https://www.aa.com.tr/tr/rss/default?cat=ekonomi"),
    ],
    "bilim": [
        ("Bilim Teknoloji", "https://www.trthaber.com/bilim_teknoloji_articles.rss"),
        ("NASA Breaking", "https://www.nasa.gov/rss/dyn/breaking_news.rss"),
    ],
    "spor": [
        ("TRT Spor", "https://www.trthaber.com/spor_articles.rss"),
        ("AA Spor", "https://www.aa.com.tr/tr/rss/default?cat=spor"),
    ],
    "dunya": [
        ("BBC Türkçe", "https://feeds.bbci.co.uk/turkce/rss.xml"),
        ("TRT Dünya", "https://www.trthaber.com/dunya_articles.rss"),
    ],
}


def _feeds_path() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    root.mkdir(parents=True, exist_ok=True)
    return root / "rss_feeds.json"


def _load_subs() -> list[dict[str, str]]:
    p = _feeds_path()
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_subs(items: list[dict[str, str]]) -> None:
    p = _feeds_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _clean_text(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw or "")
    return re.sub(r"\s+", " ", html_lib.unescape(txt)).strip()


def _parse_feed_xml(xml_text: str, limit: int = 10) -> list[dict[str, str]]:
    root = ET.fromstring(xml_text)
    entries: list[dict[str, str]] = []
    # RSS 2.0
    for item in root.findall(".//item")[:limit]:
        title = _clean_text(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()[:22]
        desc = _clean_text(item.findtext("description") or "")[:140]
        if title:
            entries.append({"title": title, "link": link, "date": pub, "desc": desc})
    if entries:
        return entries
    # Atom
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for ent in (root.findall(".//a:entry", ns) or root.findall(".//entry"))[:limit]:
        t_el = ent.find("a:title", ns) or ent.find("title")
        title = _clean_text(t_el.text if t_el is not None and t_el.text else "")
        l_el = ent.find("a:link", ns) or ent.find("link")
        link = l_el.attrib.get("href", "") if l_el is not None else ""
        u_el = ent.find("a:updated", ns) or ent.find("updated")
        pub = (u_el.text or "").strip()[:16] if u_el is not None else ""
        if title:
            entries.append({"title": title, "link": link, "date": pub, "desc": ""})
    return entries


def _fetch_feed(url: str, limit: int) -> list[dict[str, str]]:
    r = httpx.get(url, timeout=10, follow_redirects=True, headers=HEADERS)
    r.raise_for_status()
    return _parse_feed_xml(r.text, limit=limit)


def _format_items(source_name: str, items: list[dict[str, str]]) -> str:
    lines = [f"{source_name} ({len(items)} başlık):"]
    for idx, it in enumerate(items, 1):
        dt_s = f" [{it['date']}]" if it.get("date") else ""
        lines.append(f"{idx}. {it['title']}{dt_s}")
        if it.get("desc"):
            lines.append(f"   {it['desc']}")
    return "\n".join(lines)


def run(
    action: str = "headlines",
    category: str = "gundem",
    url: str = "",
    name: str = "",
    query: str = "",
    limit: int = 8,
) -> str:
    act = (action or "headlines").strip().lower()
    lim = max(1, min(int(limit or 8), 25))

    if act == "subscribe":
        u = (url or "").strip()
        n = (name or "").strip() or u
        if not u.startswith(("http://", "https://")):
            return "HATA: Geçerli bir RSS/Atom URL'si (http/https) verilmelidir."
        subs = [s for s in _load_subs() if s.get("url") != u]
        subs.append({"name": n, "url": u})
        _save_subs(subs)
        return f"RSS aboneliği eklendi: {n} ({u})"

    if act == "unsubscribe":
        q = (name or url or "").strip().lower()
        if not q:
            return "HATA: Kaldırılacak abonelik adı veya URL belirtilmelidir."
        subs = _load_subs()
        kept = [s for s in subs if q not in s.get("name", "").lower() and q not in s.get("url", "").lower()]
        if len(kept) == len(subs):
            return f"'{name or url}' ile eşleşen abonelik bulunamadı."
        _save_subs(kept)
        return f"RSS aboneliği kaldırıldı ({len(subs) - len(kept)} adet)."

    if act == "my_feeds":
        subs = _load_subs()
        if not subs:
            return "Kayıtlı özel RSS aboneliğiniz yok."
        all_lines: list[str] = []
        for s in subs[:10]:
            try:
                items = _fetch_feed(s["url"], min(lim, 5))
                all_lines.append(_format_items(s["name"], items))
            except Exception as exc:
                all_lines.append(f"{s['name']}: okunamadı ({type(exc).__name__})")
        return "\n\n".join(all_lines)

    if act == "read_feed":
        if not url or not url.strip().startswith(("http://", "https://")):
            return "HATA: Geçerli RSS/Atom adresi (url) belirtilmelidir."
        try:
            items = _fetch_feed(url.strip(), lim)
            return _format_items(name or url, items) if items else "Akışta haber öğesi bulunamadı."
        except Exception as exc:
            return f"HATA: RSS akışı okunamadı ({type(exc).__name__})."

    if act in ("headlines", "search"):
        cat = (category or "gundem").strip().lower()
        sources = BUILTIN_FEEDS.get(cat, BUILTIN_FEEDS["gundem"])
        q = (query or "").strip().lower()
        for src_name, src_url in sources:
            try:
                items = _fetch_feed(src_url, 25 if act == "search" else lim)
                if not items:
                    continue
                if act == "search":
                    if not q:
                        return "HATA: Aranacak kelime (query) belirtilmelidir."
                    hits = [it for it in items if q in it["title"].lower() or q in it.get("desc", "").lower()]
                    if hits:
                        return _format_items(f"{src_name} ('{query}')", hits[:lim])
                    continue
                return _format_items(f"{src_name} ({cat})", items[:lim])
            except Exception:
                continue
        return f"'{query}' için haber bulunamadı." if act == "search" else f"HATA: {cat} haber kaynaklarına ulaşılamadı."

    return "HATA: Geçersiz action."

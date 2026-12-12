"""YouTube'da arama yapıp ilk video sonucunu doğrudan tarayıcıda açar."""
from __future__ import annotations

import re
import webbrowser
from urllib.parse import quote_plus

import httpx

VIDEO_RE = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')


def run(query: str) -> str:
    q = (query or "").strip()
    if not q:
        return "HATA: Aranacak video veya şarkı adı boş olamaz."
    search_url = f"https://www.youtube.com/results?search_query={quote_plus(q)}"
    try:
        resp = httpx.get(
            search_url,
            timeout=15,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Zyros/1.0", "Accept-Language": "tr-TR,tr;q=0.9"},
        )
        resp.raise_for_status()
        match = VIDEO_RE.search(resp.text)
        if match:
            video_url = f"https://www.youtube.com/watch?v={match.group(1)}"
            webbrowser.open(video_url)
            return f"YouTube'da '{q}' için ilk video açıldı: {video_url}"
    except Exception:
        pass
    webbrowser.open(search_url)
    return f"YouTube arama sayfası açıldı: {search_url}"

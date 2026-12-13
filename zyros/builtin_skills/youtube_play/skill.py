"""YouTube'da arama yapıp ilk (veya seçilen) videoyu tarayıcıda açar ya da sonuçları listeler."""
from __future__ import annotations

import json
import re
import webbrowser
from urllib.parse import quote_plus

import httpx

VIDEO_RE = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')
TITLE_RE = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})".{0,400}?"title":\{"runs":\[\{"text":"([^"\\]*(?:\\.[^"\\]*)*)"')


def _extract_videos(html: str, limit: int = 5) -> list[tuple[str, str]]:
    titles: dict[str, str] = {}
    for m in TITLE_RE.finditer(html):
        vid, raw_title = m.group(1), m.group(2)
        if vid not in titles:
            try:
                titles[vid] = json.loads(f'"{raw_title}"')
            except ValueError:
                titles[vid] = raw_title
    results: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in VIDEO_RE.finditer(html):
        vid = m.group(1)
        if vid in seen:
            continue
        seen.add(vid)
        results.append((vid, titles.get(vid, "")))
        if len(results) >= limit:
            break
    return results


def run(query: str, index: int = 1, list_only: bool = False) -> str:
    q = (query or "").strip()
    if not q:
        return "HATA: Aranacak video veya şarkı adı boş olamaz."
    idx = max(1, min(int(index or 1), 5))
    search_url = f"https://www.youtube.com/results?search_query={quote_plus(q)}"
    try:
        resp = httpx.get(
            search_url,
            timeout=15,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Zyros/1.0", "Accept-Language": "tr-TR,tr;q=0.9"},
        )
        resp.raise_for_status()
        videos = _extract_videos(resp.text, limit=5)
        if videos:
            if list_only:
                lines = [
                    f"{i}. {title or vid} — https://www.youtube.com/watch?v={vid}"
                    for i, (vid, title) in enumerate(videos, 1)
                ]
                return f"YouTube '{q}' sonuçları:\n" + "\n".join(lines)
            pick = videos[min(idx - 1, len(videos) - 1)]
            vid, title = pick
            video_url = f"https://www.youtube.com/watch?v={vid}"
            webbrowser.open(video_url)
            label = f" ({title})" if title else ""
            order = "ilk" if idx == 1 else f"{idx}."
            return f"YouTube'da '{q}' için {order} video açıldı{label}: {video_url}"
    except Exception:
        pass
    if list_only:
        return f"YouTube arama sonuçları okunamadı: {search_url}"
    webbrowser.open(search_url)
    return f"YouTube arama sayfası açıldı: {search_url}"

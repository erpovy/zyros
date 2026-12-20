"""YouTube video arama, açma, zaman atlama, video metadata bilgisi ve altyazı/transkript çıkarma."""
from __future__ import annotations

import html as html_lib
import json
import re
from urllib.parse import quote_plus
import webbrowser
import xml.etree.ElementTree as ET

import ssl

import httpx

VIDEO_RE = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')
TITLE_RE = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})".{0,400}?"title":\{"runs":\[\{"text":"([^"\\]*(?:\\.[^"\\]*)*)"')
YT_ID_RE = re.compile(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})")
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Zyros/1.0", "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8"}
FILTER_SP = {
    "video": "EgIQAQ%3D%3D",
    "playlist": "EgIQAw%3D%3D",
    "live": "EgJAAQ%3D%3D",
    "short": "EgIYAQ%3D%3D",
    "today": "EgQIAhAB",
    "week": "EgQIAxAB",
}


def _parse_start_seconds(val: str | int | None) -> int:
    if val is None:
        return 0
    s = str(val).strip()
    if not s:
        return 0
    if s.isdigit():
        return max(0, int(s))
    parts = s.split(":")
    if all(p.isdigit() for p in parts) and 2 <= len(parts) <= 3:
        sec = 0
        for p in parts:
            sec = sec * 60 + int(p)
        return sec
    return 0


def _extract_yt_initial_data(html_text: str) -> dict | None:
    m = re.search(r"ytInitialData\s*=\s*(\{.*?\});\s*</script>", html_text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return None


def _walk_renderers(node: object, out: list[dict], limit: int) -> None:
    if len(out) >= limit:
        return
    if isinstance(node, dict):
        vr = node.get("videoRenderer")
        if isinstance(vr, dict) and vr.get("videoId"):
            out.append(vr)
            if len(out) >= limit:
                return
        for v in node.values():
            _walk_renderers(v, out, limit)
    elif isinstance(node, list):
        for item in node:
            _walk_renderers(item, out, limit)


def _extract_videos_rich(html_text: str, limit: int = 5) -> list[dict[str, str]]:
    data = _extract_yt_initial_data(html_text)
    if data:
        renderers: list[dict] = []
        _walk_renderers(data, renderers, limit * 2)
        seen: set[str] = set()
        rich: list[dict[str, str]] = []
        for vr in renderers:
            vid = str(vr.get("videoId") or "")
            if not vid or vid in seen:
                continue
            seen.add(vid)
            title_runs = (vr.get("title") or {}).get("runs") or []
            title = "".join(r.get("text", "") for r in title_runs).strip()
            chan_runs = (vr.get("ownerText") or {}).get("runs") or []
            channel = "".join(r.get("text", "") for r in chan_runs).strip()
            length = str((vr.get("lengthText") or {}).get("simpleText") or "")
            views = str((vr.get("shortViewCountText") or {}).get("simpleText") or "")
            rich.append({"id": vid, "title": title, "channel": channel, "length": length, "views": views})
            if len(rich) >= limit:
                return rich
    # Minimal HTML yedeği (testlerle uyumlu)
    titles: dict[str, str] = {}
    for m in TITLE_RE.finditer(html_text):
        vid, raw_title = m.group(1), m.group(2)
        if vid not in titles:
            try:
                titles[vid] = json.loads(f'"{raw_title}"')
            except ValueError:
                titles[vid] = raw_title
    results: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for m in VIDEO_RE.finditer(html_text):
        vid = m.group(1)
        if vid in seen_ids:
            continue
        seen_ids.add(vid)
        results.append({"id": vid, "title": titles.get(vid, ""), "channel": "", "length": "", "views": ""})
        if len(results) >= limit:
            break
    return results


def _resolve_video_id(query: str) -> str | None:
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", query):
        return query
    m = YT_ID_RE.search(query)
    if m:
        return m.group(1)
    search_url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
    resp = httpx.get(search_url, verify=ssl.create_default_context(), timeout=15, follow_redirects=True, headers=HEADERS)
    resp.raise_for_status()
    vids = _extract_videos_rich(resp.text, limit=1)
    return vids[0]["id"] if vids else None


def _video_info(vid: str) -> str:
    watch_url = f"https://www.youtube.com/watch?v={vid}"
    title = author = desc = length_s = ""
    try:
        oe = httpx.get("https://www.youtube.com/oembed", params={"url": watch_url, "format": "json"}, verify=ssl.create_default_context(), timeout=8)
        if oe.status_code == 200:
            oj = oe.json()
            title = str(oj.get("title") or "")
            author = str(oj.get("author_name") or "")
    except Exception:
        pass
    try:
        page = httpx.get(watch_url, verify=ssl.create_default_context(), timeout=12, follow_redirects=True, headers=HEADERS)
        if page.status_code == 200:
            m_pr = re.search(r"ytInitialPlayerResponse\s*=\s*(\{.*?\});", page.text, re.S)
            if m_pr:
                pr = json.loads(m_pr.group(1))
                vd = pr.get("videoDetails") or {}
                title = title or str(vd.get("title") or "")
                author = author or str(vd.get("author") or "")
                sec = int(vd.get("lengthSeconds") or 0)
                if sec:
                    length_s = f"{sec // 60}:{sec % 60:02d}"
                desc = str(vd.get("shortDescription") or "")[:500]
    except Exception:
        pass
    if not title:
        return f"HATA: Video bilgisi alınamadı ({watch_url})."
    lines = [f"Başlık: {title}"]
    if author:
        lines.append(f"Kanal: {author}" + (f" | Süre: {length_s}" if length_s else ""))
    lines.append(f"Bağlantı: {watch_url}")
    if desc:
        lines.append(f"Açıklama: {desc}")
    return "\n".join(lines)


def _video_transcript(vid: str) -> str:
    watch_url = f"https://www.youtube.com/watch?v={vid}"
    page = httpx.get(watch_url, verify=ssl.create_default_context(), timeout=15, follow_redirects=True, headers=HEADERS)
    page.raise_for_status()
    m_pr = re.search(r"ytInitialPlayerResponse\s*=\s*(\{.*?\});", page.text, re.S)
    if not m_pr:
        return f"HATA: Video oynatıcı verisi okunamadı ({watch_url})."
    pr = json.loads(m_pr.group(1))
    tracks = (((pr.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}).get("captionTracks")) or []
    if not tracks:
        return f"Bu videoda altyazı bulunamadı ({watch_url})."
    chosen = None
    for lang in ("tr", "en"):
        chosen = next((t for t in tracks if str(t.get("languageCode", "")).startswith(lang)), None)
        if chosen:
            break
    if not chosen:
        chosen = tracks[0]
    base_url = chosen.get("baseUrl")
    if not base_url:
        return "HATA: Altyazı adresi bulunamadı."
    cap = httpx.get(base_url, verify=ssl.create_default_context(), timeout=12, headers=HEADERS)
    cap.raise_for_status()
    root = ET.fromstring(cap.text)
    parts = [html_lib.unescape("".join(el.itertext())).strip() for el in root.findall(".//text")]
    clean = " ".join(p.replace("\n", " ") for p in parts if p)
    if not clean:
        return "Altyazı metni boş."
    lang_code = chosen.get("languageCode", "?")
    return f"[{lang_code} Altyazı - {vid}]\n" + clean[:8000]


def run(
    query: str,
    index: int = 1,
    list_only: bool = False,
    action: str = "play",
    filter: str = "all",
    start_seconds: str = "",
) -> str:
    q = (query or "").strip()
    if not q:
        return "HATA: Aranacak video veya şarkı adı boş olamaz."

    act = (action or "play").strip().lower()
    if act == "search":
        list_only = True

    if act in ("info", "transcript"):
        try:
            vid = _resolve_video_id(q)
            if not vid:
                return f"HATA: '{q}' için video bulunamadı."
            return _video_info(vid) if act == "info" else _video_transcript(vid)
        except Exception as exc:
            return f"HATA: YouTube verisi alınamadı ({type(exc).__name__})."

    # Doğrudan URL verilmişse aç
    m_direct = YT_ID_RE.search(q)
    if m_direct and not list_only and act == "play":
        vid = m_direct.group(1)
        sec = _parse_start_seconds(start_seconds)
        video_url = f"https://www.youtube.com/watch?v={vid}" + (f"&t={sec}s" if sec > 0 else "")
        webbrowser.open(video_url)
        return f"YouTube videosu açıldı: {video_url}"

    idx = max(1, min(int(index or 1), 5))
    sp = FILTER_SP.get((filter or "all").strip().lower(), "")
    search_url = f"https://www.youtube.com/results?search_query={quote_plus(q)}" + (f"&sp={sp}" if sp else "")
    try:
        resp = httpx.get(search_url, verify=ssl.create_default_context(), timeout=15, follow_redirects=True, headers=HEADERS)
        resp.raise_for_status()
        videos = _extract_videos_rich(resp.text, limit=5)
        if videos:
            if list_only:
                lines = []
                for i, v in enumerate(videos, 1):
                    meta_bits = [b for b in (v["channel"], v["length"], v["views"]) if b]
                    meta_s = f" [{', '.join(meta_bits)}]" if meta_bits else ""
                    lines.append(f"{i}. {v['title'] or v['id']}{meta_s} — https://www.youtube.com/watch?v={v['id']}")
                return f"YouTube '{q}' sonuçları:\n" + "\n".join(lines)
            pick = videos[min(idx - 1, len(videos) - 1)]
            vid, title = pick["id"], pick["title"]
            sec = _parse_start_seconds(start_seconds)
            video_url = f"https://www.youtube.com/watch?v={vid}" + (f"&t={sec}s" if sec > 0 else "")
            webbrowser.open(video_url)
            label = f" ({title})" if title else ""
            order = "ilk" if idx == 1 else f"{idx}."
            return f"YouTube'da '{q}' için {order} video açıldı{label}: {video_url}"
    except Exception:
        pass
    if list_only:
        return f"HATA: YouTube arama sonuçları okunamadı: {search_url}"
    webbrowser.open(search_url)
    return f"YouTube arama sayfası açıldı: {search_url}"

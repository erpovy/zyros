"""Akıllı pano geçmişi: tür etiketleme, sabitleme, arama, metin dönüşümleri ve geri yükleme."""
from __future__ import annotations

import base64
from collections import Counter
import datetime as dt
import json
import os
from pathlib import Path
import re
from urllib.parse import quote, unquote

import pyperclip

MAX_ITEMS = 100
_TR_MAP = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def _store_path() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    root.mkdir(parents=True, exist_ok=True)
    return root / "clipboard_history.json"


def _load() -> list[dict]:
    p = _store_path()
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    pinned = [i for i in items if i.get("pinned")]
    normal = [i for i in items if not i.get("pinned")]
    merged = (pinned + normal)[:MAX_ITEMS]
    p = _store_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _classify(val: str) -> str:
    s = val.strip()
    if re.match(r"^https?://\S+$", s, re.I):
        return "url"
    if re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", s):
        return "email"
    if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
        try:
            json.loads(s)
            return "json"
        except ValueError:
            pass
    if re.match(r"^[A-Za-z]:\\|^/", s) and "\n" not in s:
        return "path"
    if any(tok in s for tok in ("def ", "import ", "const ", "function ", "class ", "SELECT ")):
        return "code"
    return "text"


def _apply_transform(val: str, op: str) -> tuple[str, bool]:
    """(sonuc, panoya_yazilsin_mi) döndürür."""
    o = (op or "").strip().lower()
    if o == "upper":
        return val.upper(), True
    if o == "lower":
        return val.lower(), True
    if o == "title":
        return val.title(), True
    if o == "trim":
        return "\n".join(ln.strip() for ln in val.splitlines()).strip(), True
    if o == "single_line":
        return re.sub(r"\s+", " ", val).strip(), True
    if o == "dedupe_lines":
        seen: set[str] = set()
        out = []
        for ln in val.splitlines():
            if ln not in seen:
                seen.add(ln)
                out.append(ln)
        return "\n".join(out), True
    if o == "sort_lines":
        return "\n".join(sorted(val.splitlines(), key=str.casefold)), True
    if o == "json_pretty":
        return json.dumps(json.loads(val), ensure_ascii=False, indent=2), True
    if o == "json_minify":
        return json.dumps(json.loads(val), ensure_ascii=False, separators=(",", ":")), True
    if o == "url_encode":
        return quote(val, safe=""), True
    if o == "url_decode":
        return unquote(val), True
    if o == "base64_encode":
        return base64.b64encode(val.encode("utf-8")).decode("ascii"), True
    if o == "base64_decode":
        return base64.b64decode(val.encode("ascii")).decode("utf-8", errors="replace"), True
    if o == "extract_urls":
        urls = re.findall(r"https?://[^\s<>\"']+", val)
        return ("\n".join(dict.fromkeys(urls)) if urls else "Metinde URL bulunamadı."), bool(urls)
    if o == "extract_emails":
        emails = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", val)
        return ("\n".join(dict.fromkeys(emails)) if emails else "Metinde e-posta bulunamadı."), bool(emails)
    if o == "turkish_ascii":
        return val.translate(_TR_MAP), True
    if o == "word_count":
        words = len(val.split())
        lines = len(val.splitlines())
        return f"İstatistik: {len(val)} karakter | {words} kelime | {lines} satır", False
    raise ValueError(f"Geçersiz dönüşüm: {op}")


def run(
    action: str = "list",
    text: str = "",
    query: str = "",
    index: int = 1,
    op: str = "",
    force: bool = False,
) -> str:
    act = (action or "list").strip().lower()
    items = _load()

    if act == "save":
        val = (text or "").strip() or (pyperclip.paste() or "").strip()
        if not val:
            return "HATA: Kaydedilecek pano içeriği boş."
        existing_pin = any(i.get("text") == val and i.get("pinned") for i in items)
        items = [i for i in items if i.get("text") != val]
        items.insert(0, {
            "text": val,
            "kind": _classify(val),
            "pinned": existing_pin,
            "chars": len(val),
            "saved": dt.datetime.now().strftime("%d.%m %H:%M"),
        })
        _save(items)
        preview = val.replace("\n", " ")[:80]
        return f"Pano geçmişine kaydedildi ({min(len(items), MAX_ITEMS)} kayıt): {preview}"

    if act == "list":
        if not items:
            return "Pano geçmişi boş."
        lines = []
        for idx, item in enumerate(items[:20], 1):
            pin_tag = "[★] " if item.get("pinned") else ""
            kind = item.get("kind", "text")
            preview = str(item.get("text", "")).replace("\n", " ")[:90]
            lines.append(f"{idx}. {pin_tag}[{item.get('saved', '')} · {kind}] {preview}")
        return "\n".join(lines)

    if act == "search":
        q = (query or text or "").strip().lower()
        if not q:
            return "HATA: Aranacak metin belirtilmelidir."
        hits = []
        for idx, item in enumerate(items, 1):
            body = str(item.get("text", ""))
            if q in body.lower() or q == str(item.get("kind", "")).lower():
                hits.append(f"{idx}. [{item.get('kind', 'text')}] {body.replace(chr(10), ' ')[:90]}")
        return "\n".join(hits[:15]) if hits else f"'{query or text}' ile eşleşen pano kaydı yok."

    if act == "restore":
        if not items:
            return "Pano geçmişi boş."
        pos = max(1, int(index or 1)) - 1
        if pos >= len(items):
            return f"HATA: {index} numaralı kayıt yok (toplam {len(items)})."
        chosen = str(items[pos].get("text", ""))
        pyperclip.copy(chosen)
        return f"{pos + 1}. kayıt panoya geri yüklendi: {chosen.replace(chr(10), ' ')[:80]}"

    if act in ("pin", "unpin"):
        if not items:
            return "Pano geçmişi boş."
        pos = max(1, int(index or 1)) - 1
        if pos >= len(items):
            return f"HATA: {index} numaralı kayıt yok."
        items[pos]["pinned"] = (act == "pin")
        _save(items)
        return f"{pos + 1}. kayıt {'sabitlendi' if act == 'pin' else 'sabitlemeden çıkarıldı'}."

    if act == "delete":
        if not items:
            return "Pano geçmişi boş."
        pos = max(1, int(index or 1)) - 1
        if pos >= len(items):
            return f"HATA: {index} numaralı kayıt yok."
        removed = items.pop(pos)
        _save(items)
        return f"{pos + 1}. pano kaydı silindi: {str(removed.get('text', '')).replace(chr(10), ' ')[:60]}"

    if act == "transform":
        if not op or not op.strip():
            return "HATA: Uygulanacak dönüşüm (op) belirtilmelidir."
        source_val = (text or "").strip()
        if not source_val and index and index > 1 and index <= len(items):
            source_val = str(items[index - 1].get("text", ""))
        if not source_val:
            source_val = pyperclip.paste() or ""
        if not source_val:
            return "HATA: Dönüştürülecek metin veya pano içeriği boş."
        try:
            out_txt, write_clip = _apply_transform(source_val, op)
        except Exception as exc:
            return f"HATA: Dönüşüm başarısız ({exc})."
        if write_clip:
            pyperclip.copy(out_txt)
            return f"Panoya uygulandı ({op}): {out_txt[:400]}"
        return out_txt

    if act == "stats":
        if not items:
            return "Pano geçmişi boş."
        kinds = Counter(i.get("kind", "text") for i in items)
        pinned_cnt = sum(1 for i in items if i.get("pinned"))
        dist = ", ".join(f"{k}: {v}" for k, v in kinds.most_common())
        return f"Toplam {len(items)} kayıt ({pinned_cnt} sabitli) | Türler: {dist}"

    if act == "clear":
        if force:
            _save([])
            return "Pano geçmişi tamamen temizlendi."
        kept = [i for i in items if i.get("pinned")]
        _save(kept)
        if kept:
            return f"Sabitlenmemiş kayıtlar temizlendi ({len(kept)} sabitli korundu)."
        return "Pano geçmişi temizlendi."

    return "HATA: Geçersiz action."

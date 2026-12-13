"""Akıllı pano geçmişi: metinleri kaydeder, listeler, arar ve panoya geri yükler."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

import pyperclip

MAX_ITEMS = 50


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
    p = _store_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items[:MAX_ITEMS], ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def run(action: str = "list", text: str = "", query: str = "", index: int = 1) -> str:
    act = (action or "list").strip().lower()
    items = _load()

    if act == "save":
        val = (text or "").strip() or (pyperclip.paste() or "").strip()
        if not val:
            return "HATA: Kaydedilecek pano içeriği boş."
        items = [i for i in items if i.get("text") != val]
        items.insert(0, {"text": val, "saved": dt.datetime.now().strftime("%d.%m %H:%M")})
        _save(items)
        preview = val.replace("\n", " ")[:80]
        return f"Pano geçmişine kaydedildi ({len(items[:MAX_ITEMS])} kayıt): {preview}"

    if act == "list":
        if not items:
            return "Pano geçmişi boş."
        lines = []
        for idx, item in enumerate(items[:15], 1):
            preview = str(item.get("text", "")).replace("\n", " ")[:90]
            lines.append(f"{idx}. [{item.get('saved', '')}] {preview}")
        return "\n".join(lines)

    if act == "search":
        q = (query or text or "").strip().lower()
        if not q:
            return "HATA: Aranacak metin belirtilmelidir."
        hits = []
        for idx, item in enumerate(items, 1):
            body = str(item.get("text", ""))
            if q in body.lower():
                hits.append(f"{idx}. {body.replace(chr(10), ' ')[:90]}")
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

    if act == "clear":
        _save([])
        return "Pano geçmişi temizlendi."

    return "HATA: Geçersiz action. Kullanılabilir değerler: save, list, search, restore, clear."

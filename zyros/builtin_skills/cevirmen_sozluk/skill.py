"""Çeviri (Google + MyMemory yedekli), TDK Güncel Türkçe Sözlük, İngilizce sözlük ve dil algılama."""
from __future__ import annotations

from urllib.parse import quote

import httpx

LANG_NAMES = {
    "tr": "Türkçe", "en": "İngilizce", "de": "Almanca", "fr": "Fransızca",
    "es": "İspanyolca", "it": "İtalyanca", "pt": "Portekizce", "ru": "Rusça",
    "ar": "Arapça", "ja": "Japonca", "ko": "Korece", "zh": "Çince", "nl": "Felemenkçe",
}
LANG_ALIASES = {
    "türkçe": "tr", "turkce": "tr", "ingilizce": "en", "english": "en",
    "almanca": "de", "german": "de", "fransızca": "fr", "fransizca": "fr",
    "ispanyolca": "es", "spanish": "es", "rusça": "ru", "rusca": "ru",
    "arapça": "ar", "arapca": "ar", "japonca": "ja", "italyanca": "it",
}
HEADERS = {"User-Agent": "Mozilla/5.0 Zyros/1.0"}


def _norm_lang(code: str, default: str = "tr") -> str:
    c = (code or default).strip().lower()
    return LANG_ALIASES.get(c, c or default)


def _split_chunks(text: str, limit: int = 1200) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    cur = ""
    for part in text.split("\n"):
        if len(cur) + len(part) + 1 <= limit:
            cur = f"{cur}\n{part}" if cur else part
        else:
            if cur:
                chunks.append(cur)
            while len(part) > limit:
                chunks.append(part[:limit])
                part = part[limit:]
            cur = part
    if cur:
        chunks.append(cur)
    return chunks


def _google_translate(text: str, src: str, dst: str) -> tuple[str, str]:
    out_parts: list[str] = []
    detected = src
    for chunk in _split_chunks(text):
        r = httpx.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": src, "tl": dst, "dt": "t", "q": chunk},
            timeout=10,
            headers=HEADERS,
        )
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list) and data and isinstance(data[0], list):
            out_parts.append("".join(str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0]))
        if isinstance(data, list) and len(data) > 2 and isinstance(data[2], str):
            detected = data[2]
    translated = "".join(out_parts).strip()
    if not translated:
        raise ValueError("Boş çeviri")
    return translated, detected


def _mymemory_translate(text: str, src: str, dst: str) -> str:
    pair = f"{'en' if src == 'auto' else src}|{dst}"
    r = httpx.get(
        "https://api.mymemory.translated.net/get",
        params={"q": text[:500], "langpair": pair},
        timeout=10,
        headers=HEADERS,
    )
    r.raise_for_status()
    txt = str((r.json().get("responseData") or {}).get("translatedText") or "").strip()
    if not txt:
        raise ValueError("MyMemory boş")
    return txt


def _tdk_lookup(word: str) -> str:
    r = httpx.get("https://sozluk.gov.tr/gts", params={"ara": word}, timeout=10, headers=HEADERS)
    r.raise_for_status()
    data = r.json()
    if isinstance(data, dict) and data.get("error"):
        return f"TDK sözlükte '{word}' bulunamadı."
    if not isinstance(data, list) or not data:
        return f"TDK sözlükte '{word}' için sonuç yok."
    entry = data[0]
    madde = entry.get("madde", word)
    lisan = entry.get("lisan") or ""
    header = f"TDK — {madde}" + (f" ({lisan})" if lisan else "")
    lines = [header + ":"]
    for idx, m in enumerate((entry.get("anlamlarListe") or [])[:6], 1):
        oz = "/".join(o.get("tam_adi", "") for o in (m.get("ozelliklerListe") or []) if o.get("tam_adi"))
        tag = f"[{oz}] " if oz else ""
        lines.append(f"{idx}. {tag}{m.get('anlam', '')}")
        ornekler = m.get("orneklerListe") or []
        if ornekler:
            orn = ornekler[0].get("ornek", "")
            if orn:
                lines.append(f"   Örnek: \"{orn}\"")
    atasozu = [a.get("madde") for a in (entry.get("atasozu") or [])[:3] if a.get("madde")]
    if atasozu:
        lines.append("Deyim/Atasözü: " + ", ".join(atasozu))
    return "\n".join(lines)


def _en_dict(word: str) -> str:
    r = httpx.get(f"https://api.dictionaryapi.dev/api/v2/entries/en/{quote(word)}", timeout=10, headers=HEADERS)
    if r.status_code == 404:
        return f"İngilizce sözlükte '{word}' bulunamadı."
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list) or not data:
        return f"İngilizce sözlükte '{word}' için sonuç yok."
    entry = data[0]
    phon = entry.get("phonetic") or ""
    lines = [f"Sözlük — {entry.get('word', word)}" + (f" {phon}" if phon else "") + ":"]
    syns: list[str] = []
    for meaning in (entry.get("meanings") or [])[:4]:
        pos = meaning.get("partOfSpeech", "")
        syns.extend(meaning.get("synonyms") or [])
        for d in (meaning.get("definitions") or [])[:2]:
            lines.append(f"- [{pos}] {d.get('definition', '')}")
            if d.get("example"):
                lines.append(f"  Ex: \"{d['example']}\"")
    if syns:
        lines.append("Eş anlamlılar: " + ", ".join(dict.fromkeys(syns[:6])))
    return "\n".join(lines)


def _detect_heuristic(text: str) -> str:
    if any(ch in text for ch in "çğıöşüÇĞİÖŞÜ"):
        return "tr"
    if any("\u0600" <= ch <= "\u06ff" for ch in text):
        return "ar"
    if any("\u0400" <= ch <= "\u04ff" for ch in text):
        return "ru"
    if any("\u3040" <= ch <= "\u30ff" for ch in text):
        return "ja"
    return "en"


def run(text: str, action: str = "translate", target: str = "tr", source: str = "auto") -> str:
    q = (text or "").strip()
    if not q:
        return "HATA: Metin veya kelime boş olamaz."
    act = (action or "translate").strip().lower()
    src = _norm_lang(source, "auto")
    dst = _norm_lang(target, "tr")

    if act == "tdk":
        try:
            return _tdk_lookup(q)
        except Exception as exc:
            return f"HATA: TDK sözlüğüne ulaşılamadı ({type(exc).__name__})."

    if act == "english_dict":
        try:
            return _en_dict(q)
        except Exception as exc:
            return f"HATA: İngilizce sözlüğe ulaşılamadı ({type(exc).__name__})."

    if act == "detect":
        try:
            _, det = _google_translate(q[:200], "auto", "en")
            label = LANG_NAMES.get(det, det)
            return f"Algılanan dil: {label} ({det})"
        except Exception:
            det = _detect_heuristic(q)
            return f"Algılanan dil (tahmini): {LANG_NAMES.get(det, det)} ({det})"

    if act == "translate":
        try:
            out, det = _google_translate(q, src, dst)
            src_lbl = LANG_NAMES.get(det, det)
            dst_lbl = LANG_NAMES.get(dst, dst)
            return f"[{src_lbl} -> {dst_lbl}]\n{out}"
        except Exception:
            try:
                out = _mymemory_translate(q, src, dst)
                return f"[Çeviri -> {LANG_NAMES.get(dst, dst)}]\n{out}"
            except Exception as exc:
                return f"HATA: Çeviri yapılamadı ({type(exc).__name__})."

    return "HATA: Geçersiz action. Değerler: translate, tdk, english_dict, detect."

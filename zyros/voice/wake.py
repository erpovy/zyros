"""Uyandırma kelimesi ve evet/hayır algılama (saf metin işlemleri, test edilebilir)."""
from __future__ import annotations

import difflib
import re

_TR_MAP = str.maketrans("çğıöşüâîû", "cgiosuaiu")
_WAKE_PREFIXES = {"hey", "ey", "alo", "selam", "merhaba", "ya", "ee", "sey", "tamam", "peki"}
YES = {"evet", "onayla", "onayliyorum", "onaylıyorum", "tamam", "olur", "yap", "devam", "eminim", "kabul"}
NO = {"hayir", "hayır", "iptal", "vazgec", "vazgeç", "dur", "yapma", "istemiyorum", "olmaz"}


def normalize(text: str) -> str:
    text = text.replace("İ", "i").replace("I", "ı").lower().translate(_TR_MAP)
    return re.sub(r"[^a-z0-9 ]+", " ", text).strip()


def split_wake(text: str, wake_words: tuple[str, ...], threshold: float = 0.80) -> tuple[bool, str]:
    """Cümle başında uyandırma kelimesi içeriyorsa (True, kalan komut) döndürür.

    Yalnız ilk sözcük veya hitap ön eki ('hey zyros ...') ardından ikinci sözcük denetlenir;
    sıradan sohbet kelimelerinin yanlış tetiklememesi için 0.80 benzerlik eşiği kullanılır.
    """
    original_words = text.split()
    words = [normalize(w) for w in original_words]
    wakes = [normalize(w) for w in wake_words]
    limit = 2 if len(words) > 1 and words[0] in _WAKE_PREFIXES else 1
    for i, word in enumerate(words[:limit]):
        if not word:
            continue
        base = re.sub(r"(cigim|cim|ya|ye|yi|a|e)$", "", word) or word  # "zyros'a", "zyroscum"
        if any(difflib.SequenceMatcher(None, cand, wake).ratio() >= threshold
               for cand in (word, base) for wake in wakes):
            rest = " ".join(original_words[i + 1:]).strip(" ,.!?")
            return True, rest
    return False, ""


def is_yes(text: str) -> bool | None:
    """Evet -> True, hayır -> False, belirsiz -> None."""
    words = set(normalize(text).split())
    yes = bool(words & {normalize(w) for w in YES})
    no = bool(words & {normalize(w) for w in NO})
    if yes and not no:
        return True
    if no:
        return False
    return None

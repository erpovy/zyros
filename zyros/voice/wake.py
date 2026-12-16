"""Uyandırma kelimesi ve evet/hayır algılama (saf metin işlemleri, test edilebilir)."""
from __future__ import annotations

import difflib
import re
import unicodedata

_TR_MAP = str.maketrans("çğıöşüâîû", "cgiosuaiu")
_WAKE_PREFIXES = {
    "hey", "ey", "alo", "selam", "merhaba", "ya", "ee", "sey", "tamam", "peki",
    "evet", "bak", "dinle", "efendim", "dostum", "kral", "lutfen", "bi", "bir", "hadi", "simdi",
}
YES = {"evet", "onayla", "onayliyorum", "onaylıyorum", "tamam", "olur", "yap", "devam", "eminim", "kabul"}
NO = {"hayir", "hayır", "iptal", "vazgec", "vazgeç", "dur", "yapma", "istemiyorum", "olmaz"}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = text.replace("İ", "i").replace("I", "ı").lower().translate(_TR_MAP)
    return re.sub(r"[^a-z0-9 ]+", " ", text).strip()


def split_wake(text: str, wake_words: tuple[str, ...], threshold: float = 0.80) -> tuple[bool, str]:
    """Cümle başında uyandırma kelimesi içeriyorsa (True, kalan komut) döndürür.

    Başta hitap ön ekleri varsa ('hey efendim zyros ...') en fazla 2 ön ek atlanır;
    Türkçe ekler, kesme işaretli ekler ('Zyros'tan') ve ikiye bölünen heceler ('Zay ros') de yakalanır.
    """
    original_words = text.strip(" …–—.,!?").split()
    words = [normalize(w) for w in original_words]
    wakes = sorted({" ".join(normalize(w).split()) for w in wake_words if normalize(w)},
                   key=len, reverse=True)
    prefixes = 0
    while prefixes < 2 and prefixes + 1 < len(words) and words[prefixes] in _WAKE_PREFIXES:
        prefixes += 1
    limit = min(len(words), prefixes + 1)

    for i in range(limit):
        raw_tok = original_words[i]
        word = words[i]
        if not word:
            continue
        for wake in wakes:
            size = len(wake.split())
            end = i + size
            if end > len(words):
                continue
            pieces = re.split(r"[,:;!?，：]+", original_words[end - 1], maxsplit=1)
            last, attached = pieces[0], pieces[1] if len(pieces) > 1 else ""
            if " ".join(words[i:end-1] + [normalize(last)]) == wake:
                return True, " ".join([attached, *original_words[end:]]).strip(" ,.!?:;")
        cands = [word]
        if "'" in raw_tok or "’" in raw_tok:
            stem = normalize(re.split(r"['’]", raw_tok, maxsplit=1)[0])
            if stem:
                cands.append(stem)
        stem_for_suffix = cands[-1]
        if len(stem_for_suffix) >= 5:
            stripped = re.sub(r"(cigim|cim|cum|ya|ye|yi|yu|tan|ten|dan|den|un|la|le|a|e)$", "", stem_for_suffix)
            if stripped:
                cands.append(stripped)
        if any(difflib.SequenceMatcher(None, cand, wake).ratio() >= threshold
               for cand in cands for wake in wakes if " " not in wake):
            rest = " ".join(original_words[i + 1:]).strip(" ,.!?:;")
            return True, rest

        if i + 1 < len(words):
            w1, w2 = words[i], words[i + 1]
            if 1 <= len(w1) <= 5 and 1 <= len(w2) <= 5 and " " not in w1 and " " not in w2:
                joined = w1 + w2
                if any(difflib.SequenceMatcher(None, joined, wake).ratio() >= max(threshold, 0.85) for wake in wakes if " " not in wake):
                    rest = " ".join(original_words[i + 2:]).strip(" ,.!?:;")
                    return True, rest
    return False, ""


def is_yes(text: str) -> bool | None:
    """Evet -> True, hayır -> False, belirsiz -> None."""
    phrase = " ".join(normalize(text).split())
    if phrase in ("no", "cancel", "stop", "do not", "no thanks"):
        return False
    if phrase in ("yes", "yes please", "confirm"):
        return True
    if {"yes", "no", "not", "cancel", "stop"} & set(phrase.split()):
        return None
    words = set(phrase.split())
    yes = bool(words & {normalize(w) for w in YES})
    no = bool(words & {normalize(w) for w in NO})
    if no or words & {"degil", "etme", "onaylamiyorum", "hayir", "vazgectim", "bekle"}:
        return False
    if yes and words <= YES | {"lutfen", "et", "ediyorum", "devam", "bunu"}:
        return True
    return None

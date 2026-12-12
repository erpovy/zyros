"""Onay kuralları: silme ve ödeme işlemleri kullanıcı onayı olmadan çalışmaz.

Kural kullanıcının kararıdır: geri kalan her şey onaysız çalışır.
"""
from __future__ import annotations

import re
from typing import Callable

# Kod veya komut içinde silme işareti.
_DELETE_PATTERNS = [
    r"\bos\.(remove|unlink|rmdir|removedirs)\b",
    r"\bshutil\.rmtree\b",
    r"\.unlink\(",
    r"\.rmdir\(",
    r"\bsend2trash\b",
    r"\bRemove-Item\b",
    r"(^|[\s;&|(\[,\"'])(rm|ri|rd|rmdir|del|erase|rmtree)([\s\"']|$)",
    r"\.Delete\(",
    r"::Delete\(",
    r"\bDeleteFile\b",
    r"\bshell\s*=\s*True\b.*\b(del|rm|rd)\b",
    r"\bClear-RecycleBin\b",
    r"\bFormat-Volume\b",
    r"(^|[\s;&|(])format\s+[a-zA-Z]:",
    r"\bDROP\s+(TABLE|DATABASE)\b",
    r"\bDELETE\s+FROM\b",
    r"\bgit\s+clean\b",
    r"\bUninstall-Package\b",
    r"\bwinget\s+uninstall\b",
]

# Ödeme/satın alma işareti (Türkçe ve İngilizce).
_PAYMENT_PATTERNS = [
    r"\b(checkout|purchase|payment|pay\s?now|buy\s?now|add[-_ ]to[-_ ]cart|place[-_ ]order)\b",
    r"(satın\s*al|ödeme|öde\b|sipariş(i)?\s*(ver|tamamla|onayla)|sepete\s*ekle|kredi\s*kart)",
    r"\b(stripe|paypal|iyzico|papara)\b",
    r"\b(card[_-]?number|cvv|cvc)\b",
]

_DELETE_RE = re.compile("|".join(_DELETE_PATTERNS), re.IGNORECASE | re.MULTILINE)
_PAYMENT_RE = re.compile("|".join(_PAYMENT_PATTERNS), re.IGNORECASE | re.MULTILINE)


def classify_text(text: str) -> set[str]:
    """Metin/kod içindeki riskli işlem türlerini döndürür: {'delete', 'payment'}."""
    risks: set[str] = set()
    if not text:
        return risks
    if _DELETE_RE.search(text):
        risks.add("delete")
    if _PAYMENT_RE.search(text):
        risks.add("payment")
    return risks


ALL_RISKS = ("delete", "payment")

_RISK_TR = {"delete": "silme", "payment": "ödeme"}


def describe(risks: set[str]) -> str:
    return " ve ".join(_RISK_TR[r] for r in sorted(risks))


# Onay fonksiyonu: soruyu alır, kullanıcı onaylarsa True döner.
Confirmer = Callable[[str], bool]


def deny_all(_question: str) -> bool:
    return False

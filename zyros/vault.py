"""API anahtarlarını Windows Kimlik Bilgisi Yöneticisi'nde saklar (.env'e yazılmaz).

Ortam değişkeni varsa o önceliklidir. Anahtar değerleri asla loglanmaz.
"""
from __future__ import annotations

import os

import keyring

SERVICE = "Zyros"


def get(name: str) -> str:
    return (os.environ.get(name) or keyring.get_password(SERVICE, name) or "").strip()


def put(name: str, value: str) -> None:
    keyring.set_password(SERVICE, name, value.strip())

"""Gemini beyni: Google'ın OpenAI uyumlu uç noktası üzerinden Gemini 4 Hydrogen.

Ücretsiz katmanda çalışır (hız sınırlı; ücretsiz katman istemleri Google tarafından
ürün geliştirmede kullanılabilir). Anahtar HUD'dan girilip Windows Kimlik Bilgisi
Yöneticisi'nde saklanır (bkz. zyros.vault); GEMINI_API_KEY ortam değişkeni de olur.
"""
from __future__ import annotations

from typing import Any

import httpx

from zyros import vault
from zyros.brain.base import Brain
from zyros.brain.local import LocalBrain
from zyros.config import settings

KEY_NAME = "GEMINI_API_KEY"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"


def has_key() -> bool:
    return bool(vault.get(KEY_NAME))


class GeminiBrain(LocalBrain):
    label = "Gemini (bulut)"
    compact_catalog = False

    def __init__(self, registry, facts, confirm) -> None:
        if not has_key():
            raise RuntimeError("Gemini anahtarı yok. Ayarlar panelinden ücretsiz anahtarını gir.")
        # Yerel sunucu başlatılmaz; LocalBrain.__init__ atlanır.
        Brain.__init__(self, registry, facts, confirm)
        self.process = None
        self.messages = []
        self.model = settings.gemini_model
        self.label = f"Gemini ({settings.gemini_model})"

    @property
    def endpoint(self) -> str:
        return GEMINI_URL

    def _extra_body(self) -> dict[str, Any]:
        return {}

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {vault.get(KEY_NAME)}"}

    def vision_error_message(self) -> str:
        return f"{self.label} görüntüyü işleyemedi."

    def error_message(self, exc: httpx.HTTPError) -> str:
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        if status == 429:
            return "Gemini ücretsiz kullanım sınırına ulaştım. Biraz sonra tekrar dene."
        if status in (401, 403):
            return "Gemini anahtarı geçersiz görünüyor."
        if status is not None:
            return f"Gemini isteği reddetti (HTTP {status})."
        return "Gemini'ye bağlanamadım. İnternet bağlantısını kontrol et."

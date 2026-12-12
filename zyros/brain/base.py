"""Beyin arayüzü: metin alır, araçları kullanır, sesli okunacak yanıt döndürür."""
from __future__ import annotations

from typing import Any, Callable

from zyros import safety
from zyros.tools.registry import Registry

EventSink = Callable[[str, dict[str, Any]], None]


def image_media_type(image_b64: str) -> str:
    """Base64 başlığından görüntü MIME türünü belirler (JPEG veya PNG)."""
    return "image/jpeg" if image_b64.startswith("/9j/") else "image/png"


class Brain:
    label = "?"

    def __init__(self, registry: Registry, facts: Callable[[], str], confirm: safety.Confirmer) -> None:
        self.registry = registry
        self.facts = facts
        self.confirm = confirm

    def respond(self, text: str, emit: EventSink) -> str:
        raise NotImplementedError

    def see(self, prompt: str, image_b64: str) -> str:
        """Bir PNG görüntüsü (base64) hakkında soruyu yanıtlar."""
        raise RuntimeError(f"{self.label} beyni ekranı göremiyor; Ayarlar'dan Gemini'yi veya görüntü destekli yerel modeli seç.")

    def reset(self) -> None:
        """Yeni konuşma başlatır."""

"""Beyin arayüzü: metin alır, araçları kullanır, sesli okunacak yanıt döndürür."""
from __future__ import annotations

import json
from typing import Any, Callable

from zyros import safety
from zyros.tools.registry import Registry

EventSink = Callable[[str, dict[str, Any]], None]

LOOP_WARNING = (
    "HATA: Bu araç çağrısı daha önce tekrarlandı ve ilerleme sağlamadı. "
    "Aynı aracı aynı şekilde tekrar çağırma; farklı bir araç/yöntem dene "
    "(ör. read_screen_text, list_screen_elements, open_url) veya durumu kullanıcıya kısaca bildir."
)
LOOP_ABORT_REPLY = "Aynı işlem tekrarlandığı için döngüyü durdurdum; farklı bir yöntem denememi ister misiniz?"


class ToolLoopGuard:
    """Tek bir yanıt turunda tekrarlayan veya sonuçsuz kalan araç döngülerini tespit eder."""

    def __init__(
        self,
        max_same_call: int = 3,
        max_same_error: int = 2,
        max_tool_errors: int = 3,
        max_blocked_steps: int = 2,
    ) -> None:
        self.max_same_call = max_same_call
        self.max_same_error = max_same_error
        self.max_tool_errors = max_tool_errors
        self.max_blocked_steps = max_blocked_steps
        self.counts: dict[str, int] = {}
        self.last_outputs: dict[str, str] = {}
        self.tool_errors: dict[str, int] = {}
        self.consecutive_blocked_steps = 0
        self.total_blocked_steps = 0

    @staticmethod
    def _sig(name: str, args: Any) -> str:
        return json.dumps({"name": name, "args": args}, sort_keys=True, ensure_ascii=False, default=str)

    def check(self, name: str, args: Any) -> str | None:
        sig = self._sig(name, args)
        count = self.counts.get(sig, 0)
        prev_out = self.last_outputs.get(sig, "")
        if count >= self.max_same_error and prev_out.startswith("HATA"):
            return LOOP_WARNING
        if self.tool_errors.get(name, 0) >= self.max_tool_errors:
            return LOOP_WARNING
        if count >= self.max_same_call:
            return LOOP_WARNING
        return None

    def record(self, name: str, args: Any, output: str) -> None:
        sig = self._sig(name, args)
        self.counts[sig] = self.counts.get(sig, 0) + 1
        self.last_outputs[sig] = output
        if output.startswith("HATA"):
            self.tool_errors[name] = self.tool_errors.get(name, 0) + 1

    def end_step(self, had_block: bool, executed_any: bool) -> bool:
        if had_block and not executed_any:
            self.consecutive_blocked_steps += 1
            self.total_blocked_steps += 1
        elif had_block:
            self.total_blocked_steps += 1
            self.consecutive_blocked_steps = 0
        else:
            self.consecutive_blocked_steps = 0
        return (
            self.consecutive_blocked_steps >= self.max_blocked_steps
            or self.total_blocked_steps >= self.max_blocked_steps * 2
        )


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

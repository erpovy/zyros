"""Claude beyni: Anthropic Messages API ile elle yazılmış araç döngüsü.

Elle döngü kullanılır çünkü silme/ödeme araçları çalışmadan önce kullanıcı onayı gerekir.
"""
from __future__ import annotations

import logging
from typing import Any, Callable

import anthropic

from zyros.brain.base import LOOP_ABORT_REPLY, Brain, EventSink, ToolLoopGuard, image_media_type
from zyros.brain.prompt import stamp, system_prompt
from zyros.config import settings
from zyros.tools.registry import Registry

log = logging.getLogger(__name__)
MAX_HISTORY_MESSAGES = 120


class ClaudeBrain(Brain):
    label = "Claude"

    def __init__(self, registry: Registry, facts: Callable[[], str], confirm) -> None:
        super().__init__(registry, facts, confirm)
        self.client = anthropic.Anthropic()
        self.messages: list[dict[str, Any]] = []

    def reset(self) -> None:
        self.messages = []

    def see(self, prompt: str, image_b64: str) -> str:
        try:
            response = self.client.beta.messages.create(
                model=settings.claude_model,
                max_tokens=1024,
                messages=[{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": image_media_type(image_b64), "data": image_b64}},
                    {"type": "text", "text": prompt},
                ]}],
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.APIError as exc:
            log.error("Claude görüntü hatası: %s", exc)
            raise RuntimeError(f"Claude görüntüyü işleyemedi: {type(exc).__name__}.") from exc
        return "".join(b.text for b in response.content if b.type == "text").strip()

    def _tools(self) -> list[dict[str, Any]]:
        return [{"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in self.registry.all()]

    def _call(self) -> Any:
        return self.client.beta.messages.create(
            model=settings.claude_model,
            max_tokens=16000,
            system=system_prompt(self.facts()),
            tools=self._tools(),
            messages=self.messages,
            thinking={"type": "adaptive"},
            output_config={"effort": settings.claude_effort},
            cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    def respond(self, text: str, emit: EventSink) -> str:
        # Yalnızca konuşma sınırında budanır: geçmiş tur içinde değiştirilmez.
        if len(self.messages) > MAX_HISTORY_MESSAGES:
            self.reset()
        self.messages.append({"role": "user", "content": stamp(text)})
        guard = ToolLoopGuard()
        for _ in range(settings.max_tool_steps):
            try:
                response = self._call()
            except anthropic.AuthenticationError:
                self.reset()  # yarım tur geçmişi bozmasın
                return "Claude kimlik doğrulaması başarısız. API anahtarını kontrol et."
            except anthropic.RateLimitError:
                self.reset()  # yarım tur geçmişi bozmasın
                return "Claude şu an hız sınırında, biraz sonra tekrar dene."
            except anthropic.APIConnectionError:
                self.reset()  # yarım tur geçmişi bozmasın
                return "Claude sunucusuna bağlanamadım. İnternet bağlantını kontrol et."
            except anthropic.APIStatusError as exc:
                self.reset()  # yarım tur geçmişi bozmasın
                log.error("Claude API hatası: %s", exc)
                return f"Claude hata verdi: {exc.status_code}."
            self.messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                return "Bu isteği yerine getiremiyorum."
            if response.stop_reason == "pause_turn":
                continue
            calls = [b for b in response.content if b.type == "tool_use"]
            if not calls:
                return "".join(b.text for b in response.content if b.type == "text").strip() or "Tamam."
            results = []
            had_block = False
            executed_any = False
            for call in calls:
                emit("tool", {"name": call.name, "args": call.input})
                blocked = guard.check(call.name, call.input)
                if blocked is not None:
                    had_block = True
                    output = blocked
                    log.warning("Araç tekrar döngüsü engellendi: %s", call.name)
                else:
                    executed_any = True
                    output = self.registry.execute(call.name, call.input, self.confirm)
                    guard.record(call.name, call.input, output)
                emit("tool_result", {"name": call.name, "result": output[:1200]})
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": output,
                                "is_error": output.startswith("HATA")})
            self.messages.append({"role": "user", "content": results})
            if guard.end_step(had_block, executed_any):
                self.messages.append({"role": "assistant", "content": [{"type": "text", "text": LOOP_ABORT_REPLY}]})
                return LOOP_ABORT_REPLY
        self.reset()  # son mesaj araç sonucu; yeni tur temiz başlasın
        return "Adım sınırına ulaştım; görev yarım kalmış olabilir."

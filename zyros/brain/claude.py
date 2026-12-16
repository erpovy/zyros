"""Claude beyni: Anthropic Messages API ile elle yazılmış araç döngüsü.

Elle döngü kullanılır çünkü silme/ödeme araçları çalışmadan önce kullanıcı onayı gerekir.
"""
from __future__ import annotations

import logging
from typing import Any, Callable

import anthropic

from zyros.brain.base import (
    LOOP_ABORT_REPLY,
    TASK_CANCELLED_REPLY,
    Brain,
    EventSink,
    FailedReply,
    TaskCancelled,
    ToolLoopGuard,
    build_seed_messages,
    compact_messages,
    image_media_type,
)
from zyros.brain.prompt import stamp
from zyros.config import settings
from zyros.tools.registry import Registry

log = logging.getLogger(__name__)
MAX_HISTORY_MESSAGES = 120
KEEP_RECENT_MESSAGES = 40


class ClaudeBrain(Brain):
    label = "Claude"

    def __init__(self, registry: Registry, facts: Callable[[], str], confirm) -> None:
        super().__init__(registry, facts, confirm)
        self.client = anthropic.Anthropic()
        self.messages: list[dict[str, Any]] = []

    def reset(self) -> None:
        self.messages = []

    def seed_history(self, rows: list[tuple[str, str, str]]) -> None:
        self.messages = build_seed_messages(rows)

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
        self._count_usage(getattr(response, "usage", None), [prompt, image_b64], response.content)
        return "".join(b.text for b in response.content if b.type == "text").strip()

    def _tools(self) -> list[dict[str, Any]]:
        return [{"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in self.registry.all()]

    def _call(self) -> Any:
        return self.client.beta.messages.create(
            model=settings.claude_model,
            max_tokens=16000,
            system=self._system_prompt(),
            tools=self._tools(),
            messages=self.messages,
            thinking={"type": "adaptive"},
            output_config={"effort": settings.claude_effort},
            cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    def _stream_call(
        self,
        on_delta: Callable[[str], None],
        on_thinking: Callable[[str], None] | None = None,
    ) -> Any:
        try:
            with self.client.beta.messages.stream(
                model=settings.claude_model,
                max_tokens=16000,
                system=self._system_prompt(),
                tools=self._tools(),
                messages=self.messages,
                thinking={"type": "adaptive"},
                output_config={"effort": settings.claude_effort},
                cache_control={"type": "ephemeral"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                self._active_stream = stream
                for event in stream:
                    if self.is_cancelled():
                        raise TaskCancelled()
                    if getattr(event, "type", "") == "content_block_delta":
                        delta = getattr(event, "delta", None)
                        dtype = getattr(delta, "type", "")
                        if dtype == "thinking_delta":
                            piece = getattr(delta, "thinking", "")
                            if piece and on_thinking:
                                on_thinking(piece)
                        elif dtype == "text_delta":
                            piece = getattr(delta, "text", "")
                            if piece:
                                on_delta(piece)
                if self.is_cancelled():
                    raise TaskCancelled()
                return stream.get_final_message()
        except TaskCancelled:
            raise
        except Exception:
            if self.is_cancelled():
                raise TaskCancelled()
            raise
        finally:
            self._active_stream = None

    def respond(self, text: str, emit: EventSink, images: list[str] | None = None) -> str:
        self.clear_cancel()
        # Yalnızca konuşma sınırında özetlenip sıkıştırılır: geçmiş tur içinde değiştirilmez.
        if len(self.messages) > MAX_HISTORY_MESSAGES:
            self.messages = compact_messages(self.messages, MAX_HISTORY_MESSAGES, KEEP_RECENT_MESSAGES)
        turn_start = len(self.messages)
        if images:
            content: Any = [
                *[
                    {"type": "image", "source": {"type": "base64", "media_type": image_media_type(b64), "data": b64}}
                    for b64 in images
                ],
                {"type": "text", "text": stamp(text)},
            ]
            self.messages.append({"role": "user", "content": content})
        else:
            self.messages.append({"role": "user", "content": stamp(text)})
        guard = ToolLoopGuard()
        can_stream = (
            "_call" not in self.__dict__
            and type(self)._call is ClaudeBrain._call
            and hasattr(getattr(getattr(self.client, "beta", None), "messages", None), "stream")
        )
        try:
            for _ in range(settings.max_tool_steps):
                if self.is_cancelled():
                    raise TaskCancelled()
                try:
                    check = getattr(self, "limit_check", None)
                    if check and (reason := check()):
                        return "HATA: " + reason
                    response = (self._stream_call(
                        lambda chunk: emit("reply_delta", {"text": chunk}),
                        on_thinking=lambda chunk: emit("thinking_delta", {"text": chunk}),
                    ) if can_stream else self._call())
                except TaskCancelled:
                    raise
                except anthropic.AuthenticationError:
                    self.reset()  # yarım tur geçmişi bozmasın
                    return FailedReply("Claude kimlik doğrulaması başarısız. API anahtarını kontrol et.")
                except anthropic.RateLimitError:
                    self.reset()  # yarım tur geçmişi bozmasın
                    return FailedReply("Claude şu an hız sınırında, biraz sonra tekrar dene.")
                except anthropic.APIConnectionError:
                    self.reset()  # yarım tur geçmişi bozmasın
                    return FailedReply("Claude sunucusuna bağlanamadım. İnternet bağlantını kontrol et.")
                except anthropic.APIStatusError as exc:
                    self.reset()  # yarım tur geçmişi bozmasın
                    log.error("Claude API hatası: %s", exc)
                    return FailedReply(f"Claude hata verdi: {exc.status_code}.")
                self._count_usage(getattr(response, "usage", None), self.messages, response.content)
                if self.is_cancelled():
                    raise TaskCancelled()
                self.messages.append({"role": "assistant", "content": response.content})

                if response.stop_reason == "refusal":
                    return FailedReply("Bu isteği yerine getiremiyorum.")
                if response.stop_reason == "pause_turn":
                    continue
                calls = [b for b in response.content if b.type == "tool_use"]
                if not calls:
                    return "".join(b.text for b in response.content if b.type == "text").strip() or "Tamam."
                results = []
                had_block = False
                executed_any = False
                for call in calls:
                    if self.is_cancelled():
                        raise TaskCancelled()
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
                    if self.is_cancelled():
                        raise TaskCancelled()
                self.messages.append({"role": "user", "content": results})
                if guard.end_step(had_block, executed_any):
                    self.messages.append({"role": "assistant", "content": [{"type": "text", "text": LOOP_ABORT_REPLY}]})
                    return FailedReply(LOOP_ABORT_REPLY)
            self.reset()  # son mesaj araç sonucu; yeni tur temiz başlasın
            return FailedReply("Adım sınırına ulaştım, görev yarım kalmış olabilir.")
        except TaskCancelled:
            del self.messages[turn_start:]
            return TASK_CANCELLED_REPLY

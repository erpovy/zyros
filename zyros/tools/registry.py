"""Araç kaydı: her araç bir JSON şeması ve bir Python fonksiyonudur."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Callable

from zyros import safety

log = logging.getLogger(__name__)

MAX_RESULT_CHARS = 12000


class TransientFailure(str):
    """Yalnızca açıkça izin verilen okuma araçlarının geçici istisnaları."""


class ReadResult(str):
    """Dosya veya sayfa metni, hata mesajıyla başlayabilir."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    func: Callable[..., Any]
    # Her çağrıda onay gerektiren sabit riskler.
    risks: frozenset[str] = frozenset()
    # True ise argümanlar silme/ödeme işaretleri için taranır.
    scan_args: bool = False
    # Argümana bağlı ek riskler (ör. var olan dosyanın üzerine yazma).
    dynamic_risks: Callable[[dict[str, Any]], set[str]] | None = None
    # True ise araç fare/klavye/pencere odağını kullanır; çalışırken kullanıcı girdisi kilitlenir.
    uses_input: bool = False
    # True ise sistem, dosya, ayar veya uygulama durumunu değiştirir ("Önce Planla" modunda onay bekler).
    mutating: bool = False
    permission_key: str = ""
    read_errors: tuple[type[Exception], ...] = ()


def schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required}


def flatten_values(value: Any) -> str:
    """Argüman değerlerini ham metin olarak birleştirir (JSON kaçışı regex'i bozmasın)."""
    if isinstance(value, dict):
        return "\n".join(flatten_values(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return "\n".join(flatten_values(v) for v in value)
    return "" if value is None else str(value)


class Registry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        # uses_input araçlarından hemen önce çağrılır (ör. girdi kilidi).
        self.on_input: Callable[[], None] | None = None
        # Çalışma modu politikası denetimi (engel metni veya None).
        self.policy_check: Callable[[Tool, dict[str, Any]], str | None] | None = None
        self.before_tool: Callable | None = None
        self.after_tool: Callable | None = None
        self.cancelled: Callable[[], bool] | None = None

    def add(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def remove(self, name: str) -> bool:
        return self._tools.pop(name, None) is not None

    def remove_prefix(self, prefix: str) -> int:
        keys = [k for k in self._tools if k.startswith(prefix)]
        for k in keys:
            self._tools.pop(k, None)
        return len(keys)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def risks_for(self, tool: Tool, args: dict[str, Any]) -> set[str]:
        risks = set(tool.risks)
        if tool.scan_args:
            risks |= safety.classify_text(flatten_values(args))
        if tool.dynamic_risks:
            try:
                risks |= tool.dynamic_risks(args)
            except Exception:  # risk ölçülemezse güvenli taraf: onay iste
                log.exception("Risk denetimi hatası: %s", tool.name)
                risks |= set(safety.ALL_RISKS)
        return risks

    def execute(self, name: str, args: dict[str, Any], confirm: safety.Confirmer) -> str:
        tool = self._tools.get(name)
        if tool is None:
            return f"HATA: '{name}' adında araç yok."
        if not isinstance(args, dict):
            return "HATA: araç argümanları bir JSON nesnesi olmalı."
        missing = [k for k in tool.parameters.get("required", []) if k not in args]
        if missing:
            return f"HATA: eksik argüman: {', '.join(missing)}"
        if self.policy_check:
            blocked = self.policy_check(tool, args)
            if blocked is not None:
                return blocked
        risks = self.risks_for(tool, args)
        if risks:
            question = _confirmation_question(tool, args, risks)
            if not confirm(question):
                return f"Kullanıcı {safety.describe(risks)} işlemini ONAYLAMADI. İşlem yapılmadı."
        if self.cancelled and self.cancelled():
            return "HATA: Görev durduruldu."
        if tool.uses_input and self.on_input:
            self.on_input()
        token = self.before_tool(name, args) if self.before_tool else None
        try:
            result = tool.func(**args)
            text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
            if tool.read_errors:
                text = ReadResult(text)
        except Exception as exc:  # araç hatası modele geri bildirilir, döngü durmaz
            log.exception("Araç hatası: %s", name)
            text = f"HATA ({type(exc).__name__}): {exc}"
            if isinstance(exc, tool.read_errors) and not (tool.mutating or tool.uses_input or risks):
                text = TransientFailure(text)
        if self.after_tool:
            try:
                self.after_tool(name, args, text, token)
            except Exception:
                log.exception("Araç sonucu kaydedilemedi: %s", name)
        if len(text) > MAX_RESULT_CHARS:
            clipped = text[:MAX_RESULT_CHARS] + f"\n...[{len(text) - MAX_RESULT_CHARS} karakter kesildi]"
            text = type(text)(clipped) if isinstance(text, (ReadResult, TransientFailure)) else clipped
        return text


def _confirmation_question(tool: Tool, args: dict[str, Any], risks: set[str]) -> str:
    detail = json.dumps(args, ensure_ascii=False)
    if len(detail) > 300:
        detail = detail[:300] + "..."
    from zyros.language import ENGLISH
    if ENGLISH:
        labels = {"delete": "deletion", "payment": "payment"}
        summary = " and ".join(labels.get(r, r) for r in sorted(risks))
        return f"This action involves {summary}. Approve {tool.name} {detail}?"
    return f"Bu işlem {safety.describe(risks)} içeriyor: {tool.name} {detail}. Onaylıyor musun?"

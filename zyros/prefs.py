"""HUD'da yapılan seçimler (beyin, yerel model) için küçük JSON deposu: data/prefs.json."""
from __future__ import annotations

import json
from typing import Any

from zyros.config import settings

PATH = settings.data_dir / "prefs.json"


def load() -> dict[str, Any]:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(**values: Any) -> None:
    PATH.write_text(json.dumps({**load(), **values}, ensure_ascii=False, indent=1), encoding="utf-8")

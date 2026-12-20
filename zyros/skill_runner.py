"""Bir yeteneği ayrı süreçte çalıştırır: python skill_runner.py <skill.py> <json-args>.

Sonucu stdout'a tek satır JSON olarak yazar: {"ok": bool, "result"|"error": str}.
"""
import importlib.util
import json
import sys
import traceback
from pathlib import Path

MARKER = "__ZYROS_RESULT__"


def main() -> None:
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if not getattr(sys, "frozen", False):
        # -I excludes the source tree. Use only the runner's own package root.
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    path, raw_args = sys.argv[1], sys.argv[2]
    try:
        spec = importlib.util.spec_from_file_location("zyros_skill", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        result = module.run(**json.loads(raw_args))
        payload = {"ok": True, "result": result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)}
    except BaseException:  # yetenek hatası çağırana metin olarak döner
        payload = {"ok": False, "error": traceback.format_exc(limit=6)}
    sys.stdout.write("\n" + MARKER + json.dumps(payload, ensure_ascii=True) + "\n")


if __name__ == "__main__":
    main()

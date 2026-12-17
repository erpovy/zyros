"""Masaüstü hedefleri, yetenekler ve MCP sunucuları için kullanıcı tercihleri."""
from __future__ import annotations

import json
import threading
from pathlib import Path

from zyros.tools.registry import Tool

READ_ACTIONS = {
    "skill_excel_islem": {"analyze", "audit"},
    "skill_word_belge": set(),
    "skill_eposta_asistan": {"inbox"},
    "skill_toplanti_asistan": {"transcribe", "tasks"},
    "skill_github_proje": {"status"},
    "skill_kod_incele": {"analyze", "explain"},
    "skill_tarayici_asistan": {"tabs", "research", "wait", "extract", "links", "table"},
    "skill_akilli_yedek": {"preview", "list", "verify"},
    "skill_medya_donustur": set(),
    "skill_ag_tanilama": {"status", "quality"},
    "skill_akilli_ev": {"status"},
    "skill_kopya_dosya": {"preview"},
    "skill_ekran_ceviri": {"read", "translate"},
    "skill_oyun_modu": {"status"},
    "skill_model_3d": {"analyze", "status"},
}

ASK_ACTIONS = {
    "skill_eposta_asistan": {"inbox"},
    "skill_toplanti_asistan": {"record"},
    "skill_github_proje": {"commit", "push", "release"},
    "skill_tarayici_asistan": {"fill"},
    "skill_akilli_ev": {"on", "off"},
    "skill_kopya_dosya": {"clean", "restore"},
    "skill_akilli_yedek": {"restore"},
    "skill_oyun_modu": {"boost", "restore"},
    "skill_ekran_ceviri": {"translate"},
}
SCREEN = {"look_at_screen", "list_screen_elements", "read_screen_text", "screenshot", "locate_on_screen",
          "highlight_ui_target", "wait_for_element",
          "skill_ekran_kayit_ocr", "skill_ekran_ceviri"}


def _app_name(value):
    return Path(str(value).strip().strip('"')).name.casefold().removesuffix(".exe").strip()


def _target_app(hwnd):
    from zyros import vision
    import psutil
    if not hwnd:
        window = vision.target_window()
        hwnd = window._hWnd if window else None
    if hwnd:
        return _app_name(psutil.Process(vision._pid_of(vision._user32(), hwnd)).name())
    return ""


class Permissions:
    def __init__(self, folder):
        self.path = folder / "permissions.json"
        self.lock = threading.Lock()
        self.rules = {}
        if self.path.is_file():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(saved, dict) or any(v not in ("ask", "allow", "deny") for v in saved.values()):
                    raise ValueError("Geçersiz izin kaydı")
                self.rules = saved
            except (ValueError, OSError):
                # Bozuk bir izin dosyası erişim kısıtlarını sessizce kaldırmasın.
                self.rules = {"*": "ask"}

    def view(self, registry):
        tools = sorted(registry.all(), key=lambda t: t.name)
        return {"rules": self.rules.copy(), "tools": [
            {"name": t.name, "id": t.permission_key or t.name, "description": t.description[:100],
             "default": "ask" if t.permission_key else "allow"} for t in tools
        ]}

    def set(self, registry, key, mode):
        if key.startswith("app:"):
            app = _app_name(key[4:])
            if not app or len(app) > 100:
                raise ValueError("Bir uygulama adı yazın.")
            key = "app:" + app
        elif key not in {t.permission_key or t.name for t in registry.all()} and key not in self.rules:
            raise ValueError("Araç bulunamadı.")
        if mode not in ("ask", "deny", "allow", "default"):
            raise ValueError("Geçersiz izin.")
        with self.lock:
            updated = self.rules.copy()
            if mode == "default":
                updated.pop(key, None)
            else:
                updated[key] = mode
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(updated, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
            self.rules = updated
        return self.view(registry)

    def check(self, tool: Tool, args, confirm, hwnd=None):
        name = tool.name
        action = str(args.get("action") or "").lower().strip()
        required = action in ASK_ACTIONS.get(name, ())
        required |= name in ("manage_mcp", "manage_automations") and action not in ("", "list")
        rules = self.rules
        mode = rules.get(tool.permission_key or name, rules.get("*", "ask" if tool.permission_key else "allow"))
        if mode == "deny":
            return f"HATA: {name} için erişim kapalı."
        target = ""
        app_rules = any(k.startswith("app:") for k in rules)
        if name in ("open_app", "focus_window"):
            query = args.get("name" if name == "open_app" else "title", "")
            target = _app_name(query)
            direct = rules.get("app:" + target)
            if direct == "deny":
                return f"HATA: {target} için erişim kapalı."
            if direct == "ask":
                mode = "ask"
            if app_rules:
                # Kısmi bir pencere başlığı, gerçek işlem adına verilen izni atlamasın.
                from zyros.tools.system import _find_window_by_name
                try:
                    win = _find_window_by_name(str(query))
                    if win:
                        target = _target_app(win._hWnd)
                        if not target:
                            mode = "ask"
                except Exception:
                    mode = "ask"
        elif name == "skill_spotify_play":
            target = "spotify"
        elif (tool.uses_input or name in SCREEN) and app_rules:
            try:
                target = _target_app(hwnd)
            except Exception:
                target = ""
            if not target:
                mode = "ask"
        app_mode = rules.get("app:" + target, "allow")
        if app_mode == "deny":
            return f"HATA: {target} için erişim kapalı."
        if required or "ask" in (mode, app_mode):
            from zyros.language import ENGLISH
            fields = [name, action, target]
            if name == "manage_mcp":
                fields.extend(str(args.get(k, ""))[:120] for k in ("name", "command", "url"))
            elif name == "manage_automations":
                fields.append(str(args.get("name") or args.get("rule_id", ""))[:120])
                if action == "save":
                    fields.append(json.dumps({k: args.get(k) for k in ("trigger", "conditions", "steps")},
                                             ensure_ascii=False)[:650])
            elif name in ("run_python", "run_powershell"):
                fields.append(str(args.get("code") or args.get("command", ""))[:300])
            else:
                fields.extend(str(args[k])[:120] for k in (
                    "path", "destination", "entity_id", "repo", "seconds", "tag", "url", "selector", "pid"
                ) if k in args)
            if name == "skill_ekran_ceviri" and action == "translate":
                fields.append("The recognized text will be sent to Google Translate" if ENGLISH else "Okunan metin Google Translate'e gönderilecek")
            if name == "skill_toplanti_asistan" and action == "record":
                fields.append("Record microphone audio with participant consent" if ENGLISH else "Katılımcıların izniyle mikrofon kaydı")
            detail = " · ".join(filter(None, fields))
            if not confirm(f"Approve this action? {detail}" if ENGLISH else detail + " işlemini onaylıyor musun?"):
                return f"HATA: {name} için izin verilmedi."
        return None

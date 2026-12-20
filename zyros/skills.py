"""Kendini geliştirme: Zyros yapamadığı işler için Python yeteneği yazar, dener ve kaydeder.

Her yetenek skills/<ad>/ altında durur:
  skill.py   -> def run(**kwargs) -> str
  meta.json  -> açıklama, parametre şeması, riskler, sürüm
Yetenekler ayrı süreçte çalışır; Zyros'un çekirdek kodu asla değiştirilmez.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

from zyros import safety
from zyros.config import BUNDLE_DIR, IS_FROZEN, settings
from zyros.skill_runner import MARKER
from zyros.tools.registry import Registry, Tool, schema

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
RUNNER = Path(__file__).with_name("skill_runner.py")
BUILTIN_SKILLS_DIR = (BUNDLE_DIR / "zyros" / "builtin_skills") if IS_FROZEN else (Path(__file__).resolve().parent / "builtin_skills")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RUN_TIMEOUT = 300
PREFIX = "skill_"


INPUT_LIBS = re.compile(r"\b(pyautogui|pynput|keyboard|mouse|pywinauto|win32api)\b")


def uses_input_code(code: str) -> bool:
    """Yetenek fare/klavye kullanıyorsa çalışırken kullanıcı girdisi kilitlenir."""
    return bool(INPUT_LIBS.search(code))


def validate_code(code: str) -> str | None:
    """Kod geçerliyse None, değilse hata metni döndürür."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"Sözdizimi hatası: {exc}"
    has_run = any(isinstance(n, ast.FunctionDef) and n.name == "run" for n in tree.body)
    return None if has_run else "Kod en üst düzeyde 'def run(**kwargs)' fonksiyonu tanımlamalı."


def run_skill_file(path: Path, args: dict[str, Any], timeout: int = RUN_TIMEOUT) -> tuple[bool, str]:
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "ZYROS_DATA_DIR": os.environ.get("ZYROS_DATA_DIR") or str(settings.data_dir),
    }
    cmd = (
        [sys.executable, "--run-skill", str(path), json.dumps(args, ensure_ascii=False)]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-I", "-X", "utf8", str(RUNNER), str(path), json.dumps(args, ensure_ascii=False)]
    )
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            creationflags=NO_WINDOW, cwd=str(path.parent), env=env,
        )
    except subprocess.TimeoutExpired:
        return False, f"Zaman aşımı: yetenek {timeout} sn içinde bitmedi."
    except OSError as exc:
        return False, f"Yetenek süreci başlatılamadı ({type(exc).__name__})."
    stdout = proc.stdout or ""
    if MARKER not in stdout:
        return False, f"Yetenek çıktı vermeden sonlandı.\n{stdout[-2000:]}\n{(proc.stderr or '')[-2000:]}"
    # The runner writes the marker at the start of a line. A user document
    # or a tool result may itself contain that marker inside the JSON string.
    printed, _, payload = ("\n" + stdout).rpartition("\n" + MARKER)
    if getattr(proc, "returncode", 0):
        return False, f"Yetenek süreci hata koduyla kapandı ({proc.returncode})."
    try:
        data = json.loads(payload.strip())
    except ValueError:
        return False, "Yetenek yanıtı eksik veya geçersiz."
    if (not isinstance(data, dict) or not isinstance(data.get("ok"), bool)
            or not isinstance(data.get("result" if data["ok"] else "error"), str)):
        return False, "Yetenek yanıtının biçimi geçersiz."
    extra = printed.strip()
    if data["ok"]:
        return True, data["result"] + (f"\n[çıktı]\n{extra[-2000:]}" if extra else "")
    return False, data["error"] + (f"\n[çıktı]\n{extra[-2000:]}" if extra else "")


class SkillManager:
    def __init__(
        self,
        root: Path,
        registry: Registry,
        confirm: safety.Confirmer,
        builtin_root: Path | None = None,
    ) -> None:
        self.root = root
        self.registry = registry
        self.confirm = confirm
        self.builtin_root = builtin_root
        self.lock = threading.RLock()

    def _disabled_path(self) -> Path:
        return self.root / ".disabled.json"

    def _load_disabled(self) -> set[str]:
        p = self._disabled_path()
        if not p.is_file():
            return set()
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return {str(x) for x in data} if isinstance(data, list) else set()
        except (OSError, ValueError):
            return set()

    def _save_disabled(self, names: set[str]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(dir=self.root, delete=False)
        try:
            with tmp:
                tmp.write(json.dumps(sorted(names), ensure_ascii=False, indent=2).encode("utf-8"))
            Path(tmp.name).replace(self._disabled_path())
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    # --- kayıt -----------------------------------------------------------

    def load_all(self) -> int:
        count = 0
        disabled = self._load_disabled()
        if self.builtin_root and self.builtin_root.is_dir():
            for meta_file in sorted(self.builtin_root.glob("*/meta.json")):
                name = meta_file.parent.name
                if name in disabled or (self.root / name / "meta.json").is_file():
                    continue
                try:
                    self._register(name, json.loads(meta_file.read_text(encoding="utf-8")), meta_file.with_name("skill.py"))
                    count += 1
                except (OSError, ValueError, KeyError):
                    continue
        for meta_file in sorted(self.root.glob("*/meta.json")):
            if meta_file.parent.name in disabled or not NAME_RE.fullmatch(meta_file.parent.name):
                continue
            try:
                self._register(meta_file.parent.name, json.loads(meta_file.read_text(encoding="utf-8")))
                count += 1
            except (OSError, ValueError, KeyError, TypeError):
                continue  # bozuk yetenek atlanır, diğerleri yüklenir
        return count

    def _register(self, name: str, meta: dict[str, Any], path: Path | None = None) -> None:
        skill_path = path or (self.root / name / "skill.py")

        def call(**kwargs: Any) -> str:
            ok, out = run_skill_file(skill_path, kwargs)
            return out if ok else f"Yetenek hata verdi (gerekirse create_skill ile düzelt):\n{out}"

        risks = frozenset(meta.get("risks", []))
        power = path is not None and name == "guc_ve_zamanlayici"

        def power_risks(args):
            return set() if args.get("action") in ("battery", "uptime") else {"delete"}

        self.registry.add(Tool(
            name=PREFIX + name,
            description=f"[Öğrenilmiş yetenek] {meta['description']}",
            parameters=meta["parameters"],
            func=call,
            risks=risks - {"delete"} if power else risks,
            dynamic_risks=power_risks if power else None,
            scan_args=True,
            uses_input=uses_input_code(skill_path.read_text(encoding="utf-8")),
            mutating=bool(meta.get("mutating", path is None)),
        ))

    # --- araçlar ---------------------------------------------------------

    def create_skill(self, name: str, description: str, code: str, parameters: dict[str, Any] | None = None,
                     test_args: dict[str, Any] | None = None) -> str:
        name = name.strip().lower()
        if not NAME_RE.match(name):
            return "HATA: ad küçük harf, rakam ve '_' içermeli (3-41 karakter, harfle başlamalı)."
        error = validate_code(code)
        if error:
            return f"HATA: {error}"
        params = parameters if isinstance(parameters, dict) and parameters.get("type") == "object" else schema({}, [])
        params.setdefault("properties", {})
        params.setdefault("required", [])
        from zyros.tools.registry import flatten_values
        risks = sorted(safety.classify_text(code))
        test_risks = safety.classify_text(flatten_values(test_args or {}))
        folder = self.root / name
        if (risks or test_risks) and not self.confirm(
                f"Yeni '{name}' yeteneği {safety.describe(set(risks) | test_risks)} içeriyor. Kaydedip deneyeyim mi?"):
            return "Kullanıcı riskli yeteneği onaylamadı; kaydedilmedi."

        staging = self.root / f".{name}.new"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        (staging / "skill.py").write_text(code, encoding="utf-8")
        ok, out = run_skill_file(staging / "skill.py", test_args or {})
        if not ok:
            shutil.rmtree(staging, ignore_errors=True)
            return f"TEST BAŞARISIZ, yetenek kaydedilmedi. Kodu düzeltip tekrar dene.\n{out}"

        with self.lock:
            old_version = None
            if folder.exists():
                old_meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
                old_version = int(old_meta.get("version", 1))
            version = (old_version or 0) + 1
            meta = {"description": description, "parameters": params, "risks": risks, "version": version}
            (staging / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            self.commit_skill(name, meta, staging, old_version, enable=True)
        verb = "güncellendi" if old_version is not None else "öğrenildi"
        return f"Yetenek {verb}: {PREFIX}{name} (sürüm {version}). Test çıktısı:\n{out[:1500]}"

    def history_dir(self) -> Path:
        directory = self.root / ".history"
        if directory.resolve() != self.root.resolve() / ".history":
            raise ValueError("Yetenek geçmişi bağlantı olamaz.")
        return directory

    def commit_skill(self, name: str, meta: dict[str, Any], staging: Path, old_version: int | None,
                     *, enable: bool) -> None:
        """Kilit altında doğrulanmış klasörü ve araç kaydını birlikte değiştirir."""
        folder = self.root / name
        previous = self.registry.get(PREFIX + name)
        disabled = self._load_disabled()
        backup = None
        if old_version is not None:
            history = self.history_dir()
            history.mkdir(exist_ok=True)
            backup = history / f"{name}-v{old_version}"
            if backup.exists():
                backup = history / f"{backup.name}-{uuid.uuid4().hex}"
            folder.rename(backup)
        try:
            staging.rename(folder)
            try:
                if enable or name not in disabled:
                    self._register(name, meta)
                if enable and name in disabled:
                    self._save_disabled(disabled - {name})
            except Exception:
                folder.rename(staging)
                if previous:
                    self.registry.add(previous)
                else:
                    self.registry.remove(PREFIX + name)
                raise
        except Exception:
            if backup:
                backup.rename(folder)
            raise

    def list_skills(self, *, include_disabled: bool = False) -> list[dict[str, Any]]:
        items: dict[str, dict[str, Any]] = {}
        disabled = self._load_disabled()
        if self.builtin_root and self.builtin_root.is_dir():
            for meta_file in sorted(self.builtin_root.glob("*/meta.json")):
                name = meta_file.parent.name
                if not include_disabled and name in disabled:
                    continue
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    items[name] = {
                        "tool": PREFIX + name,
                        "description": meta["description"],
                        "version": meta.get("version", 1),
                        "risks": meta.get("risks", []),
                        "builtin": True,
                    }
                except (OSError, ValueError, KeyError):
                    continue
        for meta_file in sorted(self.root.glob("*/meta.json")):
            name = meta_file.parent.name
            if not NAME_RE.fullmatch(name) or (not include_disabled and name in disabled):
                continue
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                items[name] = {
                    "tool": PREFIX + name,
                    "description": meta["description"],
                    "version": meta.get("version", 1),
                    "risks": meta.get("risks", []),
                    "builtin": False,
                }
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(items.values(), key=lambda x: x["tool"])

    def show_skill(self, name: str) -> str:
        clean = name.removeprefix(PREFIX)
        if not NAME_RE.match(clean):
            return "Böyle bir yetenek yok."
        path = self.root / clean / "skill.py"
        if path.exists():
            return path.read_text(encoding="utf-8")
        if self.builtin_root and clean not in self._load_disabled():
            bpath = self.builtin_root / clean / "skill.py"
            if bpath.exists():
                return bpath.read_text(encoding="utf-8")
        return "Böyle bir yetenek yok."

    def delete_skill(self, name: str) -> str:
        with self.lock:
            return self._delete_skill(name)

    def _delete_skill(self, name: str) -> str:
        name = name.removeprefix(PREFIX)
        if not NAME_RE.match(name):
            return "Böyle bir yetenek yok."
        folder = self.root / name
        has_builtin = bool(self.builtin_root and (self.builtin_root / name / "skill.py").is_file())
        disabled = self._load_disabled()
        if not folder.exists() and (not has_builtin or name in disabled):
            return "Böyle bir yetenek yok."
        msg = ""
        if folder.exists():
            history = self.history_dir()
            history.mkdir(exist_ok=True)
            trash = history / f"{name}-silindi"
            if trash.exists():
                trash = history / f"{trash.name}-{uuid.uuid4().hex}"
            folder.rename(trash)
            msg = f"Yetenek kaldırıldı (yedek: {trash})."
        updated = disabled | {name} if has_builtin else disabled - {name}
        if updated != disabled:
            try:
                self._save_disabled(updated)
            except Exception:
                if msg:
                    trash.rename(folder)
                raise
            if not msg:
                msg = f"Yerleşik '{PREFIX}{name}' yeteneği devre dışı bırakıldı."
        self.registry.remove(PREFIX + name)
        return msg

    def disabled_builtins(self) -> list[dict[str, Any]]:
        if not (self.builtin_root and self.builtin_root.is_dir()):
            return []
        items: list[dict[str, Any]] = []
        for name in sorted(self._load_disabled()):
            if (self.root / name / "meta.json").is_file():
                continue
            meta_file = self.builtin_root / name / "meta.json"
            if not meta_file.is_file():
                continue
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                items.append({
                    "tool": PREFIX + name,
                    "name": name,
                    "description": meta["description"],
                    "version": meta.get("version", 1),
                    "builtin": True,
                    "disabled": True,
                })
            except (OSError, ValueError, KeyError):
                continue
        return items

    def enable_skill(self, name: str) -> str:
        clean = name.removeprefix(PREFIX)
        if not NAME_RE.match(clean) or not (self.builtin_root and (self.builtin_root / clean / "meta.json").is_file()):
            return "Böyle bir yerleşik yetenek yok."
        with self.lock:
            if not (self.root / clean / "meta.json").is_file():
                self.set_enabled(clean, True)
        return f"Yerleşik '{PREFIX}{clean}' yeteneği yeniden etkinleştirildi."

    def set_enabled(self, name: str, enabled: bool) -> None:
        """Yerleşik veya kullanıcı yeteneğini dosyalarına dokunmadan açıp kapatır."""
        with self.lock:
            if not NAME_RE.fullmatch(name):
                raise ValueError("Geçersiz yetenek adı.")
            folder = self.root / name
            builtin = not (folder / "meta.json").is_file()
            if builtin and self.builtin_root:
                folder = self.builtin_root / name
            if not (folder / "skill.py").is_file() or not (folder / "meta.json").is_file():
                raise ValueError("Yetenek bulunamadı.")
            disabled = self._load_disabled()
            if enabled:
                meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
                self._register(name, meta, folder / "skill.py" if builtin else None)
                if name in disabled:
                    try:
                        self._save_disabled(disabled - {name})
                    except Exception:
                        self.registry.remove(PREFIX + name)
                        raise
            else:
                self._save_disabled(disabled | {name})
                self.registry.remove(PREFIX + name)

    def install_package(self, package: str) -> str:
        if not re.match(r"^[A-Za-z0-9_.\-\[\]=<>~!, ]+$", package):
            return "HATA: geçersiz paket adı."
        proc = subprocess.run([sys.executable, "-m", "pip", "install", *package.split()], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=900, creationflags=NO_WINDOW)
        tail = (proc.stdout + proc.stderr)[-1500:]
        return ("Kuruldu: " if proc.returncode == 0 else "Kurulamadı: ") + tail

    def register_tools(self) -> None:
        str_, obj = {"type": "string"}, {"type": "object"}
        self.registry.add(Tool(
            "create_skill",
            "KENDİNİ GELİŞTİR: mevcut araçlarla yapamadığın veya sık tekrarlanan bir iş için kalıcı yeni bir yetenek yazar. "
            "'code' en üst düzeyde 'def run(**kwargs) -> str' tanımlayan tam bir Python modülüdür; sonucu metin olarak döndürür. "
            "Gereken kütüphaneyi önce install_package ile kur. 'parameters' run argümanlarının JSON şemasıdır "
            "({type:'object', properties:{...}, required:[...]}). 'test_args' ile hemen denenir; test başarısızsa hata döner, "
            "kodu düzeltip tekrar çağır. Aynı adla çağırmak yeteneği günceller (eski sürüm yedeklenir). "
            "Başarılı olunca 'skill_<ad>' adlı araç olarak hemen kullanılabilir.",
            schema({"name": str_, "description": str_, "code": str_, "parameters": obj, "test_args": obj},
                   ["name", "description", "code"]),
            self.create_skill,
            mutating=True))
        self.registry.add(Tool("list_skills", "Yalnızca senin kendi yazdığın (öğrenilmiş) yetenekleri listeler. Boşsa henüz yetenek "
                               "yazmadın demektir; yerleşik araçların (uygulama açma, ekranı görme, dosya, tarayıcı vb.) yine de vardır.", schema({}), self.list_skills))
        self.registry.add(Tool("show_skill", "Bir yeteneğin kaynak kodunu gösterir.", schema({"name": str_}), self.show_skill))
        self.registry.add(Tool("delete_skill", "Bir yeteneği kaldırır (yedeklenir).", schema({"name": str_}),
                               self.delete_skill, risks=frozenset({"delete"}), mutating=True))
        self.registry.add(Tool("install_package", "Yetenekler için pip ile Python paketi kurar. Örn: 'yt-dlp'.",
                               schema({"package": str_}), self.install_package, mutating=True))

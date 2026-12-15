"""Çevrimdışı yetenek kataloğu ve onaylı, kod çalıştırmayan ZIP kurulumu."""
from __future__ import annotations

import ast
import hashlib
import json
import logging
import re
import secrets
import stat
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from zyros import safety
from zyros.skills import NAME_RE, PREFIX, SkillManager, uses_input_code

log = logging.getLogger(__name__)
_LIMITS = {"skill.py": 512 * 1024, "meta.json": 64 * 1024}
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])")
_REVISION = re.compile(r"([a-z][a-z0-9_]{2,40})-v([1-9][0-9]{0,9})(?:-[a-f0-9]{32})?")


def _name(value: Any) -> str:
    if not isinstance(value, str) or not NAME_RE.fullmatch(value) or _RESERVED.fullmatch(value):
        raise ValueError("Ad, harfle başlayan 3–41 küçük İngilizce harf, rakam veya alt çizgiden oluşmalı.")
    return value


def _version(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= 2_147_483_647:
        raise ValueError("Sürüm pozitif bir tam sayı olmalı.")
    return value


def _check_parameters(params: Any) -> None:
    if not isinstance(params, dict) or params.get("type") != "object":
        raise ValueError("parameters bir JSON nesne şeması olmalı.")
    props = params.setdefault("properties", {})
    required = params.setdefault("required", [])
    if (not isinstance(props, dict) or not isinstance(required, list)
            or not all(isinstance(k, str) and k in props for k in required)
            or len(set(required)) != len(required)):
        raise ValueError("properties veya required alanı geçersiz.")
    for key, prop in props.items():
        if not key:
            raise ValueError("Her parametre geçerli bir ad ve tür içermeli.")
        _check_property(prop)


def _check_property(prop: Any) -> None:
    if (not isinstance(prop, dict) or prop.get("type") not in
            ("string", "number", "integer", "boolean", "object", "array", "null")
            or not isinstance(prop.get("description", ""), str)
            or ("enum" in prop and (not isinstance(prop["enum"], list) or not prop["enum"]))):
        raise ValueError("Parametre şeması geçersiz.")
    if prop["type"] == "object":
        _check_parameters(prop)
    if prop["type"] == "array":
        _check_property(prop.get("items"))


def _check_source(code: str, params: dict) -> None:
    # Önizlemede gösterilen UTF-8 metin, Python'un okuyacağı kaynakla aynı olmalı.
    for line in code.splitlines()[:2]:
        cookie = re.match(r"^\s*#.*?coding[:=]\s*([-\w.]+)", line)
        if cookie and cookie[1].lower() not in ("utf-8", "utf_8", "utf8"):
            raise ValueError("skill.py yalnızca UTF-8 kodlaması kullanabilir.")
    if re.search(r"[\u202a-\u202e\u2066-\u2069]", code):
        raise ValueError("Kaynak kodda görünmez yön denetimi var.")
    try:
        tree = ast.parse(code, "skill.py")
        compile(tree, "skill.py", "exec", dont_inherit=True)
    except SyntaxError as exc:
        raise ValueError(f"skill.py içinde sözdizimi hatası (satır {exc.lineno}).") from exc
    runs = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "run"]
    if len(runs) != 1 or not isinstance(runs[0], ast.FunctionDef):
        raise ValueError("skill.py üst düzeyde bir def run(...) işlevi tanımlamalı.")
    args = runs[0].args
    accepted = {a.arg for a in args.args + args.kwonlyargs}
    positional = args.posonlyargs + args.args
    mandatory = {a.arg for a in positional[:len(positional) - len(args.defaults)]}
    mandatory.update(a.arg for a, default in zip(args.kwonlyargs, args.kw_defaults) if default is None)
    if (not mandatory <= set(params["required"]) or not mandatory <= accepted
            or (not args.kwarg and not set(params["properties"]) <= accepted)):
        raise ValueError("run işlevinin parametreleri meta.json şemasıyla uyuşmuyor.")


@dataclass(frozen=True)
class _Package:
    name: str
    meta: dict[str, Any]
    code: str

    def details(self) -> dict:
        return {"name": self.name, "code": self.code, "meta": self.meta,
                "input": uses_input_code(self.code),
                "sha256": hashlib.sha256(self.code.encode("utf-8")).hexdigest()}


def _package(files: dict[str, bytes], folder: str = "") -> _Package:
    meta = json.loads(files["meta.json"].decode("utf-8-sig"))
    if not isinstance(meta, dict):
        raise ValueError("meta.json bir JSON nesnesi olmalı.")
    name = _name(meta.get("name", folder))
    if folder and name != folder:
        raise ValueError("Klasör adı ile meta.json içindeki ad uyuşmuyor.")
    description = meta.get("description")
    if not isinstance(description, str) or not description.strip() or len(description) > 2000:
        raise ValueError("Açıklama 1–2000 karakter olmalı.")
    _check_parameters(meta.get("parameters"))
    risks = meta.get("risks", [])
    if not isinstance(risks, list) or not all(r in safety.ALL_RISKS for r in risks):
        raise ValueError("risks alanı yalnızca delete ve payment değerlerini içerebilir.")
    code = files["skill.py"].decode("utf-8-sig")
    _check_source(code, meta["parameters"])
    # Dışarıdan yüklenen kodun salt okunur veya risksiz olduğu varsayılmaz.
    meta.update(name=name, version=_version(meta.get("version", 1)), mutating=True,
                risks=sorted(set(risks) | safety.classify_text(code)))
    if len(json.dumps(meta, ensure_ascii=False, allow_nan=False).encode("utf-8")) > _LIMITS["meta.json"]:
        raise ValueError("meta.json çok büyük.")
    return _Package(name, meta, code)


def _read_zip(path: Path) -> _Package:
    if path.suffix.lower() != ".zip" or not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise ValueError("En fazla 1 MB boyutunda yerel bir ZIP dosyası seçin.")
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) not in (2, 3):
            raise ValueError("ZIP yalnızca meta.json ve skill.py içermeli.")
        files = {}
        folders = set()
        for entry in entries:
            prefix, _, leaf = entry.orig_filename.rpartition("/")
            if entry.orig_filename.startswith("/") or entry.orig_filename != entry.filename:
                raise ValueError("ZIP içindeki dosya yolu geçersiz.")
            folders.add(_name(prefix) if prefix else "")
            kind = stat.S_IFMT(entry.external_attr >> 16)
            if entry.is_dir() and prefix and not entry.file_size and kind in (0, stat.S_IFDIR):
                continue
            if (kind not in (0, stat.S_IFREG) or entry.flag_bits & 1 or leaf not in _LIMITS
                    or leaf in files or entry.file_size > _LIMITS[leaf]
                    or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError("ZIP içinde beklenmeyen, bağlantılı, şifreli veya büyük bir dosya var.")
            files[leaf] = archive.read(entry)
        if len(folders) != 1 or files.keys() != _LIMITS.keys():
            raise ValueError("meta.json ve skill.py aynı klasörde olmalı.")
        return _package(files, folders.pop())


def _read_folder(folder: Path) -> dict[str, bytes]:
    if folder.resolve() != folder.parent.resolve() / folder.name:
        raise ValueError("Yetenek klasörü bağlantı olamaz.")
    files = {}
    for name, limit in _LIMITS.items():
        path = folder / name
        if path.resolve() != folder.resolve() / name or not path.is_file() or path.stat().st_size > limit:
            raise ValueError(f"{name} eksik, bağlantılı veya çok büyük.")
        files[name] = path.read_bytes()
    return files


@dataclass(frozen=True)
class _Pending:
    token: str
    package: _Package
    current: dict[str, bytes] | None
    revision: Path | None


class SkillStore:
    def __init__(self, skills: SkillManager):
        self.skills = skills
        self._pending: _Pending | None = None

    def action(self, action: str, payload: dict | None = None) -> dict:
        with self.skills.lock:
            try:
                if payload is not None and not isinstance(payload, dict):
                    raise ValueError("İstek geçersiz.")
                return {"ok": True, **self._dispatch(action, payload or {})}
            except (zipfile.BadZipFile, zlib.error, NotImplementedError):
                return {"ok": False, "message": "ZIP dosyası bozuk veya sıkıştırma biçimi desteklenmiyor."}
            except (json.JSONDecodeError, UnicodeError, RecursionError):
                return {"ok": False, "message": "UTF-8 kodlamasını ve meta.json biçimini kontrol edin."}
            except ValueError as exc:
                return {"ok": False, "message": str(exc)}
            except Exception:
                log.exception("Yetenek mağazası işlemi tamamlanamadı.")
                return {"ok": False, "message": "İşlem tamamlanamadı. Dosyaları ve erişim izinlerini kontrol edin."}

    def _dispatch(self, action: str, data: dict) -> dict:
        if action in ("preview", "rollback"):
            self._pending = None
            if action == "preview":
                return self._preview(_read_zip(Path(str(data.get("path", "")))))
            name = _name(data.get("name"))
            revision = str(data.get("revision", ""))
            match = _REVISION.fullmatch(revision)
            if not match or match[1] != name:
                raise ValueError("Geçersiz geçmiş kaydı.")
            folder = self.skills.history_dir() / revision
            package = _package(_read_folder(folder), name)
            if package.meta["version"] != int(match[2]):
                raise ValueError("Yedek sürümü uyuşmuyor.")
            return self._preview(package, folder)
        if action == "cancel":
            self._pending = None
            return {}
        if action == "install":
            message = self._install(data.get("token"))
        elif action == "list":
            message = ""
        else:
            name = _name(data.get("name"))
            if action == "inspect":
                return self._inspect(name)
            if action in ("enable", "disable"):
                self.skills.set_enabled(name, action == "enable")
                message = "Yetenek etkinleştirildi." if action == "enable" else "Yetenek devre dışı bırakıldı."
            elif action == "remove":
                current, _ = self._current(name)
                if not current or current != data.get("version"):
                    raise ValueError("Yetenek değişti. Listeyi yenileyin.")
                self.skills.delete_skill(PREFIX + name)
                message = "Yetenek kaldırıldı. Kopyası .history klasöründe saklanıyor."
            else:
                raise ValueError("Bilinmeyen mağaza işlemi.")
        disabled = self.skills._load_disabled()
        items = self.skills.list_skills(include_disabled=True)
        for item in items:
            item["name"] = item["tool"].removeprefix(PREFIX)
            item["disabled"] = item["name"] in disabled
        return {"items": items, "message": message}

    def _inspect(self, name: str) -> dict:
        folder = self.skills.root / name
        history = []
        if not (folder / "meta.json").is_file() and self.skills.builtin_root:
            folder = self.skills.builtin_root / name
        else:
            for path in self.skills.history_dir().glob(f"{name}-v*"):
                match = _REVISION.fullmatch(path.name)
                if match and path.is_dir():
                    history.append({"revision": path.name, "version": int(match[2])})
            history.sort(key=lambda item: item["version"], reverse=True)
        files = _read_folder(folder)
        package = _Package(name, json.loads(files["meta.json"].decode("utf-8-sig")),
                           files["skill.py"].decode("utf-8-sig"))
        return {"detail": package.details(), "history": history}

    def _current(self, name: str, *, importing: bool = False) -> tuple[int | None, dict[str, bytes] | None]:
        if importing and self.skills.builtin_root and (self.skills.builtin_root / name).exists():
            raise ValueError("Yerleşik yetenekler ZIP ile değiştirilemez. Başka bir ad seçin.")
        folder = self.skills.root / name
        if not folder.exists():
            return None, None
        files = _read_folder(folder)
        meta = json.loads(files["meta.json"].decode("utf-8-sig"))
        if not isinstance(meta, dict) or not isinstance(meta.get("parameters"), dict) or "description" not in meta:
            raise ValueError("Aynı adlı klasörde geçerli bir yetenek bulunamadı.")
        return _version(meta.get("version", 1)), files

    def _preview(self, package: _Package, revision: Path | None = None) -> dict:
        current, files = self._current(package.name, importing=revision is None)
        if revision and not current:
            raise ValueError("Geri alınacak kurulu sürüm bulunamadı.")
        if not revision and current and package.meta["version"] <= current:
            raise ValueError(f"v{current} kurulu. Güncellemek için daha yeni bir sürüm seçin.")
        self._pending = _Pending(secrets.token_urlsafe(), package, files, revision)
        return {"preview": {**package.details(), "token": self._pending.token, "current": current,
                            "rollback": bool(revision), "disabled": package.name in self.skills._load_disabled()}}

    def _install(self, token: str) -> str:
        pending = self._pending
        if not pending or pending.token != token:
            raise ValueError("Önizleme geçersiz. Paketi yeniden inceleyin.")
        self._pending = None
        package = pending.package
        name = package.name
        current, files = self._current(name, importing=pending.revision is None)
        if files != pending.current:
            raise ValueError("Kurulu yetenek değişti. Paketi yeniden inceleyin.")
        if pending.revision:
            if _package(_read_folder(pending.revision), name) != package:
                raise ValueError("Yedek değişti. Yeniden inceleyin.")
            self.skills.commit_skill(name, package.meta, pending.revision, current, enable=False)
            verb = "geri yüklendi"
        else:
            # Yalnızca incelenen baytları kullan. ZIP'i tekrar açma, üye yollarını diske çıkarma.
            history = self.skills.history_dir()
            history.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=history) as tmp:
                staging = Path(tmp) / "package"
                staging.mkdir()
                (staging / "skill.py").write_bytes(package.code.encode("utf-8"))
                (staging / "meta.json").write_text(json.dumps(package.meta, ensure_ascii=False), encoding="utf-8")
                self.skills.commit_skill(name, package.meta, staging, current, enable=current is None)
            verb = "güncellendi" if current else "kuruldu"
        return f"{name} v{package.meta['version']} {verb}."

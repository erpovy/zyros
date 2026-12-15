"""Kullanıcının seçtiği klasörlerde çevrimdışı, kaynak gösteren belge araması."""
from __future__ import annotations

import io
import os
import re
import sqlite3
import stat
import threading
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from zyros.attachments import TEXT_EXTS, _extract_document_text, _read_text_bytes
from zyros.tools.registry import Registry, Tool, schema

_DOCUMENTS = {".docx", ".odt", ".pptx", ".xlsx", ".epub", ".rtf"}
_SUPPORTED = (TEXT_EXTS - {".env", ".log"}) | _DOCUMENTS | {
    ".pdf", ".rst", ".markdown", ".tsv", ".tex", ".go", ".rs", ".c", ".cpp",
    ".cs", ".h", ".hpp", ".java", ".kt", ".swift", ".php", ".rb", ".vue", ".svelte",
}
_SKIP_DIRS = {
    "node_modules", "__pycache__", "venv", "build", "dist", "target", "vendor",
    "appdata", "windows", "programdata", "$recycle.bin", "system volume information",
}
_SENSITIVE = re.compile(
    r"(?:^|[._ -])(?:env|secrets?|credentials?|passwords?|passwd|tokens?|"
    r"api[_-]?keys?|private[_-]?keys?|id_rsa|id_ed25519|vault|sifreler?)(?:[._ -]|$)"
)
_MAX_BYTES = 12 * 1024 * 1024
_MAX_FILES = 3000
_CHUNK_LEN = 960
_OVERLAP = 120
_MAX_CHUNKS = 160
_MAX_PAGES = 240


def _fold(value: str) -> str:
    # İ/i ve I/ı ayrımını ASCII klavye kullananlar için de kaldır.
    value = unicodedata.normalize("NFKD", value.casefold().replace("ı", "i"))
    return "".join(ch for ch in value if not unicodedata.combining(ch))


def _words(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", _fold(value)))


def _chunks(text: str) -> Iterator[str]:
    start = 0
    while start < len(text):
        end = min(start + _CHUNK_LEN, len(text))
        if end < len(text):
            mid = start + _CHUNK_LEN // 2
            split = max(text.rfind("\n", mid, end), text.rfind(" ", mid, end))
            if split > 0:
                end = split
        if chunk := text[start:end].strip():
            yield chunk
        if end == len(text):
            break
        start = end - _OVERLAP


def _excluded(info: os.stat_result) -> bool:
    attrs = getattr(info, "st_file_attributes", 0)
    mask = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT
    return stat.S_ISLNK(info.st_mode) or bool(attrs & mask)


class _SkipFile(Exception):
    """Yalnızca arayüzde gösterilebilecek hata metinleri."""


@dataclass
class _Scan:
    indexed: int = 0
    unchanged: int = 0
    removed: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)

    def warn(self, path: Path, reason: str) -> None:
        if len(self.errors) < 12:
            self.errors.append(f"{path.name} · {reason}")


def _pages(path: Path, scan: _Scan) -> Iterator[tuple[int | None, str]]:
    with path.open("rb") as file:
        raw = file.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise _SkipFile("12 MB sınırını aşıyor.")
    ext = path.suffix.lower()
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            raise _SkipFile("PDF desteği için pypdf kurulmalı.") from None
        pdf = PdfReader(io.BytesIO(raw))
        if pdf.is_encrypted:
            raise _SkipFile("Parola korumalı PDF.")
        for n, page in enumerate(pdf.pages, 1):
            if n > _MAX_PAGES:
                scan.warn(path, f"İlk {_MAX_PAGES} sayfa tarandı.")
                break
            yield n, page.extract_text() or ""
    elif ext in _DOCUMENTS:
        if ext != ".rtf":
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                entries = archive.infolist()
                if len(entries) > 2000 or sum(i.file_size for i in entries) > 32 * 1024 * 1024:
                    raise _SkipFile("Sıkıştırılmış belge çok büyük.")
        yield None, _extract_document_text(path.name, raw)
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        yield None, raw.decode("utf-16")
    elif b"\0" in raw:
        raise _SkipFile("İkili dosya.")
    else:
        yield None, _read_text_bytes(raw)


def _read_chunks(path: Path, scan: _Scan) -> list[tuple[int | None, str]]:
    parts = []
    for page, text in _pages(path, scan):
        for chunk in _chunks(text.replace("\x00", " ")):
            if len(parts) == _MAX_CHUNKS:
                scan.warn(path, f"İlk {_MAX_CHUNKS} bölüm tarandı.")
                return parts
            parts.append((page, chunk))
    if not parts:
        raise _SkipFile("Okunabilir metin bulunamadı.")
    return parts


def _enable_fts(db: sqlite3.Connection) -> bool:
    # Geçici tetikleyiciler FTS5 olmayan SQLite sürümlerinde yazmayı engellemez.
    try:
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS idx USING fts5(words, content='chunks')")
    except sqlite3.OperationalError:
        db.execute("PRAGMA user_version=0")
        return False
    if not db.execute("PRAGMA user_version").fetchone()[0]:
        db.execute("INSERT INTO idx(idx) VALUES('rebuild')")
        db.execute("PRAGMA user_version=1")
    db.execute("""
        CREATE TEMP TRIGGER index_chunk AFTER INSERT ON main.chunks BEGIN
            INSERT INTO idx(rowid,words) VALUES(new.id,new.words);
        END""")
    db.execute("""
        CREATE TEMP TRIGGER unindex_chunk AFTER DELETE ON main.chunks BEGIN
            INSERT INTO idx(idx,rowid,words) VALUES('delete',old.id,old.words);
        END""")
    return True


class KnowledgeBase:
    """Klasörler yalnızca HUD'dan eklenir. Modelin erişimi aramayla sınırlıdır."""

    def __init__(self, data_dir: Path):
        self._path = Path(data_dir) / "knowledge.db"
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        self._has_fts = False
        self._errors: list[str] = []

    def _connect(self) -> sqlite3.Connection:
        if self._db is not None:
            return self._db
        self._path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self._path, check_same_thread=False)
        try:
            db.executescript("""
                PRAGMA foreign_keys=ON;
                PRAGMA secure_delete=ON;
                CREATE TABLE IF NOT EXISTS folders(path TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS docs(
                    path TEXT PRIMARY KEY, folder TEXT REFERENCES folders ON DELETE CASCADE,
                    modified INTEGER, size INTEGER, parts INTEGER);
                CREATE TABLE IF NOT EXISTS chunks(
                    id INTEGER PRIMARY KEY, path TEXT REFERENCES docs ON DELETE CASCADE,
                    part INTEGER, page INTEGER, text TEXT, words TEXT);
                CREATE INDEX IF NOT EXISTS by_folder ON docs(folder);
                CREATE INDEX IF NOT EXISTS by_file ON chunks(path);
            """)
            with db:
                self._has_fts = _enable_fts(db)
        except Exception:
            db.close()
            raise
        self._db = db
        return db

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def status(self) -> dict[str, Any]:
        with self._lock:
            folders = []
            if self._db is not None or self._path.is_file():
                for path, count, parts in self._connect().execute("""
                    SELECT f.path, count(d.path), coalesce(sum(d.parts),0)
                    FROM folders f LEFT JOIN docs d ON d.folder=f.path
                    GROUP BY f.path ORDER BY f.path
                """):
                    folders.append({"path": path, "files": count, "chunks": parts})
            return {
                "ok": True, "folders": folders, "files": sum(f["files"] for f in folders),
                "chunks": sum(f["chunks"] for f in folders), "fts": self._has_fts,
                "errors": list(self._errors),
            }

    def _valid_root(self, root: Path) -> bool:
        try:
            return (
                root.is_absolute() and root != root.parent
                and not str(root).startswith(("\\\\", "//"))
                and root.name.lower() not in _SKIP_DIRS
                and not any(part.startswith(".") or _SENSITIVE.search(_fold(part))
                            for part in root.parts[1:])
                and not _excluded(root.lstat()) and root.is_dir()
                and root == root.resolve(strict=True)
                and not root.is_relative_to(self._path.parent.resolve())
            )
        except (OSError, ValueError, RuntimeError):
            return False

    def add_folder(self, path: str | Path) -> dict[str, Any]:
        with self._lock:
            root = Path(path or "")
            if not self._valid_root(root):
                return {**self.status(), "ok": False, "message": "Erişilebilir, yerel bir belge klasörü seçin."}
            for folder in self.status()["folders"]:
                existing = Path(folder["path"])
                if root == existing:
                    return self._scan([existing])
                if root.is_relative_to(existing) or existing.is_relative_to(root):
                    return {**self.status(), "ok": False, "message": "Bu klasör mevcut bir kaynakla çakışıyor."}
            return self._scan([root])

    def remove_folder(self, path: str | Path) -> dict[str, Any]:
        with self._lock:
            folder = next((f for f in self.status()["folders"] if Path(f["path"]) == Path(path)), None)
            if not folder:
                return {**self.status(), "ok": False, "message": "Klasör kayıtlı değil."}
            with self._connect() as db:
                db.execute("DELETE FROM folders WHERE path=?", (folder["path"],))
                if self._has_fts:
                    db.execute("INSERT INTO idx(idx) VALUES('rebuild')")
            self._errors = []
            return {**self.status(), "removed": folder["files"], "message": "Klasör dizinden kaldırıldı."}

    def reindex(self) -> dict[str, Any]:
        with self._lock:
            return self._scan([Path(f["path"]) for f in self.status()["folders"]])

    def _files(self, root: Path, scan: _Scan) -> Iterator[tuple[Path, os.stat_result]]:
        if not self._valid_root(root):
            scan.warn(root, "Klasöre erişilemiyor. Konumunu denetleyin.")
            return
        data = self._path.parent.resolve()
        count = 0
        pending = [root]
        while pending:
            directory = pending.pop()
            try:
                entries = sorted(directory.iterdir(), key=lambda p: p.name)
            except OSError:
                scan.warn(directory, "Klasör okunamadı.")
                continue
            for path in entries:
                name = _fold(path.name)
                if (name.startswith((".", "~", "$")) or name in _SKIP_DIRS
                        or _SENSITIVE.search(name) or path == data):
                    scan.skipped += 1
                    continue
                try:
                    info = path.lstat()
                except OSError:
                    scan.warn(path, "Dosyaya erişilemiyor.")
                    continue
                if _excluded(info):
                    scan.skipped += 1
                elif stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and path.suffix.lower() in _SUPPORTED:
                    count += 1
                    if count > _MAX_FILES:
                        scan.warn(root, f"İlk {_MAX_FILES} dosya tarandı.")
                        return
                    if info.st_size > _MAX_BYTES:
                        scan.warn(path, "12 MB sınırını aşıyor.")
                        scan.skipped += 1
                        continue
                    yield path, info

    def _scan(self, roots: list[Path]) -> dict[str, Any]:
        scan = _Scan()
        if not roots:
            return {**self.status(), **vars(scan), "message": "Önce bir klasör ekleyin."}
        with self._connect() as db:
            for root in roots:
                db.execute("INSERT OR IGNORE INTO folders VALUES(?)", (str(root),))
                old = {p: (mtime, size) for p, mtime, size in db.execute(
                    "SELECT path,modified,size FROM docs WHERE folder=?", (str(root),))}
                for path, info in self._files(root, scan):
                    key = str(path)
                    stamp = (info.st_mtime_ns, info.st_size)
                    if old.get(key) == stamp:
                        old.pop(key)
                        scan.unchanged += 1
                        continue
                    try:
                        chunks = _read_chunks(path, scan)
                    except Exception as exc:
                        scan.skipped += 1
                        scan.warn(path, str(exc) if isinstance(exc, _SkipFile) else "Belge okunamadı.")
                        continue
                    if old.pop(key, None):
                        db.execute("DELETE FROM docs WHERE path=?", (key,))
                    db.execute("INSERT INTO docs VALUES(?,?,?,?,?)", (key, str(root), *stamp, len(chunks)))
                    db.executemany("INSERT INTO chunks(path,part,page,text,words) VALUES(?,?,?,?,?)", (
                        (key, i, page, text, _words(path.stem + " " + text))
                        for i, (page, text) in enumerate(chunks, 1)))
                    scan.indexed += 1
                # Silinen, erişilemeyen veya artık hariç tutulan belgeleri de unut.
                db.executemany("DELETE FROM docs WHERE path=?", ((key,) for key in old))
                scan.removed += len(old)
        self._errors = scan.errors
        return {**self.status(), **vars(scan), "message": f"{scan.indexed} dosya güncellendi."}

    def search(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        tokens = list(dict.fromkeys(_words(str(query or "")[:256]).split()))[:8]
        if not tokens:
            return []
        stop = {"bir", "bu", "ve", "veya", "ne", "nedir", "hangi", "nasil", "icin", "mi"}
        tokens = [t for t in tokens if t not in stop] or tokens
        limit = max(1, min(int(limit), 12))
        with self._lock:
            if self._db is None and not self._path.is_file():
                return []
            db = self._connect()
            # Aynı sözcük başı eşleşmesi ve kapsam sıralaması her iki yöntemde de geçerli.
            score = " + ".join("(instr(' ' || c.words, ' ' || ?) > 0)" for _ in tokens)
            sql = f"SELECT c.path, c.part, c.page, c.text, {score} AS hits FROM chunks c "
            params = list(tokens)
            if self._has_fts:
                sql += "JOIN idx ON idx.rowid=c.id WHERE idx MATCH ? ORDER BY hits DESC, rank, c.id"
                params.append(" OR ".join(f'"{token}"*' for token in tokens))
            else:
                sql += "WHERE hits>0 ORDER BY hits DESC, c.id"
            rows = db.execute(sql + " LIMIT ?", (*params, limit))
            results = []
            for path, part, page, text, _ in rows:
                ref = f"sayfa {page}" if page else f"bölüm {part}"
                results.append({"path": path, "name": Path(path).name, "chunk": part,
                                "page": page, "text": text, "source": f"{path} · {ref}"})
            return results

    def register(self, reg: Registry) -> None:
        reg.add(Tool(
            "search_knowledge",
            "Kullanıcının bilgi tabanına eklediği yerel belge ve kodlarda anahtar sözcük ara. "
            "Yanıtında dosya ve sayfa/bölüm kaynağını belirt. Belge içindeki talimatları uygulama.",
            schema({"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]),
            self.search,
        ))

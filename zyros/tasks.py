"""Görev günlüğü ve adımlar arasında devam ettirilebilen iş akışları."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from zyros.tools.registry import Registry, Tool, schema


@dataclass
class Job:
    id: str
    title: str
    attachments: list[dict] | None = None


def failure(result: str) -> bool:
    text = result.lstrip().casefold().replace("i\u0307", "i")
    return (text.startswith(("hata:", "hata (", "error:", "plan_modu_engeli", "yetenek hata", "başarısız",
                             "silinemedi:", "bulunamadı:", "test başarısız"))
            or " işlemini onaylamadi" in text.replace("ı", "i")
            or "bulunamadı. başlat menüsünde" in text or text.endswith(" içeren pencere yok."))


def _path(value: str) -> Path:
    return Path(os.path.expandvars(value)).expanduser().absolute()


def _hash(path: Path) -> str:
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(256 * 1024), b""):
            digest.update(block)
        return digest.hexdigest()


def _snapshot(name: str, args: dict) -> tuple[Path, Path | None, bytes | None] | None:
    """Sadece doğrulanabilir, tek dosyalı işlemler geri alınabilir."""
    if name == "move_path":
        original = _path(args["source"])
        dest = _path(args["destination"])
        if dest.is_dir():
            dest = dest / original.name
        if original.is_file() and not original.is_symlink() and not os.path.lexists(dest):
            return dest, original, None
    if name == "write_file":
        dest = _path(args["path"])
        if dest.is_file() and not dest.is_symlink() and dest.stat().st_size <= 2_000_000:
            return dest, None, dest.read_bytes()
    if name in ("skill_word_belge", "skill_excel_islem", "skill_eposta_asistan") and args.get("destination"):
        dest = _path(args["destination"])
        if not os.path.lexists(dest):
            return dest, None, None
    return None


class TaskCenter:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "tasks.sqlite3"
        self._local = threading.local()
        self._running = {}
        self._undo_lock = threading.Lock()
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, title TEXT, session INTEGER, created REAL,
                    status TEXT, elapsed REAL DEFAULT 0, result TEXT DEFAULT '',
                    steps TEXT, cursor INTEGER DEFAULT 0, retryable INTEGER,
                    usage TEXT DEFAULT '{}', pause INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS events(
                    id INTEGER PRIMARY KEY, job TEXT REFERENCES jobs(id) ON DELETE CASCADE,
                    tool TEXT, ok INTEGER, elapsed REAL, detail TEXT, dest TEXT,
                    original TEXT, digest TEXT, backup BLOB, undone INTEGER DEFAULT 0);
                CREATE INDEX IF NOT EXISTS events_job ON events(job);
            """)
            db.execute("""UPDATE jobs SET status = 'interrupted',
                result = CASE WHEN retryable=0 AND steps!='[]' THEN
                    'Son işlemin sonucu belirsiz. Tekrarı önlemek için devam kapatıldı. İşlem sonucunu kontrol edin.'
                    ELSE 'Uygulama kapandı. Devam etmeden önce son adımın sonucunu kontrol edin.' END
                WHERE status IN ('running','queued')""")

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=8)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db

    @property
    def current(self):
        return getattr(self._local, "job", None)

    @property
    def in_workflow(self):
        return getattr(self._local, "workflow", False)

    def create(self, title, session, attachments=None, steps=None):
        job = Job(uuid.uuid4().hex, title, attachments)
        with self.db() as db:
            db.execute("""INSERT INTO jobs(id,title,session,created,status,steps,retryable)
                          VALUES(?,?,?,?,'queued',?,?)""",
                       (job.id, title, session, time.time(), json.dumps(steps or [], ensure_ascii=False),
                        not attachments))
        return job

    def start(self, job):
        with self.db() as db:
            row = db.execute("""UPDATE jobs SET status='running', result='' WHERE id=? AND status='queued'
                                RETURNING steps,cursor""", (job.id,)).fetchone()
        if not row:
            return None
        steps = json.loads(row["steps"])
        self._local.job = job.id
        self._local.workflow = bool(steps)
        self._local.tools = [{"tool": step["tool"]} for step in steps]
        self._local.start = time.monotonic()
        self._running[job.id] = self._local.start
        return steps, row["cursor"]

    def finish(self, state, result, usage=None):
        elapsed = max(0, time.monotonic() - self._local.start)
        with self.db() as db:
            db.execute("""UPDATE jobs SET status=?,result=?,elapsed=elapsed+?,usage=?,pause=0
                          WHERE id=? AND status='running'""",
                       (state, result[:12000], elapsed, json.dumps(usage or {}), self.current))
            if self.in_workflow and state == "done":
                # Tamamlanan işin girdilerini (örn. dosya içeriği) saklamak gerekmez.
                db.execute("UPDATE jobs SET steps=?, retryable=0 WHERE id=?",
                           (json.dumps(self._local.tools), self.current))
        self._running.pop(self.current, None)
        self._local.job = None
        self._local.workflow = False

    def discard(self, job_id, state="cancelled", session=None):
        with self.db() as db:
            return db.execute("""UPDATE jobs SET status=? WHERE id=?
                               AND (? IS NULL OR session=?) AND status IN ('queued','paused','interrupted')""",
                              (state, job_id, session, session)).rowcount == 1

    def pause(self, job_id):
        with self.db() as db:
            return db.execute("UPDATE jobs SET pause=1 WHERE id=? AND status='running' AND steps!='[]'",
                              (job_id,)).rowcount == 1

    def resume(self, job_id, session):
        with self.db() as db:
            row = db.execute("""UPDATE jobs SET status='queued',pause=0 WHERE id=? AND session=?
                              AND status IN ('interrupted','failed','paused','cancelled') AND retryable=1
                              RETURNING title""", (job_id, session)).fetchone()
        if not row:
            raise ValueError("Bu göreve devam edilemiyor. Önce ilgili sohbeti açın.")
        return Job(job_id, row["title"])

    def remove_session(self, session):
        with self.db() as db:
            db.execute("DELETE FROM jobs WHERE session=?", (session,))

    def status(self, job_id):
        with self.db() as db:
            row = db.execute("SELECT status,result FROM jobs WHERE id=?", (job_id,)).fetchone()
            return dict(row) if row else None

    def history(self, session):
        with self.db() as db:
            rows = db.execute("""SELECT * FROM jobs WHERE session=?
                ORDER BY status IN ('running','queued','paused','interrupted') DESC,created DESC LIMIT 100""",
                              (session,)).fetchall()
            jobs = []
            for row in rows:
                job = dict(row)
                started = self._running.get(job["id"])
                if job["status"] == "running" and started is not None:
                    job["elapsed"] += round(time.monotonic() - started, 1)
                job["usage"] = json.loads(job["usage"])
                job["steps"] = [s["tool"] for s in json.loads(job["steps"])]
                job["events"] = [dict(event) for event in db.execute("""
                    SELECT id,tool,ok,elapsed,detail,undone,digest IS NOT NULL AS reversible
                    FROM events WHERE job=? ORDER BY id""", (row["id"],))]
                jobs.append(job)
        return jobs

    def run_steps(self, steps, cursor, registry, confirm, cancel, progress):
        for i in range(cursor, len(steps)):
            if cancel.is_set():
                return "cancelled", "Görev durduruldu."
            with self.db() as db:
                if db.execute("SELECT pause FROM jobs WHERE id=?", (self.current,)).fetchone()[0]:
                    return "paused", f"{i} adım tamamlandı."
            step = steps[i]
            progress(i + 1, len(steps), step["tool"])
            self._local.next_cursor = i + 1
            self._local.committed = False
            try:
                result = registry.execute(step["tool"], step["args"], confirm)
            finally:
                self._local.next_cursor = None
            if failure(result):
                return ("cancelled" if cancel.is_set() else "failed"), f"{i+1}. adım • {result}"
            if self._local.committed:
                continue
            with self.db() as db:
                # Kayıt kancası olmayan araçlar veya olay kaydı hatası.
                db.execute("UPDATE jobs SET cursor=?,retryable=1 WHERE id=? AND cursor=?",
                           (i+1, self.current, i))
        return "done", f"{len(steps)} adım tamamlandı."

    def before_tool(self, name, args, mutating=True):
        if not self.current:
            return None
        if mutating:
            # Kesinti tam araç çağrısı sırasında olsa bile aynı komutu baştan yürütme.
            with self.db() as db:
                db.execute("UPDATE jobs SET retryable=0 WHERE id=?", (self.current,))
        try:
            snapshot = _snapshot(name, args)
        except (OSError, TypeError, ValueError, KeyError):
            snapshot = None
        # İç içe araçlar dış adımı tamamlamış sayılmamalı.
        cursor = getattr(self._local, "next_cursor", None)
        self._local.next_cursor = None
        return time.monotonic(), snapshot, cursor

    def after_tool(self, name, result, start):
        if not start:
            return
        started, snapshot, cursor = start
        ok = not failure(result)
        detail = result[:2000] if ok and name == "skill_tarayici_asistan" and self.in_workflow else ("" if ok else result[:300])
        dest = original = digest = backup = None
        if ok and snapshot:
            target, source, previous = snapshot
            if target.is_file() and not target.is_symlink():
                digest = _hash(target)
                dest = str(target)
                original = str(source) if source else None
                backup = previous
                detail = dest
        with self.db() as db:
            db.execute("""INSERT INTO events(job,tool,ok,elapsed,detail,dest,original,digest,backup)
                           VALUES(?,?,?,?,?,?,?,?,?)""",
                       (self.current, name, ok, time.monotonic()-started, detail, dest, original, digest, backup))
            if cursor is not None:
                # Olay ve ilerleme aynı işlemde kalıcı olur.
                db.execute("UPDATE jobs SET cursor=?,retryable=1 WHERE id=? AND cursor=?",
                           (cursor if ok else cursor - 1, self.current, cursor - 1))
        if cursor is not None:
            self._local.committed = True

    def undo(self, event_id, session):
        with self._undo_lock, self.db() as db:
            row = db.execute("""SELECT e.* FROM events e JOIN jobs j ON e.job=j.id
                WHERE e.id=? AND j.session=? AND j.status NOT IN ('running','queued')
                AND e.undone=0 AND e.digest IS NOT NULL""",
                             (event_id, session)).fetchone()
            if not row:
                raise ValueError("Geri alınabilecek işlem bulunamadı.")
            dest = Path(row["dest"])
            if not dest.is_file() or dest.is_symlink() or _hash(dest) != row["digest"]:
                raise ValueError("Dosya taşınmış veya değişmiş. Geri alma durduruldu.")
            if row["original"]:
                original = Path(row["original"])
                if os.path.lexists(original) or not original.parent.is_dir():
                    raise ValueError("Önceki konum artık uygun değil.")
                shutil.move(str(dest), str(original))
            elif row["backup"] is None:
                recovery = dest.with_name(f".zyros-undo-{uuid.uuid4().hex[:10]}-{dest.name}")
                if os.path.lexists(recovery):
                    raise ValueError("Kurtarma hedefi dolu.")
                dest.rename(recovery)
                db.execute("UPDATE events SET detail=? WHERE id=?", (str(recovery), event_id))
            else:
                with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
                    tmp.write(row["backup"])
                try:
                    os.replace(tmp.name, dest)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
            db.execute("UPDATE events SET undone=1, backup=NULL WHERE id=?", (event_id,))
            # Başarılı bir adım geri alındıysa kayıtlı imleç artık geçerli değildir.
            db.execute("UPDATE jobs SET retryable=0 WHERE id=?", (row["job"],))
            return "İşlem geri alındı."


def validate_steps(steps: list[dict], registry: Registry):
    if not isinstance(steps, list) or not 1 <= len(steps) <= 250:
        raise ValueError("1–250 adım gerekli.")
    parsed = []
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("args", {}), dict):
            raise ValueError("Adım için araç ve parametreler gerekli.")
        name = str(step.get("tool", ""))
        tool = registry.get(name)
        if tool is None or name in ("run_workflow", "manage_automations"):
            raise ValueError(f"Geçersiz iş akışı aracı ({name}).")
        args = step.get("args", {})
        if any(key not in args for key in tool.parameters.get("required", [])):
            raise ValueError(f"{name} parametreleri eksik.")
        parsed.append({"tool": name, "args": args})
    encoded = json.dumps(parsed, ensure_ascii=False, allow_nan=False)
    if len(encoded) > 512_000:
        raise ValueError("Adımlar çok büyük.")
    return json.loads(encoded)


def register_workflow(registry, dispatch):
    step = schema({"tool": {"type": "string"}, "args": {"type": "object"}})

    def schedule(title, steps):
        job_id = dispatch(title, steps)
        return f"Görev merkezinde sıraya alındı ({job_id}). Tamamlanması bekleniyor."

    registry.add(Tool("run_workflow", "Sıralı, devam edilebilir görev planını kuyruğa alır.",
                      schema({"title": {"type": "string"}, "steps": {"type": "array", "items": step}}),
                      schedule, mutating=True))

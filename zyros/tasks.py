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

from zyros.tools.registry import ReadResult, Registry, Tool, TransientFailure, schema

FILE_OUTPUTS = {"workflow_bundle", "web_export", "office_batch", "write_file", "move_path", "skill_word_belge", "skill_excel_islem", "skill_eposta_asistan"}
FILE_INPUTS = {"office_batch": "path", "skill_arsiv_islem": "source", "read_file": "path", "move_path": "source"}


@dataclass
class Job:
    id: str
    title: str
    attachments: list[dict] | None = None


def failure(result: str) -> bool:
    if isinstance(result, ReadResult):
        return False
    text = result.lstrip().casefold().replace("i\u0307", "i")
    return (text.startswith(("hata:", "hata (", "error:", "plan_modu_engeli", "yetenek hata", "başarısız",
                             "silinemedi:", "bulunamadı:", "test başarısız"))
            or " işlemini onaylamadi" in text.replace("ı", "i")
            or "bulunamadı. başlat menüsünde" in text or text.endswith(" içeren pencere yok."))


def _path(value: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(value))).absolute()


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
        if not os.path.lexists(dest):
            return dest, None, None
        if dest.is_file() and not dest.is_symlink() and dest.stat().st_size <= 2_000_000:
            return dest, None, dest.read_bytes()
    if name == "office_batch" and args.get("action") in ("products", "organize"):
        return None
    if name in ("workflow_bundle", "web_export", "office_batch", "skill_word_belge", "skill_excel_islem", "skill_eposta_asistan") and args.get("destination"):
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
                CREATE INDEX IF NOT EXISTS jobs_by_session ON jobs(session,created DESC);
                CREATE INDEX IF NOT EXISTS events_job ON events(job);
            """)
            if "step_no" not in {row["name"] for row in db.execute("PRAGMA table_info(events)")}:
                db.execute("ALTER TABLE events ADD COLUMN step_no INTEGER")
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

    def workflow_status(self, session, job_id=""):
        """Sohbet bağlamına yalnızca plan özeti girer, dosya içerikleri girmez."""
        with self.db() as db:
            row = db.execute("""SELECT id,title,status,cursor,steps,retryable FROM jobs
                WHERE session=? AND steps!='[]' AND (?='' OR id=?) ORDER BY created DESC LIMIT 1""",
                (session, job_id, job_id)).fetchone()
        if not row:
            return "HATA: Bu sohbette eşleşen iş akışı yok."
        tools = [step["tool"] for step in json.loads(row["steps"])]
        pos = row["cursor"]
        return dict(id=row["id"], title=row["title"], status=row["status"], completed=pos,
                    total=len(tools), next_tool=tools[pos] if pos < len(tools) else None,
                    resumable=bool(row["retryable"] and row["status"] in
                                   ("paused", "interrupted", "failed", "cancelled")))

    def project_summary(self, session, learning=False):
        """Use tool names only. Never include arguments, paths, results or job titles."""
        with self.db() as db:
            pending = db.execute("""SELECT id,status,cursor,retryable,steps FROM jobs
                WHERE session=? AND steps!='[]' AND status IN ('paused','failed','interrupted','cancelled')
                ORDER BY created DESC LIMIT 1""", (session,)).fetchone()
            done = db.execute("""SELECT steps FROM jobs WHERE session=? AND status='done' AND steps!='[]'
                AND NOT EXISTS (SELECT 1 FROM events WHERE job=jobs.id AND undone=1)
                ORDER BY created DESC LIMIT ?""", (session, 50 if learning else 1)).fetchall()
        lines = []
        if pending:
            steps = json.loads(pending["steps"])
            pos = pending["cursor"]
            state = "devam edilebilir" if pending["retryable"] else "önce sonucu kontrol et"
            tool = steps[pos]["tool"] if pos < len(steps) else "—"
            lines.append(f"{pending['status']} • {pos}/{len(steps)} • {tool} • {state} • {pending['id']}")
        if done:
            from collections import Counter
            patterns = Counter(tuple(s["tool"] for s in json.loads(row["steps"])) for row in done)
            latest = next(iter(patterns))
            lines.append("Son tamamlanan işlem • " + " → ".join(latest[:8]))
            if learning:
                for tools, count in patterns.most_common():
                    if count >= 3 and len(tools) > 1:
                        lines.append(f"Otomasyon önerisi • {count} kez • " + " → ".join(tools[:8]))
                        break
        return "\n".join(lines)[:900]

    def history(self, session):
        with self.db() as db:
            # Read the jobs and their events from the same SQLite snapshot.
            db.execute("BEGIN")
            rows = db.execute("""SELECT * FROM jobs WHERE session=?
                ORDER BY status IN ('running','queued','paused','interrupted') DESC,created DESC LIMIT 100""",
                              (session,)).fetchall()
            if not rows:
                return []
            events = {row["id"]: [] for row in rows}
            placeholders = ",".join("?" for _ in rows)
            for event in db.execute(f"""
                    SELECT job,id,tool,step_no,ok,elapsed,detail,undone,digest IS NOT NULL AS reversible
                    FROM events WHERE job IN ({placeholders}) ORDER BY job,id""", tuple(events)):
                item = dict(event)
                owner = item.pop("job")
                events[owner].append(item)
            jobs = []
            for row in rows:
                job = dict(row)
                started = self._running.get(job["id"])
                if job["status"] == "running" and started is not None:
                    job["elapsed"] += round(time.monotonic() - started, 1)
                job["usage"] = json.loads(job["usage"])
                job["steps"] = [s["tool"] for s in json.loads(job["steps"])]
                job["events"] = events[row["id"]]
                jobs.append(job)
        return jobs

    def _output(self, number):
        with self.db() as db:
            row = db.execute("""SELECT dest,digest FROM events WHERE job=? AND step_no=?
                AND ok=1 AND undone=0 AND digest IS NOT NULL ORDER BY id DESC LIMIT 1""",
                (self.current, number)).fetchone()
        if not row:
            raise ValueError("Önceki adımın doğrulanmış dosya çıktısı yok.")
        path = Path(row["dest"])
        if path.is_symlink() or not path.is_file():
            raise ValueError("Önceki adımın dosyası değişmiş veya taşınmış.")
        return path, row["digest"]

    def _step_args(self, step):
        if "from_step" not in step:
            return step["args"]
        path, digest = self._output(step["from_step"])
        if _hash(path) != digest:
            raise ValueError("Önceki adımın dosyası değişmiş veya taşınmış.")
        return {**step["args"], FILE_INPUTS[step["tool"]]: str(path)}

    def bundle(self, destination, steps, cancelled):
        from zipfile import ZipFile, ZIP_DEFLATED
        if not self.in_workflow or not self.current:
            raise ValueError("Yalnızca iş akışında kullanılabilir.")
        dest = _path(destination)
        if dest.suffix.lower() != ".zip" or os.path.lexists(dest):
            raise ValueError("Yeni bir ZIP hedefi gerekli.")
        files = [(n, *self._output(n)) for n in steps]
        if sum(path.stat().st_size for _, path, _ in files) > 2_000_000_000:
            raise ValueError("Paket boyutu sınırı aşıldı.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
            out = Path(folder) / "bundle.zip"
            with ZipFile(out, "x", ZIP_DEFLATED, compresslevel=3) as archive:
                for n, path, expected in files:
                    digest = hashlib.sha256()
                    with path.open("rb") as src, archive.open(f"{n:03}/{path.name}", "w") as dst:
                        while block := src.read(262144):
                            if cancelled and cancelled():
                                raise InterruptedError("Paketleme durduruldu.")
                            digest.update(block)
                            dst.write(block)
                    if digest.hexdigest() != expected:
                        raise ValueError(f"{n}. adımın dosyası değişmiş.")
            with ZipFile(out) as archive:
                if archive.testzip() is not None:
                    raise ValueError("ZIP doğrulanamadı.")
            if cancelled and cancelled():
                raise InterruptedError("Paketleme durduruldu.")
            if os.name == "nt":
                out.rename(dest)
            else:
                os.link(out, dest)
        return f"{len(files)} dosya doğrulandı • {dest}"

    def run_steps(self, steps, cursor, registry, confirm, cancel, progress):
        i, attempt = cursor, 0
        while i < len(steps):
            if cancel.is_set():
                return "cancelled", "Görev durduruldu."
            with self.db() as db:
                if db.execute("SELECT pause FROM jobs WHERE id=?", (self.current,)).fetchone()[0]:
                    return "paused", f"{i} adım tamamlandı."
            step = steps[i]
            try:
                args = self._step_args(step)
            except (OSError, ValueError) as exc:
                return "failed", f"{i+1}. adım • {exc}"
            label = step["tool"] + (f" · deneme {attempt + 1}/3" if attempt else "")
            progress(i + 1, len(steps), label)
            if cancel.is_set():
                return "cancelled", "Görev durduruldu."
            self._local.next_cursor = i + 1
            self._local.committed = False
            self._local.verification_error = ""
            self._local.started = False
            try:
                result = registry.execute(step["tool"], args, confirm)
            finally:
                self._local.next_cursor = None
            if self._local.verification_error:
                return "failed", f"{i+1}. adım • {self._local.verification_error}"
            if self._local.started and not self._local.committed:
                return "failed", f"{i+1}. adım kaydedilemedi. İşlem sonucunu kontrol edin."
            if isinstance(result, TransientFailure) and attempt < 2:
                attempt += 1
                if cancel.wait(0.25 * attempt):
                    return "cancelled", "Görev durduruldu."
                continue
            if failure(result):
                return ("cancelled" if cancel.is_set() else "failed"), f"{i+1}. adım • {result}"
            attempt = 0
            i += 1
            if self._local.committed:
                continue
            with self.db() as db:
                # Kayıt kancası olmayan araçlar.
                db.execute("UPDATE jobs SET cursor=?,retryable=1 WHERE id=? AND cursor=?",
                           (i, self.current, i-1))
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
        if cursor is not None:
            self._local.started = True
        expected = None
        if snapshot and name == "write_file" and isinstance(args.get("content"), str):
            prefix = (snapshot[2] or b"") if args.get("append") else b""
            payload = args["content"].replace("\n", os.linesep).encode("utf-8")
            expected = hashlib.sha256(prefix + payload).hexdigest()
        return time.monotonic(), snapshot, cursor, expected

    def after_tool(self, name, result, start):
        if not start:
            return
        started, snapshot, cursor, expected = start
        ok = not failure(result)
        detail = result[:2000] if ok and name in ("skill_tarayici_asistan", "web_search", "web_research") and self.in_workflow else ("" if ok else result[:300])
        dest = original = digest = backup = None
        if ok and snapshot:
            target, source, previous = snapshot
            if target.is_file() and not target.is_symlink() and not (source and os.path.lexists(source)):
                digest = _hash(target)
                dest = str(target)
                original = str(source) if source else None
                backup = previous
                detail = dest
            if name in ("write_file", "move_path", "workflow_bundle", "web_export", "office_batch") and (not digest or (expected and digest != expected)):
                ok = False
                dest = original = digest = backup = None
                detail = "Dosya çıktısı doğrulanamadı. Sonucu kontrol edin."
                if cursor is not None:
                    self._local.verification_error = detail
        with self.db() as db:
            db.execute("""INSERT INTO events(job,tool,ok,elapsed,detail,dest,original,digest,backup,step_no)
                           VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (self.current, name, ok, time.monotonic()-started, detail, dest, original, digest, backup, cursor))
            # Bu iki işlem yalnızca en son aşamada yeni dosyayı yayımlar.
            # Kesintiden farklı olarak, kayıtlı hata ve boş hedef güvenle sürdürülebilir.
            if (cursor is not None and not ok and snapshot and name in ("workflow_bundle", "web_export")
                    and not os.path.lexists(snapshot[0]) and not self._local.verification_error):
                db.execute("UPDATE jobs SET retryable=1 WHERE id=? AND cursor=?", (self.current, cursor - 1))
            if cursor is not None and ok:
                # Hatalı bir yazma işleminde before_tool tarafından konan engeli kaldırma.
                db.execute("UPDATE jobs SET cursor=?,retryable=1 WHERE id=? AND cursor=?",
                           (cursor, self.current, cursor - 1))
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


def _produces_file(step):
    return step["tool"] in FILE_OUTPUTS and not (
        step["tool"] == "office_batch" and step["args"].get("action") in ("products", "organize"))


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
        item = {"tool": name, "args": args}
        supplied = set(args)
        if name in ("wait_for_element", "click_element", "type_into"):
            from zyros.vision import REGIONS
            region = args.get("region", "all")
            area = args.get("area", "window")
            timeout = args.get("timeout", 8)
            if (not isinstance(args.get("target"), str) or not args["target"].strip()
                    or region not in REGIONS or area not in ("window", "screen")
                    or (area == "screen" and region != "all")
                    or type(timeout) is not int or not 1 <= timeout <= 20
                    or set(args) - set(tool.parameters["properties"])):
                raise ValueError(f"{len(parsed)+1}. adımda geçersiz ekran hedefi veya bekleme süresi.")
        if name == "workflow_bundle":
            refs = args.get("steps")
            dest = args.get("destination")
            if (not isinstance(refs, list) or not 1 <= len(refs) <= 100
                    or any(type(n) is not int or not 1 <= n <= len(parsed)
                           or not _produces_file(parsed[n-1]) for n in refs)
                    or len(set(refs)) != len(refs) or not isinstance(dest, str)
                    or Path(dest).suffix.lower() != ".zip" or set(args) != {"destination", "steps"}):
                raise ValueError("ZIP için 1–100 farklı önceki dosya adımı ve yeni hedef gerekli.")
        if "from_step" in step:
            ref = step["from_step"]
            key = FILE_INPUTS.get(name)
            if (not key or key in args or type(ref) is not int or not 1 <= ref <= len(parsed)
                    or not _produces_file(parsed[ref - 1])):
                raise ValueError(f"{len(parsed)+1}. adım için geçersiz dosya bağlantısı.")
            if name == "office_batch" and args.get("action") not in ("products", "word", "pdf_text", "pdf_table", "pdf_pages"):
                raise ValueError("Bu işlem tek dosya kabul etmiyor.")
            if name == "skill_arsiv_islem" and args.get("action") not in ("verify", "list", "read", "zip"):
                raise ValueError("Bu arşiv işlemi bağlanamaz.")
            supplied.add(key)
            item["from_step"] = ref
        if any(key not in supplied for key in tool.parameters.get("required", [])):
            raise ValueError(f"{name} parametreleri eksik.")
        if name in ("read_file", "move_path", "write_file", "list_dir", "fetch_page"):
            props = tool.parameters["properties"]
            for key, value in args.items():
                kind = props.get(key, {}).get("type")
                if (not kind or (kind == "boolean" and not isinstance(value, bool))
                        or (kind == "string" and (not isinstance(value, str) or (key != "content" and not value.strip())))):
                    raise ValueError(f"{len(parsed)+1}. adımda geçersiz parametre ({key}).")
        parsed.append(item)
    encoded = json.dumps(parsed, ensure_ascii=False, allow_nan=False)
    if len(encoded) > 512_000:
        raise ValueError("Adımlar çok büyük.")
    return json.loads(encoded)


def register_workflow(registry, dispatch, status=None, center=None):
    if center:
        registry.add(Tool("workflow_bundle", "Yalnız run_workflow içinde önceki dosya adımlarını SHA-256 ile doğrulayıp yeni ZIP oluşturur.",
                          schema({"destination": {"type": "string"}, "steps": {"type": "array",
                                  "items": {"type": "integer", "minimum": 1}, "minItems": 1, "maxItems": 100}}),
                          lambda destination, steps: center.bundle(destination, steps, registry.cancelled),
                          scan_args=True, mutating=True))
    step = schema({"tool": {"type": "string"}, "args": {"type": "object"},
                   "from_step": {"type": "integer", "minimum": 1,
                                 "description": "Önceki dosya çıktısını read_file.path, move_path.source, office_batch.path veya skill_arsiv_islem.source olarak kullan."}},
                  ["tool", "args"])
    if status:
        registry.add(Tool("workflow_status", "Bu sohbetteki son veya belirtilen iş akışının ilerlemesini getirir.",
                          schema({"job_id": {"type": "string"}}, []), status))

    def schedule(title, steps):
        job_id = dispatch(title, steps)
        return f"Görev merkezinde sıraya alındı ({job_id}). Tamamlanması bekleniyor."

    registry.add(Tool("run_workflow", "Sıralı, devam edilebilir görev planını kuyruğa alır.",
                      schema({"title": {"type": "string"}, "steps": {"type": "array", "items": step}}),
                      schedule, mutating=True))

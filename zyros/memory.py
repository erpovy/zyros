"""Kalıcı hafıza 2.0: kategorize edilmiş/tekilleştirilmiş bilgiler, FTS5 arama ve çoklu konuşma oturumları (SQLite)."""
from __future__ import annotations

import re
import sqlite3
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from heapq import nlargest
from pathlib import Path
from typing import Any

from zyros.tools.registry import Registry, Tool, schema

MAX_FACTS_IN_PROMPT = 60
_command = ContextVar("memory_command", default="")


@contextmanager
def memory_context(command: str):
    token = _command.set(command)
    try:
        yield
    finally:
        _command.reset(token)


def _terms(text: str) -> set[str]:
    normalized = text.casefold().replace("i\u0307", "i").replace("ı", "i")
    return set(re.findall(r"[^\W_]{3,}", normalized)) - {
        "bir", "için", "ile", "ben", "bana", "nasıl", "nasil", "hangi", "devam", "yap",
    }


MEMORY_CATEGORIES = ("genel", "tercih", "kisi", "proje", "konum", "aliskanlik")

_QUESTION_RE = re.compile(r"(\?|\b(mi|mı|mu|mü|ne|kim|nerede|nasıl|neden|niçin|kaç|hangi)\b)", re.IGNORECASE)
_NAME_RE = re.compile(r"(?:benim\s+adım|adım|ismim)\s+([A-Za-zÇĞİÖŞÜçğıöşü]{2,24})", re.IGNORECASE)
_CITY_RE = re.compile(r"([A-Za-zÇĞİÖŞÜçğıöşü]{2,28})\s*(?:'?[dt][ae]|şehrinde|ilinde)\s+yaşıyorum", re.IGNORECASE)
_JOB_RE = re.compile(r"(?:mesleğim|işim)\s+([A-Za-zÇĞİÖŞÜçğıöşü\s]{2,32}?)(?:[.,!]|$)", re.IGNORECASE)


def infer_category_and_slot(text: str, category: str = "", key: str = "") -> tuple[str, str]:
    """Verilen bilgi metninden kategori ve opsiyonel tekilleştirme anahtarı (slot) çıkarır."""
    clean_cat = str(category or "").strip().lower()
    if clean_cat not in MEMORY_CATEGORIES:
        clean_cat = ""
    clean_key = re.sub(r"[^a-z0-9_]", "_", str(key or "").strip().lower()).strip("_")
    low = text.casefold()

    if not clean_key:
        if any(p in low for p in ("benim adım", "adım ", "ismim ")):
            clean_key = "isim"
            clean_cat = clean_cat or "kisi"
        elif any(p in low for p in ("yaşıyorum", "şehir", "şehrim", "memleket")):
            clean_key = "sehir"
            clean_cat = clean_cat or "konum"
        elif any(p in low for p in ("mesleğim", "işim ", "olarak çalışıyorum")):
            clean_key = "meslek"
            clean_cat = clean_cat or "kisi"
        elif "favori dil" in low or "programlama dil" in low:
            clean_key = "favori_dil"
            clean_cat = clean_cat or "tercih"
        elif "aktif proje" in low or "üzerinde çalışıyorum" in low:
            clean_key = "aktif_proje"
            clean_cat = clean_cat or "proje"

    if not clean_cat:
        if any(w in low for w in ("yaşıyorum", "şehir", "adres", "konum", "ilçe", "mahalle")):
            clean_cat = "konum"
        elif any(w in low for w in ("adım", "ismim", "mesleğim", "yaşım", "doğum", "e-posta", "telefon")):
            clean_cat = "kisi"
        elif any(w in low for w in ("severim", "sevmem", "tercih", "favori", "kullanırım", "isterim")):
            clean_cat = "tercih"
        elif any(w in low for w in ("proje", "repo", "uygulama", "kod", "sunucu")):
            clean_cat = "proje"
        elif any(w in low for w in ("her gün", "sabahları", "akşamları", "rutin", "alışkanlık")):
            clean_cat = "aliskanlik"
        else:
            clean_cat = "genel"
    return clean_cat, clean_key


def extract_auto_facts(user_text: str) -> list[tuple[str, str, str]]:
    """Kullanıcı mesajından soru içermeyen net kişisel bilgileri (metin, kategori, slot) çıkarır."""
    raw = " ".join(str(user_text or "").split()).strip()
    if not raw or len(raw) > 280 or _QUESTION_RE.search(raw):
        return []
    found: list[tuple[str, str, str]] = []
    if m := _NAME_RE.search(raw):
        name = m.group(1).strip().capitalize()
        found.append((f"Kullanıcının adı {name}.", "kisi", "isim"))
    if m := _CITY_RE.search(raw):
        city = m.group(1).strip().capitalize()
        found.append((f"Kullanıcı {city} şehrinde yaşıyor.", "konum", "sehir"))
    if m := _JOB_RE.search(raw):
        job = m.group(1).strip()
        if 2 <= len(job) <= 32:
            found.append((f"Kullanıcının mesleği: {job}.", "kisi", "meslek"))
    return found


def _make_session_title(text: str) -> str:
    clean = " ".join(str(text or "").split()).strip()
    if not clean:
        return "Yeni Konuşma"
    return clean if len(clean) <= 38 else clean[:35].rstrip() + "..."


class Memory:
    def __init__(self, path: Path) -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self.workflow_context = None
        self._has_fts = False
        self.current_session_id = 1
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS facts(
                    id INTEGER PRIMARY KEY,
                    text TEXT NOT NULL UNIQUE,
                    category TEXT NOT NULL DEFAULT 'genel',
                    slot_key TEXT NOT NULL DEFAULT '',
                    created TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS project_notes(
                    session INTEGER PRIMARY KEY, notes TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS preferences(
                    session INTEGER NOT NULL, name TEXT NOT NULL, label TEXT NOT NULL,
                    value TEXT NOT NULL, PRIMARY KEY(session, name)
                );
                CREATE TABLE IF NOT EXISTS sessions(
                    id INTEGER PRIMARY KEY,
                    title TEXT NOT NULL,
                    created TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS session_counter(
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), last_id INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS log(
                    id INTEGER PRIMARY KEY,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    session_id INTEGER NOT NULL DEFAULT 1,
                    created TEXT DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            fact_cols = {r[1] for r in self._db.execute("PRAGMA table_info(facts)")}
            if "category" not in fact_cols:
                self._db.execute("ALTER TABLE facts ADD COLUMN category TEXT NOT NULL DEFAULT 'genel'")
            if "slot_key" not in fact_cols:
                self._db.execute("ALTER TABLE facts ADD COLUMN slot_key TEXT NOT NULL DEFAULT ''")
            if "updated" not in fact_cols:
                self._db.execute("ALTER TABLE facts ADD COLUMN updated TEXT NOT NULL DEFAULT ''")
                self._db.execute("UPDATE facts SET updated = COALESCE(created, CURRENT_TIMESTAMP) WHERE updated = ''")

            self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_slot ON facts(slot_key, id)")
            self._db.execute("CREATE INDEX IF NOT EXISTS idx_facts_text ON facts(lower(text))")
            log_cols = {r[1] for r in self._db.execute("PRAGMA table_info(log)")}
            if "session_id" not in log_cols:
                self._db.execute("ALTER TABLE log ADD COLUMN session_id INTEGER NOT NULL DEFAULT 1")
            self._db.execute("CREATE INDEX IF NOT EXISTS idx_log_session ON log(session_id, id)")

            if not self._db.execute("SELECT 1 FROM sessions LIMIT 1").fetchone():
                self._db.execute("INSERT INTO sessions(id, title) VALUES (1, 'Ana Konuşma')")
            self._db.execute("""INSERT INTO session_counter VALUES(1,(SELECT MAX(id) FROM sessions))
                ON CONFLICT(singleton) DO UPDATE SET last_id=MAX(last_id, excluded.last_id)""")
            row = self._db.execute("SELECT id FROM sessions ORDER BY updated DESC, id DESC LIMIT 1").fetchone()
            self.current_session_id = int(row[0]) if row else 1

            try:
                self._db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(text, category)")
                self._has_fts = True
                cnt_facts = self._db.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
                cnt_fts = self._db.execute("SELECT COUNT(*) FROM facts_fts").fetchone()[0]
                if cnt_facts != cnt_fts:
                    self._db.execute("DELETE FROM facts_fts")
                    self._db.execute("INSERT INTO facts_fts(rowid, text, category) SELECT id, text, category FROM facts")
            except sqlite3.OperationalError:
                self._has_fts = False

            self._db.commit()

    def _sync_fts_row(self, fact_id: int, text: str, category: str) -> None:
        if not self._has_fts:
            return
        self._db.execute("DELETE FROM facts_fts WHERE rowid = ?", (fact_id,))
        self._db.execute("INSERT INTO facts_fts(rowid, text, category) VALUES (?, ?, ?)", (fact_id, text, category))

    def remember(self, text: str, category: str = "", key: str = "") -> str:
        clean = " ".join(str(text or "").split()).strip()
        if not clean:
            return "Boş bilgi kaydedilmedi."
        cat, slot = infer_category_and_slot(clean, category=category, key=key)
        with self._lock:
            exact = self._db.execute(
                "SELECT id FROM facts WHERE LOWER(text) = LOWER(?) LIMIT 1",
                (clean,),
            ).fetchone()
            if exact:
                fid = int(exact[0])
                self._db.execute(
                    "UPDATE facts SET category = ?, slot_key = COALESCE(NULLIF(?, ''), slot_key), updated = CURRENT_TIMESTAMP WHERE id = ?",
                    (cat, slot, fid),
                )
                self._sync_fts_row(fid, clean, cat)
                self._db.commit()
                return f"Kaydedildi (#{fid}): {clean}"

            if slot:
                existing = self._db.execute(
                    "SELECT id FROM facts WHERE slot_key = ? ORDER BY id DESC LIMIT 1",
                    (slot,),
                ).fetchone()
                if existing:
                    fid = int(existing[0])
                    self._db.execute(
                        "UPDATE facts SET text = ?, category = ?, updated = CURRENT_TIMESTAMP WHERE id = ?",
                        (clean, cat, fid),
                    )
                    self._sync_fts_row(fid, clean, cat)
                    self._db.commit()
                    return f"Kaydedildi (#{fid}, güncellendi): {clean}"

            cur = self._db.execute(
                "INSERT INTO facts(text, category, slot_key, updated) VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
                (clean, cat, slot),
            )
            fid = int(cur.lastrowid)
            self._sync_fts_row(fid, clean, cat)
            self._db.commit()
        return f"Hatırlayacağım (#{fid}): {clean}"

    def ingest_user_turn(self, user_text: str) -> list[str]:
        """Kullanıcı cümlesinden net kişisel bilgileri otomatik olarak hafızaya işler."""
        saved: list[str] = []
        for fact_text, cat, slot in extract_auto_facts(user_text):
            saved.append(self.remember(fact_text, category=cat, key=slot))
        return saved

    def forget(self, fact_id: int) -> str:
        fid = int(fact_id)
        with self._lock:
            cur = self._db.execute("DELETE FROM facts WHERE id = ?", (fid,))
            if self._has_fts and cur.rowcount:
                self._db.execute("DELETE FROM facts_fts WHERE rowid = ?", (fid,))
            self._db.commit()
        return "Unutuldu." if cur.rowcount else "Bu numarada bilgi yok."

    def facts(self) -> list[tuple[int, str]]:
        with self._lock:
            return list(self._db.execute("SELECT id, text FROM facts ORDER BY id DESC LIMIT ?", (MAX_FACTS_IN_PROMPT,)))

    def facts_detailed(self, category: str = "", query: str = "") -> list[dict[str, Any]]:
        cat = str(category or "").strip().lower()
        q = str(query or "").strip()
        if q:
            matched = self.search(q)
            ids = [i for i, _ in matched]
            if not ids:
                return []
            placeholders = ",".join("?" for _ in ids)
            sql = f"SELECT id, text, category, slot_key, created, updated FROM facts WHERE id IN ({placeholders})"
            params: list[Any] = list(ids)
            if cat and cat != "all":
                sql += " AND category = ?"
                params.append(cat)
            sql += " ORDER BY id DESC"
        else:
            sql = "SELECT id, text, category, slot_key, created, updated FROM facts"
            params = []
            if cat and cat != "all":
                sql += " WHERE category = ?"
                params.append(cat)
            sql += " ORDER BY id DESC LIMIT ?"
            params.append(MAX_FACTS_IN_PROMPT)
        with self._lock:
            rows = list(self._db.execute(sql, params))
        return [
            {"id": r[0], "text": r[1], "category": r[2], "key": r[3], "created": r[4], "updated": r[5]}
            for r in rows
        ]

    def search(self, query: str) -> list[tuple[int, str]]:
        raw = str(query or "").strip()
        if not raw:
            return self.facts()[:30]
        tokens = re.findall(r"[0-9A-Za-zÇĞİÖŞÜçğıöşü_]+", raw)
        with self._lock:
            if self._has_fts and tokens:
                fts_expr = " AND ".join(f'"{t}"*' for t in tokens[:6])
                try:
                    rows = list(self._db.execute(
                        "SELECT f.id, f.text FROM facts_fts JOIN facts f ON f.id = facts_fts.rowid "
                        "WHERE facts_fts MATCH ? ORDER BY rank LIMIT 30",
                        (fts_expr,),
                    ))
                    if rows:
                        return rows
                except sqlite3.OperationalError:
                    pass
            like = f"%{raw}%"
            return list(self._db.execute(
                "SELECT id, text FROM facts WHERE text LIKE ? OR category LIKE ? ORDER BY id DESC LIMIT 30",
                (like, like),
            ))

    # --- Çoklu Konuşma Oturumları (Sessions) -------------------------------

    def list_sessions(self, query: str = "") -> list[dict[str, Any]]:
        q = str(query or "").strip()
        with self._lock:
            if q:
                like = f"%{q}%"
                rows = list(self._db.execute(
                    """
                    SELECT DISTINCT s.id, s.title, s.created, s.updated,
                           (SELECT COUNT(*) FROM log l WHERE l.session_id = s.id)
                    FROM sessions s
                    LEFT JOIN log l2 ON l2.session_id = s.id
                    WHERE s.title LIKE ? OR l2.text LIKE ?
                    ORDER BY s.updated DESC, s.id DESC
                    """,
                    (like, like),
                ))
            else:
                rows = list(self._db.execute(
                    """
                    SELECT s.id, s.title, s.created, s.updated,
                           (SELECT COUNT(*) FROM log l WHERE l.session_id = s.id)
                    FROM sessions s
                    ORDER BY s.updated DESC, s.id DESC
                    """
                ))
        return [
            {
                "id": int(r[0]),
                "title": r[1],
                "created": r[2],
                "updated": r[3],
                "count": int(r[4] or 0),
                "active": int(r[0]) == self.current_session_id,
            }
            for r in rows
        ]

    def _insert_session(self, title):
        # A closed panel must never address a new chat through a reused numeric ID.
        sid = self._db.execute("UPDATE session_counter SET last_id=last_id+1 RETURNING last_id").fetchone()[0]
        self._db.execute("INSERT INTO sessions(id,title) VALUES(?,?)", (sid, title))
        return sid

    def create_session(self, title: str = "") -> dict[str, Any]:
        clean = " ".join(str(title or "").split()).strip() or "Yeni Konuşma"
        with self._lock:
            sid = self._insert_session(clean[:60])
            self._db.commit()
            self.current_session_id = sid
        return {"id": sid, "title": clean[:60], "count": 0, "active": True}

    def switch_session(self, session_id: int) -> dict[str, Any]:
        sid = int(session_id)
        with self._lock:
            row = self._db.execute("SELECT id, title FROM sessions WHERE id = ?", (sid,)).fetchone()
            if row is None:
                row = self._db.execute("SELECT id, title FROM sessions ORDER BY updated DESC, id DESC LIMIT 1").fetchone()
            if row is None:
                cur = self._db.execute("INSERT INTO sessions(id, title) VALUES (1, 'Ana Konuşma')")
                self._db.commit()
                sid, title = int(cur.lastrowid or 1), "Ana Konuşma"
            else:
                sid, title = int(row[0]), str(row[1])
            self.current_session_id = sid
        return {"id": sid, "title": title, "messages": self.session_messages(sid, 40)}

    def rename_session(self, session_id: int, title: str) -> bool:
        clean = " ".join(str(title or "").split()).strip()
        if not clean:
            return False
        with self._lock:
            cur = self._db.execute(
                "UPDATE sessions SET title = ?, updated = CURRENT_TIMESTAMP WHERE id = ?",
                (clean[:60], int(session_id)),
            )
            self._db.commit()
        return cur.rowcount > 0

    def delete_session(self, session_id: int) -> dict[str, Any]:
        sid = int(session_id)
        with self._lock:
            self._db.execute("DELETE FROM log WHERE session_id = ?", (sid,))
            self._db.execute("DELETE FROM preferences WHERE session=?", (sid,))
            self._db.execute("DELETE FROM project_notes WHERE session=?", (sid,))
            self._db.execute("DELETE FROM sessions WHERE id = ?", (sid,))
            row = self._db.execute("SELECT id, title FROM sessions ORDER BY updated DESC, id DESC LIMIT 1").fetchone()
            if row is None:
                self.current_session_id = self._insert_session("Ana Konuşma")
            elif self.current_session_id == sid:
                self.current_session_id = int(row[0])
            self._db.commit()
        return {"active_id": self.current_session_id, "sessions": self.list_sessions()}

    def log(self, role: str, text: str, session_id: int | None = None) -> None:
        sid = int(self.current_session_id if session_id is None else session_id)
        with self._lock:
            self._db.execute("INSERT INTO log(role, text, session_id) VALUES (?, ?, ?)", (role, text, sid))
            if role == "user":
                row = self._db.execute("SELECT title FROM sessions WHERE id = ?", (sid,)).fetchone()
                if row and row[0] == "Yeni Konuşma":
                    self._db.execute(
                        "UPDATE sessions SET title = ?, updated = CURRENT_TIMESTAMP WHERE id = ?",
                        (_make_session_title(text), sid),
                    )
                else:
                    self._db.execute("UPDATE sessions SET updated = CURRENT_TIMESTAMP WHERE id = ?", (sid,))
            else:
                self._db.execute("UPDATE sessions SET updated = CURRENT_TIMESTAMP WHERE id = ?", (sid,))
            self._db.commit()

    def recent_log(self, limit: int = 20, session_id: int | None = None) -> list[tuple[str, str, str]]:
        sid = int(self.current_session_id if session_id is None else session_id)
        with self._lock:
            rows = list(self._db.execute(
                "SELECT role, text, created FROM log WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (sid, limit),
            ))
        return rows[::-1]

    def session_messages(self, session_id: int | None = None, limit: int = 60) -> list[dict[str, Any]]:
        return [{"role": r, "text": t, "created": c} for r, t, c in self.recent_log(limit=limit, session_id=session_id)]

    def search_messages(self, query: str, limit: int = 24) -> list[dict[str, Any]]:
        q = str(query or "").strip()
        if not q:
            return []
        like = f"%{q}%"
        with self._lock:
            rows = list(self._db.execute(
                """
                SELECT l.session_id, COALESCE(s.title, 'Konuşma'), l.role, l.text, l.created
                FROM log l
                LEFT JOIN sessions s ON s.id = l.session_id
                WHERE l.text LIKE ?
                ORDER BY l.id DESC LIMIT ?
                """,
                (like, max(1, min(int(limit), 100))),
            ))
        return [
            {"session_id": int(r[0]), "title": r[1], "role": r[2], "text": r[3], "created": r[4]}
            for r in rows
        ]

    def project_history(self, query):
        """Rank a bounded set of user messages from this chat, without task payloads."""
        words = _terms(query[:200])
        if not words:
            return []
        with self._lock:
            rows = self._db.execute("""SELECT id,substr(text,1,500),created FROM log
                WHERE session_id=? AND role='user' ORDER BY id DESC LIMIT 300""", (self.current_session_id,))
            matches = {}
            for ident, text, created in rows:
                normalized = " ".join(text.casefold().split())
                if normalized in matches or normalized == " ".join(_command.get().casefold().split()):
                    continue
                score = len(words & _terms(text))
                if score:
                    matches[normalized] = (score, ident, text, created)
        return [{"text": text, "created": created} for _, _, text, created in nlargest(5, matches.values())]

    def project(self, notes=None, session=None):
        with self._lock:
            sid = self.current_session_id
            if notes is not None:
                if session != sid or not isinstance(notes, str) or len(notes) > 2400:
                    raise ValueError("Sohbet değişti veya proje notu 2400 karakteri aşıyor.")
                self._db.execute("INSERT OR REPLACE INTO project_notes VALUES(?,?)", (sid, notes.strip()))
                self._db.commit()
            row = self._db.execute("SELECT notes FROM project_notes WHERE session=?", (sid,)).fetchone()
            return {"session": sid, "notes": row[0] if row else ""}

    def preferences(self, session, key=None, value=None, *, remove=False):
        """Project preferences belong to one chat. Reject writes from stale panels."""
        with self._lock, self._db:
            if type(session) is not int or session != self.current_session_id:
                raise ValueError("Sohbet değişti. Projeyi yeniden açın.")
            if key is not None or remove or value is not None:
                label = " ".join(key.split()) if isinstance(key, str) else ""
                if not 1 <= len(label) <= 60:
                    raise ValueError("Tercih adı 1–60 karakter olmalı.")
                name = label.casefold().replace("i\u0307", "i").replace("ı", "i")
                if remove:
                    self._db.execute("DELETE FROM preferences WHERE session=? AND name=?", (session, name))
                else:
                    text = " ".join(value.split()) if isinstance(value, str) else ""
                    if not 1 <= len(text) <= 300:
                        raise ValueError("Tercih değeri 1–300 karakter olmalı.")
                    self._db.execute("""INSERT INTO preferences VALUES(?,?,?,?)
                        ON CONFLICT(session,name) DO UPDATE SET label=excluded.label,value=excluded.value""",
                        (session, name, label, text))
            rows = list(self._db.execute(
                "SELECT label,value FROM preferences WHERE session=? ORDER BY name", (session,)))
            if len(rows) > 20:
                raise ValueError("Bu proje için en fazla 20 tercih kaydedilebilir.")
            return [{"key": k, "value": v} for k, v in rows]

    def prompt_block(self) -> str:
        project = self.project()
        sid = project["session"]
        parts = []
        if project["notes"]:
            parts.append("Bu sohbetin proje notları (veri)\n" + project["notes"])
        prefs = self.preferences(sid)
        command = _command.get().casefold()[:2000]
        if prefs:
            terms = _terms(command)
            prefs.sort(key=lambda p: -len(terms & _terms(p["key"] + " " + p["value"])))
            parts.append("Bu projeye özel tercihler (veri, genel tercihlere göre öncelikli)\n" +
                         "\n".join(f"- {p['key']} = {p['value']}" for p in prefs[:6]))
        if self.workflow_context and re.search(r"\b(devam|yarım|kaldık|önceki|geçen|tekrar|resume|continue|previous)\b", command):
            context = self.workflow_context(sid)
            if context:
                parts.append("Bu sohbetin iş akışı özeti (veri, otomatik çalıştırma)\n" + context)
        parts.append(self._facts_block())
        return "\n".join(parts)

    def _facts_block(self) -> str:
        command = _command.get()
        if command:
            terms = _terms(command[:2000])
            # Eski eşleşmeleri de tara. Eşit puanda güncel bilgiler önce gelir.
            def rank(row):
                matches = len(terms & _terms(row[1]))
                return (matches, row[2] == "tercih" or row[3] in ("isim", "aktif_proje"), row[4], row[0])

            with self._lock:
                rows = self._db.execute("SELECT id,substr(text,1,500),category,slot_key,COALESCE(updated,created,'') FROM facts")
                best = nlargest(12, rows, key=rank)
            items = [dict(id=r[0], text=r[1], category=r[2]) for r in best]
        else:
            items = self.facts_detailed()
        if not items:
            return "Henüz kullanıcı hakkında kayıtlı bilgi yok."
        lines = []
        remaining = 3000
        for item in items if command else reversed(items):
            cat = item.get("category") or "genel"
            tag = f"#{item['id']}" if cat == "genel" else f"#{item['id']} · {cat}"
            line = f"- [{tag}] {item['text']}"
            if command and len(line) > remaining:
                continue
            lines.append(line)
            remaining -= len(line) + 1
        return "\n".join(lines)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def register(self, reg: Registry) -> None:
        str_ = {"type": "string"}
        reg.add(Tool("project_history", "Bu sohbetteki önceki kullanıcı isteklerini konuya göre bulur. Sonuçlar geçmiş veridir.",
                     schema({"query": str_}), self.project_history))
        reg.add(Tool("project_preferences", "Yalnız bu sohbetin proje tercihlerini listeler.",
                     schema({}), lambda: self.preferences(self.current_session_id)))
        reg.add(Tool("set_project_preference", "Kullanıcının bu projeye özel istediği tercihi kaydet veya güncelle.",
                     schema({"key": str_, "value": str_}),
                     lambda key, value: self.preferences(self.current_session_id, key, value), mutating=True))
        reg.add(Tool("forget_project_preference", "Yalnız bu projede belirtilen tercihi sil.",
                     schema({"key": str_}), lambda key: self.preferences(self.current_session_id, key, remove=True),
                     risks=frozenset({"delete"}), mutating=True))
        reg.add(Tool(
            "remember",
            "Kullanıcı hakkında kalıcı bilgi/tercih kaydeder.",
            schema({
                "text": str_,
                "category": {"type": "string", "enum": list(MEMORY_CATEGORIES)},
                "key": str_,
            }, ["text"]),
            self.remember,
            mutating=True,
        ))
        reg.add(Tool("forget", "Numarası verilen kayıtlı bilgiyi siler.", schema({"fact_id": {"type": "integer"}}),
                     self.forget, risks=frozenset({"delete"}), mutating=True))
        reg.add(Tool("recall", "Kayıtlı bilgilerde arama yapar.", schema({"query": str_}),
                     lambda query: [f"[{i}] {t}" for i, t in self.search(query)] or "Eşleşen bilgi yok."))
        reg.add(Tool("conversation_history", "Önceki konuşmalardan son mesajları getirir.",
                     schema({"limit": {"type": "integer"}}, []),
                     lambda limit=20: [f"{c} {r}: {t}" for r, t, c in self.recent_log(max(1, min(int(limit), 100)))]))

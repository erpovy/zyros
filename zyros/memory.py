"""Kalıcı hafıza: kullanıcı hakkında öğrenilen bilgiler ve konuşma günlüğü (SQLite)."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from zyros.tools.registry import Registry, Tool, schema

MAX_FACTS_IN_PROMPT = 60


class Memory:
    def __init__(self, path: Path) -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS facts(
                id INTEGER PRIMARY KEY, text TEXT NOT NULL UNIQUE,
                created TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS log(
                id INTEGER PRIMARY KEY, role TEXT NOT NULL, text TEXT NOT NULL,
                created TEXT DEFAULT CURRENT_TIMESTAMP);
            """
        )

    def remember(self, text: str) -> str:
        text = text.strip()
        if not text:
            return "Boş bilgi kaydedilmedi."
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO facts(text) VALUES (?)", (text,))
            self._db.commit()
        return f"Hatırlayacağım: {text}"

    def forget(self, fact_id: int) -> str:
        with self._lock:
            cur = self._db.execute("DELETE FROM facts WHERE id = ?", (int(fact_id),))
            self._db.commit()
        return "Unutuldu." if cur.rowcount else "Bu numarada bilgi yok."

    def facts(self) -> list[tuple[int, str]]:
        with self._lock:
            return list(self._db.execute("SELECT id, text FROM facts ORDER BY id DESC LIMIT ?", (MAX_FACTS_IN_PROMPT,)))

    def search(self, query: str) -> list[tuple[int, str]]:
        like = f"%{query.strip()}%"
        with self._lock:
            return list(self._db.execute("SELECT id, text FROM facts WHERE text LIKE ? ORDER BY id DESC LIMIT 30", (like,)))

    def log(self, role: str, text: str) -> None:
        with self._lock:
            self._db.execute("INSERT INTO log(role, text) VALUES (?, ?)", (role, text))
            self._db.commit()

    def recent_log(self, limit: int = 20) -> list[tuple[str, str, str]]:
        with self._lock:
            rows = list(self._db.execute("SELECT role, text, created FROM log ORDER BY id DESC LIMIT ?", (limit,)))
        return rows[::-1]

    def prompt_block(self) -> str:
        facts = self.facts()
        if not facts:
            return "Henüz kullanıcı hakkında kayıtlı bilgi yok."
        return "\n".join(f"- [{i}] {t}" for i, t in reversed(facts))

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def register(self, reg: Registry) -> None:
        str_ = {"type": "string"}
        reg.add(Tool("remember", "Kullanıcı hakkında kalıcı bir bilgi/tercih kaydeder (isim, sık kullanılan klasör, alışkanlık). "
                     "Kullanıcı kendinden bahsettiğinde veya bir tercih belirttiğinde kendiliğinden kullan.",
                     schema({"text": str_}), self.remember, mutating=True))
        reg.add(Tool("forget", "Numarası verilen kayıtlı bilgiyi siler.", schema({"fact_id": {"type": "integer"}}),
                     self.forget, risks=frozenset({"delete"}), mutating=True))
        reg.add(Tool("recall", "Kayıtlı bilgilerde arama yapar.", schema({"query": str_}),
                     lambda query: [f"[{i}] {t}" for i, t in self.search(query)] or "Eşleşen bilgi yok."))
        reg.add(Tool("conversation_history", "Önceki konuşmalardan son mesajları getirir.",
                     schema({"limit": {"type": "integer"}}, []),
                     lambda limit=20: [f"{c} {r}: {t}" for r, t, c in self.recent_log(max(1, min(int(limit), 100)))]))

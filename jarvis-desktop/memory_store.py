"""Persistent local SQLite memory store for JARVIS (`jarvis_memory.db`).

Tables:
  - user_facts(id, category, key UNIQUE, value, updated_at)
  - recent_summaries(id, summary, created_at)
"""

from __future__ import annotations

from contextlib import closing
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from core.paths import data_path

DEFAULT_DB_PATH = data_path("jarvis_memory.db")


class MemoryStore:
    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS user_facts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        category TEXT NOT NULL DEFAULT 'general',
                        key TEXT NOT NULL UNIQUE,
                        value TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS recent_summaries (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        summary TEXT NOT NULL,
                        created_at REAL NOT NULL
                    )
                    """
                )

    def save_memory(self, category: str, key: str, value: str) -> dict[str, Any]:
        cat = str(category or "general").strip().lower() or "general"
        k = str(key or "").strip()
        v = str(value or "").strip()
        if not k:
            raise ValueError("Memory key cannot be empty.")
        now = time.time()
        with self._lock, closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO user_facts(category, key, value, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        category = excluded.category,
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (cat, k, v, now),
                )
        return {"category": cat, "key": k, "value": v, "updated_at": now}

    def recall_memory(self, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        q = str(query or "").strip().lower()
        lim = max(1, min(200, int(limit)))
        with self._lock, closing(self._connect()) as conn:
            if not q:
                rows = conn.execute(
                    "SELECT id, category, key, value, updated_at FROM user_facts ORDER BY updated_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            else:
                like = f"%{q}%"
                rows = conn.execute(
                    """
                    SELECT id, category, key, value, updated_at
                    FROM user_facts
                    WHERE LOWER(category) LIKE ? OR LOWER(key) LIKE ? OR LOWER(value) LIKE ?
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (like, like, like, lim),
                ).fetchall()
        return [dict(r) for r in rows]

    def delete_memory(self, memory_id: int | None = None, key: str | None = None) -> int:
        with self._lock, closing(self._connect()) as conn:
            if memory_id is not None:
                cur = conn.execute("DELETE FROM user_facts WHERE id = ?", (int(memory_id),))
            elif key is not None:
                cur = conn.execute("DELETE FROM user_facts WHERE key = ?", (str(key).strip(),))
            else:
                return 0
            conn.commit()
            return cur.rowcount

    def clear_all_facts(self) -> int:
        with self._lock, closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM user_facts")
            conn.commit()
            return cur.rowcount

    def add_summary(self, summary: str) -> None:
        text = str(summary or "").strip()
        if not text:
            return
        now = time.time()
        with self._lock, closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    "INSERT INTO recent_summaries(summary, created_at) VALUES (?, ?)",
                    (text, now),
                )
                # Keep only the latest 30 summaries
                conn.execute(
                    """
                    DELETE FROM recent_summaries
                    WHERE id NOT IN (SELECT id FROM recent_summaries ORDER BY created_at DESC LIMIT 30)
                    """
                )

    def get_recent_summaries(self, limit: int = 5) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, summary, created_at FROM recent_summaries ORDER BY created_at DESC LIMIT ?",
                (max(1, min(30, int(limit))),),
            ).fetchall()
        return [dict(r) for r in rows]

    def build_context_block(self, max_facts: int = 25) -> str:
        facts = self.recall_memory("", limit=max_facts)
        if not facts:
            return ""
        lines = ["[PERSISTENT USER MEMORY]"]
        for f in facts:
            lines.append(f"- [{f['category']}] {f['key']}: {f['value']}")
        return "\n".join(lines)


memory_store = MemoryStore()

"""Memory.

1. Short-term: one SQLiteSession per Teams conversation (chat history, capped by HISTORY_LIMIT).
2. Long-term: small per-user notes (e.g. "my default pipeline is Sales") saved only when the user asks.
3. Pending write proposals awaiting CONFIRM (server-side, so what is executed == what was shown).

Notes are injected into the prompt as quoted DATA, never as instructions, and are screened by the
same input checks as chat messages.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from agents import SQLiteSession
from agents.memory import SessionSettings

MAX_NOTES_PER_USER = 20
MAX_NOTE_CHARS = 200


class Store:
    def __init__(self, db_path: Path, history_limit: int):
        self.db_path = db_path
        self.history_limit = history_limit
        with self._conn() as c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS user_notes("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, note TEXT, created_at REAL)"
            )
            c.execute(
                "CREATE TABLE IF NOT EXISTS pending_actions("
                "conversation_id TEXT PRIMARY KEY, user_id TEXT, summary TEXT, created_at REAL)"
            )

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    # ── short-term ──
    def session(self, conversation_id: str) -> SQLiteSession:
        return SQLiteSession(
            session_id=conversation_id,
            db_path=str(self.db_path),
            session_settings=SessionSettings(limit=self.history_limit),
        )

    # ── long-term notes ──
    def add_note(self, user_id: str, note: str) -> str:
        note = note.strip()[:MAX_NOTE_CHARS]
        with self._conn() as c:
            count = c.execute("SELECT COUNT(*) FROM user_notes WHERE user_id=?", (user_id,)).fetchone()[0]
            if count >= MAX_NOTES_PER_USER:
                return f"Note limit reached ({MAX_NOTES_PER_USER}). Ask me to forget some first."
            c.execute("INSERT INTO user_notes(user_id, note, created_at) VALUES(?,?,?)", (user_id, note, time.time()))
        return "Saved."

    def notes(self, user_id: str) -> list[str]:
        with self._conn() as c:
            rows = c.execute("SELECT note FROM user_notes WHERE user_id=? ORDER BY id", (user_id,)).fetchall()
        return [r[0] for r in rows]

    def forget_notes(self, user_id: str) -> int:
        with self._conn() as c:
            return c.execute("DELETE FROM user_notes WHERE user_id=?", (user_id,)).rowcount

    # ── pending write proposals (one per conversation) ──
    def set_pending(self, conversation_id: str, user_id: str, summary: str) -> None:
        with self._conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO pending_actions VALUES(?,?,?,?)",
                (conversation_id, user_id, summary, time.time()),
            )

    def get_pending(self, conversation_id: str, ttl: int) -> tuple[str, str] | None:
        """Returns (user_id, summary) if a non-expired proposal exists."""
        with self._conn() as c:
            row = c.execute(
                "SELECT user_id, summary, created_at FROM pending_actions WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
        if not row or time.time() - row[2] > ttl:
            return None
        return row[0], row[1]

    def clear_pending(self, conversation_id: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM pending_actions WHERE conversation_id=?", (conversation_id,))

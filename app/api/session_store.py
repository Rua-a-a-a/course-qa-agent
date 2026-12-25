"""User-scoped SQLite implementation of ConversationAgent's SessionStore protocol."""
from __future__ import annotations

import re
from uuid import uuid4

from app.database import connect_db


class SQLiteSessionStore:
    def __init__(self, user_id: int, *, max_turns: int = 6, max_message_chars: int = 4000, max_history_chars: int = 12000):
        self.user_id = int(user_id)
        self.max_turns = max_turns
        self.max_message_chars = max_message_chars
        self.max_history_chars = max_history_chars
        self.last_assistant_message_id: int | None = None

    def get_or_create(self, session_id: str | None = None) -> str:
        if session_id is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
            raise ValueError("Invalid session_id")
        conn = connect_db()
        try:
            if session_id is not None:
                row = conn.execute(
                    "SELECT id FROM sessions WHERE id = ? AND user_id = ?",
                    (session_id, self.user_id),
                ).fetchone()
                if row is None:
                    raise KeyError("Session not found")
                return session_id
            sid = uuid4().hex
            conn.execute(
                "INSERT INTO sessions(id, user_id, title) VALUES (?, ?, '新会话')",
                (sid, self.user_id),
            )
            conn.commit()
            return sid
        finally:
            conn.close()

    def get_history(self, session_id: str) -> list[dict[str, str]]:
        conn = connect_db()
        try:
            owned = conn.execute(
                "SELECT 1 FROM sessions WHERE id = ? AND user_id = ?",
                (session_id, self.user_id),
            ).fetchone()
            if owned is None:
                raise KeyError("Session not found")
            rows = conn.execute(
                "SELECT role, content FROM messages WHERE session_id = ? AND role IN ('user','assistant') ORDER BY id DESC LIMIT ?",
                (session_id, self.max_turns * 2),
            ).fetchall()
            history = [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]
            while len(history) > 2 and sum(len(item["content"]) for item in history) > self.max_history_chars:
                del history[:2]
            return history
        finally:
            conn.close()

    def append_turn(self, session_id: str, question: str, answer: str) -> None:
        question = str(question)
        answer = str(answer)
        if len(question) > self.max_message_chars:
            question = question[:self.max_message_chars] + "\n[内容已截断]"
        if len(answer) > self.max_message_chars:
            answer = answer[:self.max_message_chars] + "\n[内容已截断]"
        conn = connect_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT title FROM sessions WHERE id = ? AND user_id = ?",
                (session_id, self.user_id),
            ).fetchone()
            if row is None:
                raise KeyError("Session not found")
            conn.execute(
                "INSERT INTO messages(session_id, role, content) VALUES (?, 'user', ?)",
                (session_id, question),
            )
            cursor = conn.execute(
                "INSERT INTO messages(session_id, role, content) VALUES (?, 'assistant', ?)",
                (session_id, answer),
            )
            self.last_assistant_message_id = int(cursor.lastrowid)
            title = row["title"]
            if title == "新会话":
                title = question.replace("\n", " ").strip()[:36] or "新会话"
            conn.execute(
                "UPDATE sessions SET title = ?, updated_at = datetime('now') WHERE id = ? AND user_id = ?",
                (title, session_id, self.user_id),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def attach_trace(self, session_id: str, trace_id: str | None, citations: list[dict]) -> None:
        if self.last_assistant_message_id is None:
            return
        import json
        conn = connect_db()
        try:
            conn.execute(
                "UPDATE messages SET trace_id = ?, citations_json = ? WHERE id = ? AND session_id = ?",
                (trace_id, json.dumps(citations or [], ensure_ascii=False), self.last_assistant_message_id, session_id),
            )
            conn.commit()
        finally:
            conn.close()

    def clear(self, session_id: str) -> bool:
        conn = connect_db()
        try:
            cursor = conn.execute(
                "DELETE FROM messages WHERE session_id = ? AND session_id IN (SELECT id FROM sessions WHERE id = ? AND user_id = ?)",
                (session_id, session_id, self.user_id),
            )
            conn.execute(
                "UPDATE sessions SET title = '新会话', updated_at = datetime('now') WHERE id = ? AND user_id = ?",
                (session_id, self.user_id),
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def delete(self, session_id: str) -> bool:
        conn = connect_db()
        try:
            cursor = conn.execute("DELETE FROM sessions WHERE id = ? AND user_id = ?", (session_id, self.user_id))
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

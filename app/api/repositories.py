from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values

from app.database import connect_db
from app.agent.trace import TraceLogger

_ALLOWED_CITATION_STATUSES = {"not_required", "no_evidence", "verified", "missing", "invalid", "partial"}


def create_user(username: str, password_hash: str, role: str) -> int:
    conn = connect_db()
    try:
        cursor = conn.execute(
            "INSERT INTO users(username, password_hash, role) VALUES (?, ?, ?)",
            (username, password_hash, role),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def get_user_by_username(username: str):
    conn = connect_db()
    try:
        row = conn.execute(
            "SELECT id, username, password_hash, role, created_at FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def create_session(user_id: int, title: str = "新会话") -> dict:
    sid = uuid4().hex
    conn = connect_db()
    try:
        conn.execute(
            "INSERT INTO sessions(id, user_id, title) VALUES (?, ?, ?)",
            (sid, user_id, title),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id, title, created_at, updated_at FROM sessions WHERE id = ?",
            (sid,),
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


def session_belongs_to_user(session_id: str, user_id: int) -> bool:
    conn = connect_db()
    try:
        return conn.execute(
            "SELECT 1 FROM sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone() is not None
    finally:
        conn.close()


def list_sessions(user_id: int, limit: int = 50) -> list[dict]:
    conn = connect_db()
    try:
        rows = conn.execute(
            """
            SELECT s.id, s.title, s.created_at, s.updated_at,
                   (SELECT m.content FROM messages m WHERE m.session_id = s.id ORDER BY m.id DESC LIMIT 1) AS last_message
            FROM sessions s
            WHERE s.user_id = ?
            ORDER BY s.updated_at DESC, s.created_at DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_messages(session_id: str, user_id: int, limit: int = 100) -> list[dict]:
    conn = connect_db()
    try:
        owned = conn.execute(
            "SELECT 1 FROM sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
        if owned is None:
            return None
        rows = conn.execute(
            """
            SELECT m.id, m.session_id, m.role, m.content, m.citations_json,
                   m.created_at, m.trace_id, t.citation_status
            FROM messages AS m
            LEFT JOIN traces AS t ON t.id = m.trace_id
            WHERE m.session_id = ? AND m.role IN ('user','assistant')
            ORDER BY m.id DESC LIMIT ?
            """,
            (session_id, limit),
        ).fetchall()
        result = []
        for row in reversed(rows):
            item = dict(row)
            try:
                item["citations"] = json.loads(item.pop("citations_json") or "[]")
            except (TypeError, json.JSONDecodeError):
                item["citations"] = []
                item.pop("citations_json", None)
            result.append(item)
        return result
    finally:
        conn.close()


def delete_session(session_id: str, user_id: int) -> bool:
    conn = connect_db()
    try:
        cursor = conn.execute("DELETE FROM sessions WHERE id = ? AND user_id = ?", (session_id, user_id))
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def clear_session_messages(session_id: str, user_id: int) -> bool:
    conn = connect_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        owned = conn.execute(
            "SELECT 1 FROM sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
        if owned is None:
            conn.rollback()
            return False
        conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        conn.execute(
            "UPDATE sessions SET title = '新会话', updated_at = datetime('now') WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _model_name() -> str:
    project_root = Path(__file__).resolve().parents[2]
    values = dotenv_values(project_root / ".env")
    return (os.environ.get("DEEPSEEK_MODEL") or values.get("DEEPSEEK_MODEL") or "deepseek-flash")[:120]


def _safe_steps(tool_trace: list[dict] | None) -> list[dict]:
    if not isinstance(tool_trace, list):
        return []
    return [TraceLogger._safe_tool_event(event) for event in tool_trace[:100]]


def save_success_trace(*, session_id: str, user: dict, question: str, result, elapsed_ms: float) -> str:
    trace_id = uuid4().hex
    steps = _safe_steps(getattr(result, "tool_trace", []))
    usage = getattr(result, "usage", {}) or {}
    citation_status = getattr(result, "citation_status", None)
    if citation_status not in _ALLOWED_CITATION_STATUSES:
        citation_status = None
    conn = connect_db()
    try:
        conn.execute(
            """
            INSERT INTO traces(
                id, session_id, user_id, user_query, final_answer, steps_json,
                tool_call_count, elapsed_ms, status, model_name, citation_status,
                prompt_tokens, completion_tokens, total_tokens
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'success', ?, ?, ?, ?, ?)
            """,
            (
                trace_id, session_id, user["id"], question,
                getattr(result, "answer", None),
                json.dumps(steps, ensure_ascii=False, allow_nan=False),
                len(steps), max(0, int(elapsed_ms)), _model_name(), citation_status,
                _nonnegative_usage(usage, "prompt_tokens"),
                _nonnegative_usage(usage, "completion_tokens"),
                _nonnegative_usage(usage, "total_tokens"),
            ),
        )
        conn.commit()
        return trace_id
    finally:
        conn.close()


def save_error_trace(*, session_id: str, user: dict, question: str, error: BaseException, elapsed_ms: float) -> str | None:
    trace_id = uuid4().hex
    conn = connect_db()
    try:
        conn.execute(
            """
            INSERT INTO traces(
                id, session_id, user_id, user_query, final_answer, steps_json,
                tool_call_count, elapsed_ms, status, model_name, error_code
            ) VALUES (?, ?, ?, ?, NULL, '[]', 0, ?, 'error', ?, ?)
            """,
            (trace_id, session_id, user["id"], question, max(0, int(elapsed_ms)), _model_name(), type(error).__name__[:100]),
        )
        conn.commit()
        return trace_id
    except Exception:
        conn.rollback()
        return None
    finally:
        conn.close()


def _nonnegative_usage(usage: dict, key: str) -> int | None:
    value = usage.get(key) if isinstance(usage, dict) else None
    return value if type(value) is int and value >= 0 else None


def list_traces(limit: int = 50, offset: int = 0) -> list[dict]:
    conn = connect_db()
    try:
        rows = conn.execute(
            """
            SELECT t.id, t.session_id, t.user_id, u.username, t.user_query,
                   t.final_answer, t.tool_call_count, t.elapsed_ms, t.status,
                   t.citation_status, t.created_at
            FROM traces t JOIN users u ON u.id = t.user_id
            ORDER BY t.created_at DESC, t.rowid DESC LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_trace(trace_id: str) -> dict | None:
    conn = connect_db()
    try:
        row = conn.execute(
            """
            SELECT t.*, u.username,
                   (
                       SELECT m.citations_json
                       FROM messages AS m
                       WHERE m.trace_id = t.id AND m.role = 'assistant'
                       ORDER BY m.id DESC
                       LIMIT 1
                   ) AS citations_json
            FROM traces AS t
            JOIN users AS u ON u.id = t.user_id
            WHERE t.id = ?
            """,
            (trace_id,),
        ).fetchone()
        if row is None:
            return None
        item = dict(row)
        try:
            item["steps"] = json.loads(item.pop("steps_json"))
        except (TypeError, json.JSONDecodeError):
            item["steps"] = []
        try:
            item["citations"] = json.loads(item.pop("citations_json") or "[]")
        except (TypeError, json.JSONDecodeError):
            item["citations"] = []
            item.pop("citations_json", None)
        return item
    finally:
        conn.close()

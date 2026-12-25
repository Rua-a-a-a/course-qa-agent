"""Account lifecycle, additive schema for existing V1.2 databases."""
from __future__ import annotations

import sqlite3
from app import database
from app.api.security import hash_password

_COLUMNS = {
    "is_active": "INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))",
    "token_version": "INTEGER NOT NULL DEFAULT 0 CHECK (token_version >= 0)",
}
_PUBLIC = "id, username, role, created_at, is_active"


def ensure_account_schema(conn):
    """Idempotent, transactional extension; preserves user_version and every old row."""
    def missing():
        names = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
        if not {"id", "username", "password_hash", "role", "created_at"} <= names:
            raise RuntimeError("users schema missing")
        return [name for name in _COLUMNS if name not in names]

    if not missing():
        return False
    if conn.in_transaction:
        raise RuntimeError("account migration requires independent transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        names = missing()
        for name in names:
            conn.execute(f"ALTER TABLE users ADD COLUMN {name} {_COLUMNS[name]}")
        conn.commit()
        return bool(names)
    except Exception:
        conn.rollback()
        raise


def public(row):
    ans = {key: row[key] for key in ("id", "username", "role", "created_at")}
    ans["is_active"] = bool(row["is_active"])
    return ans


def login_record(username):
    conn = database.connect_db()
    try:
        ensure_account_schema(conn)
        row = conn.execute("SELECT id, username, role, created_at, password_hash, is_active, token_version FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def create_student(username, password):
    encoded = hash_password(password)
    conn = database.connect_db()
    try:
        ensure_account_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        # Case variants cannot create confusing duplicate names; legacy names remain unchanged.
        if conn.execute("SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone():
            raise ValueError("用户名已存在。")
        cursor = conn.execute("INSERT INTO users(username,password_hash,role) VALUES (?,?,'student')", (username, encoded))
        row = conn.execute(f"SELECT {_PUBLIC} FROM users WHERE id=?", (cursor.lastrowid,)).fetchone()
        conn.commit()
        return public(row)
    except sqlite3.IntegrityError:
        conn.rollback()
        raise ValueError("用户名已存在。") from None
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def list_accounts(query="", role=None, active=None, limit=20, offset=0):
    conn = database.connect_db()
    try:
        ensure_account_schema(conn)
        clauses, params = [], []
        if query:
            clauses.append("instr(lower(username), lower(?)) > 0")
            params.append(query)
        if role:
            clauses.append("role = ?")
            params.append(role)
        if active is not None:
            clauses.append("is_active = ?")
            params.append(int(active))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        conn.execute("BEGIN")
        total = conn.execute("SELECT COUNT(*) FROM users"+where, params).fetchone()[0]
        rows = conn.execute(f"SELECT {_PUBLIC} FROM users"+where+" ORDER BY id DESC LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
        conn.commit()
        return {"total": total, "items": [public(row) for row in rows]}
    finally:
        conn.close()


def update_student(user_id, *, active=None, password=None):
    encoded = hash_password(password) if password is not None else None
    conn = database.connect_db()
    try:
        ensure_account_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(f"SELECT {_PUBLIC} FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise LookupError("账号不存在。")
        if row["role"] != "student":
            raise PermissionError("管理员账号受保护，请通过受控离线方式管理。")
        if active is not None and bool(row["is_active"]) != active:
            conn.execute("UPDATE users SET is_active=?, token_version=token_version+1 WHERE id=?", (int(active), user_id))
        if encoded is not None:
            conn.execute("UPDATE users SET password_hash=?, token_version=token_version+1 WHERE id=?", (encoded, user_id))
        saved = conn.execute(f"SELECT {_PUBLIC} FROM users WHERE id=?", (user_id,)).fetchone()
        conn.commit()
        return public(saved)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

"""SQLite access for the course QA web application.

The helper deliberately refuses to create a missing database. This prevents a
misconfigured path from silently creating an empty SQLite file that looks valid.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
DB_VERSION = 2
REQUIRED_DOCUMENT_COLUMNS = {
    "document_title", "document_key", "version_no", "is_current",
    "review_status", "source_kind", "source_pdf_sha256", "published_at", "deleted_at",
}

REQUIRED_TABLES = {
    "users", "documents", "chunks", "sessions", "messages", "traces",
    "bad_cases", "eval_runs", "eval_cases", "eval_results", "course_info",
}


def get_db_path() -> Path:
    """Resolve COURSE_QA_DB_PATH, falling back to data/AIAgentDB.db."""
    env_file = ROOT / ".env"
    values = dotenv_values(env_file, interpolate=False) if env_file.is_file() else {}
    configured = os.environ.get("COURSE_QA_DB_PATH") or values.get("COURSE_QA_DB_PATH")
    path = Path(str(configured)).expanduser() if configured else ROOT / "data" / "AIAgentDB.db"
    if not path.is_absolute():
        path = ROOT / path
    return path.resolve()


def connect_db(db_path: str | Path | None = None, *, timeout: float = 10.0) -> sqlite3.Connection:
    """Open an existing V1.2 database and enable foreign-key enforcement."""
    path = Path(db_path).expanduser().resolve() if db_path is not None else get_db_path()
    if not path.is_file():
        raise FileNotFoundError("SQLite database file does not exist; configure or initialize it first.")

    conn = sqlite3.connect(path, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    if conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        conn.close()
        raise RuntimeError("SQLite foreign-key enforcement could not be enabled.")
    return conn


def get_database_status(db_path: str | Path | None = None) -> dict[str, Any]:
    """Read-only health summary; never creates or migrates a database."""
    path = Path(db_path).expanduser().resolve() if db_path is not None else get_db_path()
    if not path.is_file():
        return {"status": "missing", "user_version": None, "missing_tables": sorted(REQUIRED_TABLES)}

    conn: sqlite3.Connection | None = None
    try:
        conn = connect_db(path)
        user_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        missing = sorted(REQUIRED_TABLES - tables)
        document_columns = set()
        if "documents" in tables:
            document_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(documents)")
            }
        missing_columns = sorted(REQUIRED_DOCUMENT_COLUMNS - document_columns)
        fk_issues = conn.execute("PRAGMA foreign_key_check").fetchmany(5)

        if user_version != DB_VERSION:
            status = "version_mismatch"
        elif missing or missing_columns:
            status = "schema_incomplete"
        elif fk_issues:
            status = "foreign_key_errors"
        else:
            status = "ready"

        return {
            "status": status,
            "user_version": user_version,
            "table_count": len(tables - {"sqlite_sequence"}),
            "missing_tables": missing,
            "missing_document_columns": missing_columns,
            "foreign_key_errors": len(fk_issues),
        }
    except Exception as exc:  # Do not expose local paths or SQL details in the API.
        return {"status": "error", "error_code": type(exc).__name__}
    finally:
        if conn is not None:
            conn.close()

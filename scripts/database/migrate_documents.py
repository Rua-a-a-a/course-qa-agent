"""Safely migrate AIAgentDB from V1.1 (user_version=1) to V1.2 (2)."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import unicodedata
from datetime import datetime
from pathlib import Path

from app.database import get_db_path

_REQUIRED_TABLES = {"documents", "chunks", "users"}
_NEW_COLUMNS = {
    "document_title": "TEXT",
    "document_key": "TEXT",
    "version_no": "INTEGER NOT NULL DEFAULT 1 CHECK (version_no > 0)",
    "is_current": "INTEGER NOT NULL DEFAULT 1 CHECK (is_current IN (0, 1))",
    "review_status": "TEXT NOT NULL DEFAULT 'pending_review' CHECK (review_status IN ('pending_review','accepted','rejected'))",
    "source_kind": "TEXT NOT NULL DEFAULT 'upload' CHECK (source_kind IN ('upload','curated_jsonl'))",
    "source_pdf_sha256": "TEXT",
    "published_at": "TEXT",
    "deleted_at": "TEXT",
}


def _backup_database(db_path: Path) -> Path:
    backup_dir = db_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_path = backup_dir / f"{db_path.stem}_before_v1_2_{stamp}{db_path.suffix or '.db'}"
    source = sqlite3.connect(str(db_path), timeout=30)
    target = sqlite3.connect(str(backup_path), timeout=30)
    try:
        source.backup(target)
        target.commit()
    finally:
        target.close()
        source.close()
    return backup_path


def _document_key(filename: str) -> str:
    stem = Path(filename).stem
    normalized = unicodedata.normalize("NFKC", stem).casefold()
    key = "".join(ch for ch in normalized if unicodedata.category(ch)[0] in {"L", "N"})
    return key or f"legacy-{hashlib.sha256(filename.encode('utf-8')).hexdigest()[:16]}"


def _backfill_legacy_versions(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        """
        SELECT id, filename, document_title, document_key, status, processing_status, created_at
        FROM documents ORDER BY created_at ASC, id ASC
        """
    ).fetchall()
    groups: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        key = row["document_key"] or _document_key(row["filename"])
        groups.setdefault(key, []).append(row)
    for key, group in groups.items():
        latest_is_active = group[-1]["status"] == "active"
        for index, row in enumerate(group, start=1):
            is_current = int(latest_is_active and index == len(group))
            review_status = (
                "accepted" if row["status"] == "active" and row["processing_status"] == "indexed"
                else "pending_review"
            )
            title = row["document_title"] or Path(row["filename"]).stem
            conn.execute(
                """
                UPDATE documents
                SET document_title=?, document_key=?, version_no=?, is_current=?, review_status=?
                WHERE id=?
                """,
                (title, key, index, is_current, review_status, row["id"]),
            )


def migrate(db_path: str | Path | None = None) -> dict:
    path = Path(db_path).expanduser().resolve() if db_path else get_db_path()
    if not path.is_file():
        raise FileNotFoundError(f"Database does not exist: {path}")

    check = sqlite3.connect(str(path), timeout=30)
    try:
        check.execute("PRAGMA foreign_keys=ON")
        version = int(check.execute("PRAGMA user_version").fetchone()[0])
        if version == 2:
            return {"status": "already_current", "user_version": 2, "database": str(path)}
        if version != 1:
            raise RuntimeError(f"Expected user_version=1, found {version}; refusing migration.")
        tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = sorted(_REQUIRED_TABLES - tables)
        if missing:
            raise RuntimeError(f"Required tables are missing: {', '.join(missing)}")
        fk_issues = check.execute("PRAGMA foreign_key_check").fetchmany(5)
        if fk_issues:
            raise RuntimeError("Foreign-key check failed before migration; database was not changed.")
        existing_columns = {row[1] for row in check.execute("PRAGMA table_info(documents)")}
    finally:
        check.close()

    backup_path = _backup_database(path)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        current_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if current_version != 1:
            raise RuntimeError(f"Database version changed during migration: {current_version}")
        current_columns = {row[1] for row in conn.execute("PRAGMA table_info(documents)")}
        for name, sql_type in _NEW_COLUMNS.items():
            if name not in current_columns:
                conn.execute(f'ALTER TABLE documents ADD COLUMN "{name}" {sql_type}')
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_document_key_version "
            "ON documents(document_key, version_no DESC)"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_one_current_version "
            "ON documents(document_key) "
            "WHERE document_key IS NOT NULL AND is_current=1 AND status='active'"
        )
        _backfill_legacy_versions(conn)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_review_status ON documents(review_status, status)")
        conn.execute("PRAGMA user_version=2")
        conn.commit()

        fk_after = conn.execute("PRAGMA foreign_key_check").fetchmany(5)
        if fk_after:
            raise RuntimeError("Foreign-key check failed after migration.")
        columns_after = {row[1] for row in conn.execute("PRAGMA table_info(documents)")}
        missing_after = sorted(set(_NEW_COLUMNS) - columns_after)
        if missing_after:
            raise RuntimeError(f"Migration verification failed; missing columns: {missing_after}")
        return {
            "status": "migrated",
            "user_version": 2,
            "database": str(path),
            "backup": str(backup_path),
            "added_columns": sorted(set(_NEW_COLUMNS) - existing_columns),
            "foreign_key_check": "OK",
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate AIAgentDB V1.1 to V1.2 with an automatic backup.")
    parser.add_argument("--db", help="Optional SQLite database path; defaults to app configuration.")
    args = parser.parse_args()
    result = migrate(args.db)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

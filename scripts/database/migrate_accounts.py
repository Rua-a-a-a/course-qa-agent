"""Back up existing SQLite and add account status/token revision columns."""
import sqlite3
from datetime import datetime, timezone
from uuid import uuid4
from pathlib import Path
from app.database import get_db_path, connect_db
from app.api.accounts import ensure_account_schema


def migrate(path: Path):
    conn = connect_db(path)
    try:
        if conn.execute("PRAGMA user_version").fetchone()[0] != 2:
            raise RuntimeError("Expected database user_version=2")
        names = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
        if {"is_active", "token_version"} <= names:
            print("ACCOUNT SCHEMA READY: already migrated")
            return
        folder = path.parent / "backups"
        folder.mkdir(exist_ok=True)
        dest = folder / ("accounts_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid4().hex[:8] + ".db")
        target = sqlite3.connect(dest)
        try:
            conn.backup(target)
        finally:
            target.close()
        print("BACKUP:", dest)
        ensure_account_schema(conn)
        print("ACCOUNT SCHEMA READY: migrated; existing users preserved")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate(get_db_path())

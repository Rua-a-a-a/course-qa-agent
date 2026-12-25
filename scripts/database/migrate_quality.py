"""Add quality tables without altering the V1.2 schema or prior records."""
import argparse
import sqlite3
from datetime import datetime
from pathlib import Path

from app.database import connect_db, get_db_path
from app.api.quality_repository import SCHEMA


def migrate(path):
    path = Path(path).resolve()
    conn = connect_db(path)
    backup = None
    try:
        if conn.execute("PRAGMA user_version").fetchone()[0] != 2:
            raise RuntimeError("需要已迁移至 V1.2 的数据库")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"admin_eval_reviews","admin_bad_cases"} <= tables:
            directory = path.parent / "backups"
            directory.mkdir(exist_ok=True)
            backup = directory / f"{path.stem}_before_quality_migration_{datetime.now():%Y%m%d_%H%M%S_%f}.db"
            target = sqlite3.connect(backup)
            try:
                conn.backup(target)
            finally:
                target.close()
        conn.execute("BEGIN IMMEDIATE")
        for sql in SCHEMA:
            conn.execute(sql)
        conn.commit()
        return backup
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=get_db_path())
    args = parser.parse_args()
    backup = migrate(args.db)
    if backup:
        print("Backup:", backup)
    print("QUALITY MIGRATION OK")


if __name__ == "__main__":
    main()

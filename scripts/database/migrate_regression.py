"""Non-destructive migration; run with services stopped."""
import argparse
import sqlite3
from datetime import datetime
from pathlib import Path

from app.database import connect_db,get_db_path
from app.api.regression_repository import SCHEMA


def migrate(path):
    path=Path(path).resolve()
    conn=connect_db(path)
    backup=None
    try:
        tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if conn.execute("PRAGMA user_version").fetchone()[0]!=2 or not {"admin_bad_cases","admin_eval_reviews"}<=tables:
            raise RuntimeError("请先执行 6.6.2 数据库迁移。")
        if "admin_regression_samples" not in tables:
            directory=path.parent/"backups"
            directory.mkdir(exist_ok=True)
            backup=directory/f"{path.stem}_before_regression_migration_{datetime.now():%Y%m%d_%H%M%S_%f}.db"
            target=sqlite3.connect(backup)
            try: conn.backup(target)
            finally: target.close()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(SCHEMA)
        conn.commit()
        return backup
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--db",type=Path,default=get_db_path())
    backup=migrate(parser.parse_args().db)
    if backup: print("Backup:",backup)
    print("REGRESSION MIGRATION OK")

"""Admin quality records, separate from immutable evaluator results and live traces."""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone

from app.database import connect_db

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS admin_eval_reviews (
       run_id TEXT NOT NULL, case_id TEXT NOT NULL,
       verdict TEXT NOT NULL CHECK(verdict IN ('pending','pass','partial','fail')),
       category TEXT, notes TEXT NOT NULL DEFAULT '',
       reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
       updated_at TEXT NOT NULL, PRIMARY KEY(run_id, case_id))""",
    """CREATE TABLE IF NOT EXISTS admin_bad_cases (
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       source_type TEXT NOT NULL CHECK(source_type IN ('evaluation','trace')),
       source_key TEXT NOT NULL, run_id TEXT, case_id TEXT, trace_id TEXT,
       question TEXT NOT NULL, answer TEXT NOT NULL, citations_json TEXT NOT NULL,
       category TEXT NOT NULL, reason TEXT NOT NULL,
       status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved')),
       resolution_note TEXT NOT NULL DEFAULT '',
       created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
       updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
       created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
       UNIQUE(source_type,source_key),
       CHECK((source_type='evaluation' AND run_id IS NOT NULL AND case_id IS NOT NULL AND trace_id IS NULL)
          OR (source_type='trace' AND trace_id IS NOT NULL AND run_id IS NULL AND case_id IS NULL)))""",
    "CREATE INDEX IF NOT EXISTS admin_bad_cases_status ON admin_bad_cases(status,id)",
)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def db(write=False):
    conn = connect_db()
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        if write:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _case(row):
    item = dict(row)
    item["citations"] = json.loads(item.pop("citations_json"))
    return item


def _archive(conn, *, source_type, source_key, run_id=None, case_id=None, trace_id=None,
             question, answer, citations, category, reason, actor):
    timestamp = now()
    conn.execute("""INSERT INTO admin_bad_cases
      (source_type,source_key,run_id,case_id,trace_id,question,answer,citations_json,
       category,reason,created_by,updated_by,created_at,updated_at)
      VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
      ON CONFLICT(source_type,source_key) DO NOTHING""",
      (source_type, source_key, run_id, case_id, trace_id, question or "", answer or "",
       json.dumps(citations or [], ensure_ascii=False), category, reason, actor, actor, timestamp, timestamp))
    return _case(conn.execute("SELECT * FROM admin_bad_cases WHERE source_type=? AND source_key=?",
                              (source_type,source_key)).fetchone())


def reviews(run_id):
    with db() as conn:
        rows = conn.execute("SELECT * FROM admin_eval_reviews WHERE run_id=?", (run_id,)).fetchall()
        cases = conn.execute("SELECT id,case_id,status FROM admin_bad_cases WHERE run_id=?", (run_id,)).fetchall()
        return {"reviews": {r["case_id"]: dict(r) for r in rows},
                "bad_cases": {r["case_id"]: dict(r) for r in cases}}


def save_review(run_id, row, verdict, category, notes, actor):
    case_id = row["case_id"]
    with db(True) as conn:
        conn.execute("""INSERT INTO admin_eval_reviews
           (run_id,case_id,verdict,category,notes,reviewed_by,updated_at)
           VALUES(?,?,?,?,?,?,?) ON CONFLICT(run_id,case_id) DO UPDATE SET
           verdict=excluded.verdict,category=excluded.category,notes=excluded.notes,
           reviewed_by=excluded.reviewed_by,updated_at=excluded.updated_at""",
           (run_id,case_id,verdict,category,notes,actor,now()))
        if verdict in ("partial","fail"):
            _archive(conn, source_type="evaluation", source_key=f"{run_id}:{case_id}",
                     run_id=run_id,case_id=case_id,question=row.get("question"),
                     answer=row.get("answer"),citations=row.get("citations"),
                     category=category,reason=("功能验收测试回归：" + notes) if row.get("sample_type") == "test" else notes,actor=actor)
    return reviews(run_id)


def archive_trace(trace, category, reason, actor):
    with db(True) as conn:
        return _archive(conn,source_type="trace",source_key=trace["id"],trace_id=trace["id"],
                        question=trace.get("user_query"),answer=trace.get("final_answer"),
                        citations=trace.get("citations"),category=category,reason=reason,actor=actor)


def list_cases(status=None, category=None, source_type=None, limit=50, offset=0):
    clauses, args = [], []
    for column, value in (("status",status),("category",category),("source_type",source_type)):
        if value:
            clauses.append(column+"=?")
            args.append(value)
    where = " WHERE "+" AND ".join(clauses) if clauses else ""
    with db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM admin_bad_cases"+where,args).fetchone()[0]
        rows = conn.execute("SELECT * FROM admin_bad_cases"+where+" ORDER BY id DESC LIMIT ? OFFSET ?",
                            (*args,limit,offset)).fetchall()
        return {"items":[_case(row) for row in rows],"total":count}


def get_case(case_id):
    with db() as conn:
        row = conn.execute("SELECT * FROM admin_bad_cases WHERE id=?",(case_id,)).fetchone()
        return _case(row) if row else None


def update_case(case_id, category, reason, status, resolution_note, actor):
    with db(True) as conn:
        cursor = conn.execute("""UPDATE admin_bad_cases SET category=?,reason=?,status=?,
            resolution_note=?,updated_by=?,updated_at=? WHERE id=?""",
            (category,reason,status,resolution_note,actor,now(),case_id))
        if not cursor.rowcount:
            return None
        return _case(conn.execute("SELECT * FROM admin_bad_cases WHERE id=?",(case_id,)).fetchone())

def export_rows(status=None, category=None, source_type=None):
    clauses, args = [], []
    for key, value in (("status", status), ("category", category), ("source_type", source_type)):
        if value:
            clauses.append(key+"=?")
            args.append(value)
    where = " WHERE "+" AND ".join(clauses) if clauses else ""
    with db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM admin_bad_cases"+where+" ORDER BY id DESC", args)]

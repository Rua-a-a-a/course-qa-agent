"""Independent, explicitly curated Bad Case regression dataset."""
import json

from app.api.quality_repository import db, now

SCHEMA = """CREATE TABLE IF NOT EXISTS admin_regression_samples (
    bad_case_id INTEGER PRIMARY KEY REFERENCES admin_bad_cases(id) ON DELETE RESTRICT,
    sample_type TEXT NOT NULL CHECK(sample_type IN ('real','test')),
    payload_json TEXT NOT NULL, created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
)"""


class RegressionConflict(ValueError):
    pass


def _decode(row):
    item = dict(row)
    item["case"] = json.loads(item.pop("payload_json"))
    return item


def get_sample(case_id):
    with db() as conn:
        row = conn.execute("""SELECT s.*, b.status AS source_status FROM admin_regression_samples s
          JOIN admin_bad_cases b ON b.id=s.bad_case_id WHERE s.bad_case_id=?""",(case_id,)).fetchone()
        return _decode(row) if row else None


def list_samples():
    with db() as conn:
        return [_decode(r) for r in conn.execute("""SELECT s.*, b.status AS source_status
          FROM admin_regression_samples s JOIN admin_bad_cases b ON b.id=s.bad_case_id
          ORDER BY s.bad_case_id DESC""")]


def save_sample(case_id, sample_type, payload, actor):
    with db(True) as conn:
        row = conn.execute("SELECT * FROM admin_bad_cases WHERE id=?", (case_id,)).fetchone()
        if row is None:
            raise KeyError(case_id)
        if row["status"] != "resolved":
            raise RegressionConflict("请先处理 Bad Case，再建立回归样本。")
        text = (row["reason"] or "") + "\n" + (row["resolution_note"] or "")
        if sample_type == "real" and any(mark in text for mark in ("功能验收测试","非真实错误","模拟错误","不代表真实错误")):
            raise RegressionConflict("该案例标记为验收测试，不可纳入正式回归集。请选择验收测试样本。")
        timestamp = now()
        conn.execute("""INSERT INTO admin_regression_samples
          (bad_case_id,sample_type,payload_json,created_by,updated_by,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?) ON CONFLICT(bad_case_id) DO UPDATE SET
          sample_type=excluded.sample_type,payload_json=excluded.payload_json,
          updated_by=excluded.updated_by,updated_at=excluded.updated_at""",
          (case_id,sample_type,json.dumps(payload,ensure_ascii=False),actor,actor,timestamp,timestamp))
    return get_sample(case_id)

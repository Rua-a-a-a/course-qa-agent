import json
import hashlib
import os
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.dependencies import get_current_user
from app.api.main import create_app
from app.api.evaluation_manager import BASELINE_SHA256
from scripts.database.migrate_quality import migrate as quality_migrate
from scripts.database.migrate_regression import migrate


class RegressionTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.db=self.root/"test.db"
        conn=sqlite3.connect(self.db)
        conn.executescript((Path(__file__).parent/"fixtures"/"baseline_schema_v1_1.sql").read_text(encoding="utf-8-sig"))
        conn.execute("PRAGMA user_version=2")
        conn.execute("INSERT INTO users(id,username,password_hash,role) VALUES(1,'admin','x','admin'),(2,'student','x','student')")
        conn.commit()
        conn.close()
        quality_migrate(self.db)
        self.backup=migrate(self.db)
        conn=sqlite3.connect(self.db)
        for case_id,status,reason in [(1,"resolved","事实错误"),(2,"resolved","功能验收测试，非真实错误"),(3,"open","错误")]:
            conn.execute("""INSERT INTO admin_bad_cases(id,source_type,source_key,trace_id,question,answer,citations_json,
                category,reason,status,resolution_note,created_at,updated_at)
                VALUES(?,'trace',?,?,'original question','wrong answer','[]','other',?,?,'已修复','2026-01-01','2026-01-01')""",
                (case_id,str(case_id),str(case_id),reason,status))
        conn.commit();conn.close()
        env=patch.dict(os.environ,{"COURSE_QA_DB_PATH":str(self.db)})
        env.start();self.addCleanup(env.stop)
        self.calls=[]
        calls=self.calls
        class Fake:
            def run(self,question,session_id=None):
                calls.append((question,session_id))
                return SimpleNamespace(answer="模拟回答",status="answered",citation_status="verified",
                    citations=[{"chapter_no":1,"printed_pages":[2]}],tool_trace=[{"tool_name":"knowledge_base_search","ok":True}],usage={"total_tokens":10})
        self.app=create_app(evaluation_factory=Fake,evaluation_root=self.root/"runs")
        self.app.dependency_overrides[get_current_user]=lambda:{"id":1,"role":"admin"}
        self.client=TestClient(self.app)
        self.addCleanup(self.client.close)
        self.addCleanup(self.app.state.evaluation_manager.wait,10)
        self.base="/api/admin/regressions"
        self.evals="/api/admin/evaluations"
        self.payload={"sample_type":"real","question":"独立问题","expected_tool":"教材检索",
            "answer_points":["正确要点"],"citation_expectation":"required","expected_chapters":[1],
            "expected_pages":[2],"acceptance_criteria":"覆盖要点并引用教材","confirm_standalone":True}

    def test_migration(self):
        self.assertTrue(self.backup.is_file())
        self.assertIsNone(migrate(self.db))
        with closing(sqlite3.connect(self.backup)) as c:
            self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name='admin_regression_samples'").fetchone())

    def test_permissions_validations_and_sample_dedup(self):
        self.app.dependency_overrides[get_current_user]=lambda:{"id":2,"role":"student"}
        self.assertEqual(self.client.get(self.base).status_code,403)
        self.assertEqual(self.client.put(self.base+"/1",json=self.payload).status_code,403)
        self.app.dependency_overrides[get_current_user]=lambda:{"id":1,"role":"admin"}
        self.assertEqual(self.client.put(self.base+"/3",json=self.payload).status_code,409)
        self.assertEqual(self.client.put(self.base+"/2",json=self.payload).status_code,409)
        self.assertEqual(self.client.put(self.base+"/1",json={**self.payload,"answer_points":[]}).status_code,422)
        self.assertEqual(self.client.put(self.base+"/1",json={**self.payload,"expected_pages":[]}).status_code,422)
        self.assertEqual(self.client.put(self.base+"/1",json={**self.payload,"confirm_standalone":False}).status_code,422)
        for q in ("first","updated"):
            r=self.client.put(self.base+"/1",json={**self.payload,"question":q})
            self.assertEqual(r.status_code,200,r.text)
        items=self.client.get(self.base).json()["items"]
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]["case"]["original_question"],"updated")
        self.assertEqual(items[0]["case"]["verified_answer_points"],["正确要点"])
        self.assertEqual(self.client.get(self.base+"/1").json()["case"]["case_id"],"BC1")

    def test_regression_run_snapshot_and_baseline_unchanged(self):
        self.assertEqual(self.client.put(self.base+"/1",json=self.payload).status_code,200)
        original=self.app.state.evaluation_manager.dataset.read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(),BASELINE_SHA256)
        self.assertEqual(self.client.post(self.evals,json={"scope":"regression","bad_case_id":1,"confirm_api_cost":False}).status_code,422)
        result=self.client.post(self.evals,json={"scope":"regression","bad_case_id":1,"confirm_api_cost":True})
        self.assertEqual(result.status_code,202,result.text)
        run=result.json()["id"]
        self.app.state.evaluation_manager.wait(10)
        detail=self.client.get(self.evals+"/"+run).json()
        self.assertEqual(detail["status"],"completed",detail)
        self.assertEqual(detail["rows"][0]["case_id"],"BC1")
        self.assertEqual(detail["summary"]["citation_verified_rate"],1)
        self.assertEqual(detail["summary"]["dataset"],"bad_case_regression")
        self.assertEqual(self.calls,[("独立问题","eval_bc1")])
        self.assertEqual(self.client.put(self.base+"/1",json={**self.payload,"question":"new question"}).status_code,200)
        saved=json.loads((self.root/"runs"/run/"dataset.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(saved["original_question"],"独立问题")
        self.assertEqual(self.app.state.evaluation_manager.dataset.read_bytes(),original)
        self.assertEqual(self.client.get(self.evals+"/"+run+"/reports/csv").status_code,200)

    def test_test_isolation_and_reopened_source(self):
        self.assertEqual(self.client.put(self.base+"/2",json={**self.payload,"sample_type":"test"}).status_code,200)
        resp=self.client.post(self.evals,json={"scope":"regression","bad_case_id":2,"confirm_api_cost":True})
        self.assertEqual(resp.status_code,409)
        resp=self.client.post(self.evals,json={"scope":"regression_test","bad_case_id":2,"confirm_api_cost":True})
        self.assertEqual(resp.status_code,202,resp.text)
        self.app.state.evaluation_manager.wait(10)
        detail=self.client.get(self.evals+"/"+resp.json()["id"]).json()
        self.assertEqual(detail["summary"]["dataset"],"bad_case_regression_test")
        review=self.client.put(f"/api/admin/quality/reviews/{resp.json()['id']}/BC2",json={"verdict":"fail","category":"other","notes":"测试回归"})
        self.assertEqual(review.status_code,200,review.text)
        archived=review.json()["bad_cases"]["BC2"]["id"]
        self.client.patch(f"/api/admin/quality/bad-cases/{archived}",json={"category":"other","reason":"其他","status":"resolved","resolution_note":"已处理"})
        self.assertEqual(self.client.put(self.base+f"/{archived}",json=self.payload).status_code,409)
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("UPDATE admin_bad_cases SET status='open' WHERE id=2")
        self.assertEqual(self.client.post(self.evals,json={"scope":"regression_test","bad_case_id":2,"confirm_api_cost":True}).status_code,409)

if __name__=="__main__":
    unittest.main()

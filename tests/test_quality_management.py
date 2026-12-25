import csv
import io
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.api.dependencies import get_current_user
from app.api.main import create_app
from scripts.database.migrate_quality import migrate


class QualityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "test.db"
        conn = sqlite3.connect(self.db)
        conn.executescript((Path(__file__).parent/"fixtures"/"baseline_schema_v1_1.sql").read_text(encoding="utf-8-sig"))
        conn.execute("PRAGMA user_version=2")
        conn.execute("INSERT INTO users(id,username,password_hash,role) VALUES(1,'admin','x','admin'),(2,'student','x','student')")
        conn.execute("INSERT INTO sessions(id,user_id) VALUES('s1',2)")
        conn.execute("INSERT INTO traces(id,session_id,user_id,user_query,final_answer,steps_json) VALUES('t1','s1',2,'=2+2','original answer','[]')")
        conn.execute("INSERT INTO bad_cases(trace_id,marked_by,reason) VALUES('t1',1,'legacy')")
        conn.commit()
        conn.close()
        self.backup = migrate(self.db)
        env = patch.dict(os.environ,{"COURSE_QA_DB_PATH":str(self.db)})
        env.start()
        self.addCleanup(env.stop)
        self.app = create_app(evaluation_root=self.root/"runs")
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.app.dependency_overrides[get_current_user] = lambda: {"id":1,"role":"admin"}
        self.run_id = "a"*32
        folder = self.root/"runs"/self.run_id
        folder.mkdir(parents=True)
        self.run_status = folder/"run.json"
        self.run_status.write_text(json.dumps({"id":self.run_id,"scope":"smoke","status":"completed","total":1}))
        self.progress = folder/"agent_evaluation_progress.jsonl"
        self.progress.write_text(json.dumps({"case_id":"Q01","question":"Question","answer":"Answer","citations":[{"label":"p1"}]})+"\n")
        (folder/"agent_evaluation_summary.json").write_text("{}")
        self.base = "/api/admin/quality"
        self.rev = self.base+"/reviews/"+self.run_id
        self.bad = self.base+"/bad-cases"

    def test_migration_backup_and_idempotence(self):
        self.assertTrue(self.backup.is_file())
        self.assertIsNone(migrate(self.db))
        conn=sqlite3.connect(self.db)
        try:
            self.assertEqual(conn.execute("SELECT reason FROM bad_cases").fetchone()[0],"legacy")
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],2)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(),[])
        finally: conn.close()
        conn=sqlite3.connect(self.backup)
        try:
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='admin_bad_cases'").fetchone())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM bad_cases").fetchone()[0],1)
        finally: conn.close()

    def test_permission(self):
        self.app.dependency_overrides.clear()
        self.assertEqual(self.client.get(self.bad).status_code,401)
        self.app.dependency_overrides[get_current_user]=lambda:{"id":2,"role":"student"}
        for method,url,data in [
            ("get",self.bad,None),("get",self.rev,None),("get",self.bad+"/export",None),
            ("put",self.rev+"/Q01",{"verdict":"pass"}),
            ("post",self.base+"/traces/t1/bad-case",{"category":"other","reason":"test"}),
            ("patch",self.bad+"/1",{"category":"other","reason":"test","status":"open"})]:
            response=self.client.request(method,url,json=data) if data else self.client.request(method,url)
            self.assertEqual(response.status_code,403,(url,response.text))

    def test_review_validation_archive_and_persistence(self):
        original=self.progress.read_bytes()
        self.assertEqual(self.client.get(self.rev).json()["reviews"],{})
        self.assertEqual(self.client.put(self.rev+"/Q99",json={"verdict":"pass"}).status_code,404)
        self.assertEqual(self.client.put(self.rev+"/Q01",json={"verdict":"fail"}).status_code,422)
        payload={"verdict":"partial","category":"citation","notes":"reference incomplete"}
        for _ in range(2):
            response=self.client.put(self.rev+"/Q01",json=payload)
            self.assertEqual(response.status_code,200,response.text)
        records=self.client.get(self.bad).json()
        self.assertEqual(records["total"],1)
        self.assertEqual(records["items"][0]["citations"],[{"label":"p1"}])
        self.assertEqual(self.client.put(self.rev+"/Q01",json={"verdict":"pass"}).status_code,200)
        self.assertEqual(self.client.get(self.bad).json()["total"],1)
        reopened=create_app(evaluation_root=self.root/"runs")
        reopened.dependency_overrides[get_current_user]=lambda:{"id":1,"role":"admin"}
        with TestClient(reopened) as client:
            self.assertEqual(client.get(self.rev).json()["reviews"]["Q01"]["verdict"],"pass")
        self.assertEqual(self.progress.read_bytes(),original)

    def test_trace_archive_dedup_snapshot_filter_update_export(self):
        url=self.base+"/traces/t1/bad-case"
        payload={"category":"factual","reason":"incorrect"}
        result=self.client.post(url,json=payload)
        self.assertEqual(result.status_code,200,result.text)
        row=result.json()
        self.assertEqual(self.client.post(url,json=payload).json()["id"],row["id"])
        self.assertEqual(self.client.get(self.bad,params={"source_type":"evaluation"}).json()["total"],0)
        detail=self.bad+"/"+str(row["id"])
        self.assertEqual(self.client.patch(detail,json={**payload,"status":"resolved"}).status_code,422)
        result=self.client.patch(detail,json={**payload,"status":"resolved","resolution_note":"corrected"})
        self.assertEqual(result.json()["status"],"resolved")
        self.assertEqual(self.client.get(self.bad,params={"status":"open"}).json()["total"],0)
        export=self.client.get(self.bad+"/export",params={"status":"resolved"})
        self.assertEqual(export.status_code,200)
        rows=list(csv.DictReader(io.StringIO(export.content.decode("utf-8-sig"))))
        self.assertEqual(rows[0]["question"],"'=2+2")
        conn=sqlite3.connect(self.db)
        conn.execute("DELETE FROM traces WHERE id='t1'")
        conn.commit();conn.close()
        self.assertEqual(self.client.get(detail).json()["answer"],"original answer")
        self.assertEqual(self.client.post(url,json=payload).status_code,404)
        self.assertEqual(self.client.patch(detail,json={**payload,"status":"open"}).json()["status"],"open")

    def test_review_export_pending_and_saved(self):
        def read():
            r=self.client.get(self.rev+"/export")
            self.assertEqual(r.status_code,200,r.text)
            return list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
        self.assertEqual(read()[0]["verdict"],"pending")
        self.client.put(self.rev+"/Q01",json={"verdict":"fail","category":"tool","notes":"=unsafe"})
        row=read()[0]
        self.assertEqual(row["verdict"],"fail")
        self.assertEqual(row["notes"],"'=unsafe")
        self.assertTrue(row["bad_case_id"])

    def test_missing_run_running_and_missing_migration(self):
        self.assertEqual(self.client.get(self.base+"/reviews/unknown").status_code,404)
        status=json.loads(self.run_status.read_text())
        status["status"]="running"
        self.run_status.write_text(json.dumps(status))
        self.app.state.evaluation_manager._active=self.run_id
        self.assertEqual(self.client.put(self.rev+"/Q01",json={"verdict":"pass"}).status_code,409)
        conn=sqlite3.connect(self.db)
        conn.execute("DROP TABLE admin_bad_cases")
        conn.commit();conn.close()
        self.assertEqual(self.client.get(self.bad).status_code,503)
        self.assertEqual(self.client.get(self.bad+"/export").status_code,503)


if __name__ == "__main__":
    unittest.main()

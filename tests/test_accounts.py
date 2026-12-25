"""Isolated V1.2 account lifecycle tests; never use real database/LLM."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import database
from app.api.main import create_app
from app.api.security import hash_password, verify_password
from scripts.database.migrate_documents import migrate
from scripts.database.migrate_accounts import migrate as migrate_accounts

SCHEMA = Path(__file__).parent / "fixtures/baseline_schema_v1_1.sql"
PASSWORD = "test-pass-123"


class AccountsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "test.db"
        c = sqlite3.connect(self.db)
        try:
            c.executescript(SCHEMA.read_text(encoding="utf-8"))
        finally:
            c.close()
        migrate(self.db)
        c = sqlite3.connect(self.db)
        try:
            c.executemany("INSERT INTO users(id,username,password_hash,role) VALUES(?,?,?,?)",
                [(1,"oldadmin",hash_password(PASSWORD),"admin"), (2,"oldstudent",hash_password(PASSWORD),"student")])
            c.execute("INSERT INTO sessions(id,user_id,title) VALUES('prior-session',2,'历史会话')")
            c.commit()
        finally:
            c.close()
        self.enterContext(patch.object(database, "get_db_path", lambda: self.db))
        self.enterContext(patch.dict(os.environ, {"COURSE_QA_SECRET_KEY":"isolated-test-secret-key-0000000000000"}))
        self.client = self.enterContext(TestClient(create_app(evaluation_root=Path(self.tmp.name)/"eval")))
        self.admin = self.auth("oldadmin")
        self.student = self.auth("oldstudent")

    def auth(self, username, password=PASSWORD):
        r = self.client.post("/api/auth/login",json={"username":username,"password":password})
        self.assertEqual(r.status_code,200,r.text)
        return {"Authorization":"Bearer "+r.json()["access_token"]}

    def payload(self, username="newstudent", password=PASSWORD):
        return {"username":username,"password":password,"confirm_password":password}

    def test_registration_validation_and_duplicates(self):
        for change in ({"role":"admin"},{"password":"short"},{"confirm_password":"different-pass"},{"username":"   "},{"username":"a;b"}):
            r=self.client.post("/api/auth/register",json={**self.payload(),**change})
            self.assertEqual(r.status_code,422,r.text)
            self.assertNotIn(PASSWORD,r.text)
        r=self.client.post("/api/auth/register",json=self.payload())
        self.assertEqual(r.status_code,201,r.text)
        self.assertEqual(r.json()["role"],"student")
        self.assertNotIn("password_hash",r.json())
        self.assertEqual(self.client.post("/api/auth/register",json=self.payload("NEWSTUDENT")).status_code,409)
        auth=self.auth("newstudent")
        self.assertEqual(self.client.get("/api/auth/me",headers=auth).json()["role"],"student")
        c=sqlite3.connect(self.db)
        try:
            stored=c.execute("SELECT password_hash FROM users WHERE username='newstudent'").fetchone()[0]
            self.assertNotEqual(stored,PASSWORD)
            self.assertTrue(verify_password(PASSWORD,stored))
        finally:c.close()

    def test_admin_permissions_and_search(self):
        self.assertEqual(self.client.get("/api/admin/users").status_code,401)
        self.assertEqual(self.client.get("/api/admin/users",headers=self.student).status_code,403)
        self.assertEqual(self.client.post("/api/admin/users",headers=self.student,json=self.payload()).status_code,403)
        self.assertEqual(self.client.patch("/api/admin/users/2/status",headers=self.student,json={"is_active":False}).status_code,403)
        self.assertEqual(self.client.put("/api/admin/users/2/password",headers=self.student,json=self.payload()).status_code,403)
        r=self.client.post("/api/admin/users",headers=self.admin,json=self.payload("created01"))
        self.assertEqual(r.status_code,201,r.text)
        self.assertEqual(r.json()["role"],"student")
        self.assertEqual(self.client.get("/api/admin/users",headers=self.admin,params={"q":"created","role":"student","is_active":True}).json()["total"],1)
        data=self.client.get("/api/admin/users",headers=self.admin,params={"limit":1,"offset":1}).json()
        self.assertEqual(data["total"],3)
        self.assertEqual(len(data["items"]),1)
        self.assertNotIn("password",data["items"][0])
        self.assertNotIn("password_hash",data["items"][0])
        for method,path,body in [
            ("patch","/api/admin/users/1/status",{"is_active":False}),
            ("put","/api/admin/users/1/password",{"password":PASSWORD,"confirm_password":PASSWORD}),
        ]:
            self.assertEqual(getattr(self.client,method)(path,headers=self.admin,json=body).status_code,403)

    def test_disable_reenable_revoke_and_keep_history(self):
        r=self.client.patch("/api/admin/users/2/status",headers=self.admin,json={"is_active":False})
        self.assertEqual(r.status_code,200,r.text)
        self.assertFalse(r.json()["is_active"])
        self.assertEqual(self.client.get("/api/auth/me",headers=self.student).status_code,401)
        self.assertEqual(self.client.get("/api/sessions",headers=self.student).status_code,401)
        self.assertEqual(self.client.post("/api/auth/login",json={"username":"oldstudent","password":PASSWORD}).status_code,401)
        self.assertEqual(self.client.patch("/api/admin/users/2/status",headers=self.admin,json={"is_active":True}).status_code,200)
        self.assertEqual(self.client.get("/api/auth/me",headers=self.student).status_code,401)
        new=self.auth("oldstudent")
        response=self.client.get("/api/sessions",headers=new)
        self.assertEqual(response.status_code,200,response.text)
        self.assertIn("prior-session",response.text)
        # Identical state update is idempotent and keeps the current token.
        self.client.patch("/api/admin/users/2/status",headers=self.admin,json={"is_active":True})
        self.assertEqual(self.client.get("/api/auth/me",headers=new).status_code,200)

    def test_reset_password_revoke_and_protected_data(self):
        new_password="new-pass-123"
        r=self.client.put("/api/admin/users/2/password",headers=self.admin,json={"password":new_password,"confirm_password":new_password})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(self.client.get("/api/auth/me",headers=self.student).status_code,401)
        self.assertEqual(self.client.post("/api/auth/login",json={"username":"oldstudent","password":PASSWORD}).status_code,401)
        self.assertEqual(self.client.get("/api/auth/me",headers=self.auth("oldstudent",new_password)).status_code,200)
        self.assertEqual(self.client.patch("/api/admin/users/999/status",headers=self.admin,json={"is_active":False}).status_code,404)
        self.assertEqual(self.client.patch("/api/admin/users/2/status",headers=self.admin,json={"is_active":"false"}).status_code,422)

    def test_migration_idempotent_and_version_unchanged(self):
        migrate_accounts(self.db)
        # Run the explicit migration on a truly unextended, isolated V1.2 fixture.
        other = Path(self.tmp.name) / "legacy.db"
        c = sqlite3.connect(other)
        try:
            c.executescript(SCHEMA.read_text(encoding="utf-8"))
            c.execute("INSERT INTO users(username,password_hash,role) VALUES('legacy','hash','student')")
            c.commit()
        finally: c.close()
        migrate(other)
        migrate_accounts(other)
        backups=list((other.parent/"backups").glob("accounts_*.db"))
        self.assertEqual(len(backups),1)
        c=sqlite3.connect(backups[0])
        try:
            self.assertNotIn("is_active", {r[1] for r in c.execute("PRAGMA table_info(users)")})
            self.assertEqual(c.execute("SELECT username FROM users").fetchone()[0],"legacy")
        finally: c.close()
        c=sqlite3.connect(other)
        try:
            self.assertEqual(c.execute("SELECT is_active,token_version FROM users").fetchone(),(1,0))
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0],2)
        finally: c.close()
        c=sqlite3.connect(self.db)
        try:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0],2)
            self.assertEqual(c.execute("SELECT count(*) FROM users").fetchone()[0],2)
            self.assertEqual(c.execute("SELECT count(*) FROM sessions").fetchone()[0],1)
            self.assertEqual(c.execute("PRAGMA foreign_key_check").fetchall(),[])
        finally:c.close()


if __name__ == "__main__":
    unittest.main()

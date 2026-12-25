from __future__ import annotations

import gc
import shutil
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

import app.database as database_module
import app.api.security as security_module
import app.api.dependencies as dependencies_module
import app.api.repositories as repositories_module
import app.api.session_store as session_store_module
from app.api.main import create_app
from app.api.repositories import create_user
from app.api.security import hash_password

def create_test_database(path):
    from scripts.database.migrate_documents import migrate as migrate_documents
    from scripts.database.migrate_quality import migrate as migrate_quality
    from scripts.database.migrate_regression import migrate as migrate_regression
    from app.api.accounts import ensure_account_schema
    schema = Path(__file__).resolve().parents[1] / "deploy" / "seed_schema.sql"
    conn = sqlite3.connect(path)
    try:
        conn.executescript(schema.read_text(encoding="utf-8-sig"))
        conn.commit()
    finally:
        conn.close()
    for migrate in (migrate_documents, migrate_quality, migrate_regression):
        migrate(path)
    conn = sqlite3.connect(path)
    try:
        ensure_account_schema(conn)
    finally:
        conn.close()



class FakeAgent:
    def __init__(self):
        self.calls = []

    def run(self, question: str):
        self.calls.append(question)
        return SimpleNamespace(
            answer=f"测试回答：{question}",
            tool_trace=[],
            citations=[{
                "index": 1,
                "evidence_id": "E1",
                "source_title": "软件工程导论（第6版）",
                "chapter_no": 1,
                "chapter_title": "软件工程概述",
                "printed_pages": [5],
            }],
            citation_status="verified",
            usage={"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
        )

    def close(self):
        pass


def _prepare_isolated_test_database(db_path: Path) -> None:
    """Clear application data from the temporary test copy, never the real DB."""
    conn = sqlite3.connect(db_path)
    try:
        # This connection points only to the TemporaryDirectory copy. Disable
        # FK checks while clearing dependent tables in a deterministic order.
        conn.execute("PRAGMA foreign_keys = OFF")
        tables = [
            "messages",
            "bad_cases",
            "eval_results",
            "traces",
            "sessions",
            "chunks",
            "documents",
            "eval_runs",
            "eval_cases",
            "course_info",
            "users",
        ]
        existing = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in tables:
            if table in existing:
                conn.execute(f'DELETE FROM "{table}"')
        if "sqlite_sequence" in existing:
            conn.execute("DELETE FROM sqlite_sequence")
        conn.commit()
    finally:
        conn.close()


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "AIAgentDB.db"
        create_test_database(self.db_path)

        # Track every application DB connection opened during this test. This
        # is a test-only safety net: the app's normal repository methods still
        # own and close their connections, while teardown closes any handle
        # accidentally left open before deleting the temporary SQLite file.
        self._tracked_db_connections = []
        self._connect_db_patchers = []
        original_connect_db = database_module.connect_db

        def tracked_connect_db(*args, **kwargs):
            conn = original_connect_db(*args, **kwargs)
            self._tracked_db_connections.append(conn)
            return conn

        for module in (
            database_module,
            dependencies_module,
            repositories_module,
            session_store_module,
        ):
            patcher = patch.object(module, "connect_db", tracked_connect_db)
            patcher.start()
            self._connect_db_patchers.append(patcher)

        # Patch both modules that resolve the database path, and restore the
        # original functions after each test so no later test can use a deleted
        # TemporaryDirectory path.
        self.db_path_patch = patch.object(database_module, "get_db_path", lambda: self.db_path)
        self.security_db_path_patch = patch.object(security_module, "get_db_path", lambda: self.db_path)
        self.db_path_patch.start()
        self.security_db_path_patch.start()
        self.addCleanup(self.security_db_path_patch.stop)
        self.addCleanup(self.db_path_patch.stop)

        self.student_id = create_user("student01", hash_password("student-pass-123"), "student")
        self.admin_id = create_user("admin01", hash_password("admin-pass-123"), "admin")
        self.other_id = create_user("student02", hash_password("student-pass-456"), "student")
        self.app = create_app(agent_factory=FakeAgent)
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.student_token = self._login("student01", "student-pass-123")
        self.admin_token = self._login("admin01", "admin-pass-123")
        self.other_token = self._login("student02", "student-pass-456")

    def tearDown(self):
        # Stop the ASGI lifespan first, then close any remaining DB handles.
        # On Windows an open SQLite handle prevents TemporaryDirectory from
        # deleting AIAgentDB.db (WinError 32).
        try:
            client = getattr(self, "client", None)
            if client is not None:
                client.__exit__(None, None, None)
        finally:
            self.client = None
            self.app = None

            for conn in reversed(getattr(self, "_tracked_db_connections", [])):
                try:
                    conn.close()  # idempotent; also closes any leaked handle
                except Exception:
                    pass
            self._tracked_db_connections = []

            for patcher in reversed(getattr(self, "_connect_db_patchers", [])):
                try:
                    patcher.stop()
                except RuntimeError:
                    pass
            self._connect_db_patchers = []

            # Release any short-lived references held by the test client or
            # SQLite wrappers before removing the temporary directory.
            gc.collect()

            # Antivirus/indexer scans can briefly retain a just-closed file on
            # Windows. Retry a few times, but do not silently ignore failure.
            last_error = None
            for attempt in range(5):
                try:
                    self.temp_dir.cleanup()
                    last_error = None
                    break
                except PermissionError as exc:
                    last_error = exc
                    gc.collect()
                    time.sleep(0.2 * (attempt + 1))
            if last_error is not None:
                raise last_error

    def _login(self, username, password):
        response = self.client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access_token"]

    def _headers(self, token):
        return {"Authorization": f"Bearer {token}"}

    def test_login_and_current_user(self):
        response = self.client.get("/api/auth/me", headers=self._headers(self.student_token))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["role"], "student")
        bad = self.client.post("/api/auth/login", json={"username": "student01", "password": "wrong-pass"})
        self.assertEqual(bad.status_code, 401)

    def test_session_chat_trace_and_history(self):
        headers = self._headers(self.student_token)
        created = self.client.post("/api/sessions", headers=headers, json={"title": "新会话"})
        self.assertEqual(created.status_code, 201, created.text)
        sid = created.json()["id"]

        sent = self.client.post(
            f"/api/sessions/{sid}/messages",
            headers=headers,
            json={"question": "什么是软件工程？"},
        )
        self.assertEqual(sent.status_code, 200, sent.text)
        body = sent.json()
        self.assertEqual(body["status"], "answered")
        self.assertEqual(body["citation_status"], "verified")
        self.assertTrue(body["trace_saved"])
        self.assertTrue(body["trace_id"])

        messages = self.client.get(f"/api/sessions/{sid}/messages", headers=headers)
        self.assertEqual(messages.status_code, 200)
        self.assertEqual([x["role"] for x in messages.json()], ["user", "assistant"])
        self.assertEqual(messages.json()[1]["trace_id"], body["trace_id"])
        self.assertEqual(messages.json()[1]["citation_status"], "verified")
        self.assertEqual(len(messages.json()[1]["citations"]), 1)

        listed = self.client.get("/api/sessions", headers=headers)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()[0]["id"], sid)
        self.assertIn("什么是软件工程", listed.json()[0]["title"])

        traces = self.client.get("/api/admin/traces", headers=self._headers(self.admin_token))
        self.assertEqual(traces.status_code, 200)
        self.assertEqual(traces.json()[0]["id"], body["trace_id"])
        detail = self.client.get(f"/api/admin/traces/{body['trace_id']}", headers=self._headers(self.admin_token))
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["steps"], [])
        self.assertEqual(len(detail.json()["citations"]), 1)
        self.assertEqual(detail.json()["citations"][0]["source_title"], "软件工程导论（第6版）")

        student_detail = self.client.get(
            f"/api/admin/traces/{body['trace_id']}",
            headers=self._headers(self.student_token),
        )
        self.assertEqual(student_detail.status_code, 403)

    def test_citations_are_persisted_when_trace_insert_fails(self):
        headers = self._headers(self.student_token)
        created = self.client.post("/api/sessions", headers=headers, json={})
        sid = created.json()["id"]

        with patch("app.api.routers.sessions.save_success_trace", return_value=None):
            sent = self.client.post(
                f"/api/sessions/{sid}/messages", headers=headers,
                json={"question": "测试 Trace 写入失败时的引用保存"},
            )
        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertFalse(sent.json()["trace_saved"])
        history = self.client.get(f"/api/sessions/{sid}/messages", headers=headers)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(len(history.json()[-1]["citations"]), 1)
        self.assertIsNone(history.json()[-1]["trace_id"])

    def test_no_evidence_citation_status_is_restored_from_history(self):
        headers = self._headers(self.student_token)
        created = self.client.post("/api/sessions", headers=headers, json={})
        sid = created.json()["id"]
        sent = self.client.post(
            f"/api/sessions/{sid}/messages", headers=headers,
            json={"question": "测试一个没有教材依据的问题"},
        )
        self.assertEqual(sent.status_code, 200, sent.text)
        trace_id = sent.json()["trace_id"]

        conn = database_module.connect_db()
        try:
            conn.execute("UPDATE traces SET citation_status = 'no_evidence' WHERE id = ?", (trace_id,))
            conn.execute("UPDATE messages SET citations_json = '[]' WHERE trace_id = ?", (trace_id,))
            conn.commit()
        finally:
            conn.close()

        history = self.client.get(f"/api/sessions/{sid}/messages", headers=headers)
        self.assertEqual(history.status_code, 200, history.text)
        assistant_message = history.json()[-1]
        self.assertEqual(assistant_message["role"], "assistant")
        self.assertEqual(assistant_message["citation_status"], "no_evidence")
        self.assertEqual(assistant_message["citations"], [])

    def test_multi_turn_context_is_loaded_from_sqlite(self):
        headers = self._headers(self.student_token)
        created = self.client.post("/api/sessions", headers=headers, json={})
        sid = created.json()["id"]
        first = self.client.post(
            f"/api/sessions/{sid}/messages", headers=headers,
            json={"question": "第一轮问题：什么是软件工程？"},
        )
        self.assertEqual(first.status_code, 200, first.text)
        second = self.client.post(
            f"/api/sessions/{sid}/messages", headers=headers,
            json={"question": "它的主要目标是什么？"},
        )
        self.assertEqual(second.status_code, 200, second.text)
        calls = self.app.state.react_agent.calls
        self.assertEqual(len(calls), 2)
        self.assertIn("历史对话", calls[1])
        self.assertIn("第一轮问题：什么是软件工程？", calls[1])
        self.assertEqual(second.json()["history_turns"], 2)

    def test_admin_cannot_access_student_session_api(self):
        headers = self._headers(self.admin_token)
        listed = self.client.get("/api/sessions", headers=headers)
        self.assertEqual(listed.status_code, 403)
        created = self.client.post("/api/sessions", headers=headers, json={"title": "admin session"})
        self.assertEqual(created.status_code, 403)

    def test_user_cannot_access_another_users_session_or_admin_trace(self):
        headers1 = self._headers(self.student_token)
        headers2 = self._headers(self.other_token)
        created = self.client.post("/api/sessions", headers=headers1, json={})
        sid = created.json()["id"]
        response = self.client.get(f"/api/sessions/{sid}/messages", headers=headers2)
        self.assertEqual(response.status_code, 404)
        admin_response = self.client.get("/api/admin/traces", headers=headers1)
        self.assertEqual(admin_response.status_code, 403)

    def test_delete_session_cascades_messages_and_traces(self):
        headers = self._headers(self.student_token)
        created = self.client.post("/api/sessions", headers=headers, json={})
        sid = created.json()["id"]
        sent = self.client.post(f"/api/sessions/{sid}/messages", headers=headers, json={"question": "测试问题"})
        self.assertEqual(sent.status_code, 200)
        deleted = self.client.delete(f"/api/sessions/{sid}", headers=headers)
        self.assertEqual(deleted.status_code, 200)
        messages = self.client.get(f"/api/sessions/{sid}/messages", headers=headers)
        self.assertEqual(messages.status_code, 404)

    def test_session_survives_app_restart(self):
        headers = self._headers(self.student_token)
        created = self.client.post("/api/sessions", headers=headers, json={"title": "持久化测试"})
        sid = created.json()["id"]
        self.client.__exit__(None, None, None)
        self.app = create_app(agent_factory=FakeAgent)
        self.client = TestClient(self.app)
        self.client.__enter__()
        token = self._login("student01", "student-pass-123")
        response = self.client.get("/api/sessions", headers=self._headers(token))
        self.assertEqual(response.status_code, 200)
        self.assertIn(sid, [item["id"] for item in response.json()])


if __name__ == "__main__":
    unittest.main()

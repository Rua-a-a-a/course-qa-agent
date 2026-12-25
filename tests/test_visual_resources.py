from __future__ import annotations

import base64
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.database as database
import app.api.security as security
import app.api.visual_resources as visuals
from app.api.main import create_app
from app.api.repositories import create_user
from test_backend import create_test_database

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
)


def cite(n, path=None):
    return {
        "index": n, "evidence_id": f"E{n}", "chunk_id": f"visual-{n}",
        "chunk_type": "visual_asset", "image_path": path or f"visual_assets/figures/{n}.png",
        "asset_no": f"图1.{n}", "source_title": "测试教材", "chapter_no": 1,
        "section_id": "1.1.2", "printed_pages": [4],
    }


class VisualApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "AIAgentDB.db"
        create_test_database(self.db)
        for module, name, value in [(database, "get_db_path", lambda: self.db),
                                    (security, "get_db_path", lambda: self.db),
                                    (visuals, "VISUAL_ROOT", self.root / "visual_assets")]:
            p = patch.object(module, name, value)
            p.start()
            self.addCleanup(p.stop)
        (visuals.VISUAL_ROOT / "figures").mkdir(parents=True)
        student = create_user("student", "unused", "student")
        other = create_user("other", "unused", "student")
        admin = create_user("admin", "unused", "admin")
        self.tokens = {
            name: {"Authorization": "Bearer " + security.create_access_token(uid)[0]}
            for name, uid in [("student", student), ("other", other), ("admin", admin)]
        }
        self.citations = [
            {"chunk_id": "text", "chunk_type": "body_text"},
            cite(1), cite(9, "visual_assets/figures/1.png"), cite(2), cite(3), cite(4),
        ]
        conn = database.connect_db()
        try:
            conn.execute("INSERT INTO documents(id,filename,file_type,file_path) VALUES ('doc','test','txt','test')")
            for c in [cite(1), cite(2), cite(3), cite(4)]:
                self._insert_chunk(conn, c)
                (self.root / c["image_path"]).write_bytes(PNG)
            conn.commit()
        finally:
            conn.close()

        def fake_agent():
            return SimpleNamespace(run=lambda question: SimpleNamespace(
                answer="教材测试回答【1】", citations=self.citations, citation_status="verified",
                tool_trace=[], usage={}, status="answered",
            ))
        self.client = TestClient(create_app(agent_factory=fake_agent))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        r = self.client.post("/api/sessions", json={"title": "视觉测试"}, headers=self.tokens["student"])
        self.assertEqual(r.status_code, 201)
        self.sid = r.json()["id"]
        r = self.client.post(f"/api/sessions/{self.sid}/messages", json={"question": "图1.1"}, headers=self.tokens["student"])
        self.assertEqual(r.status_code, 200, r.text)
        self.mid = r.json()["message_id"]
        self.assertIsInstance(self.mid, int)

    def _insert_chunk(self, conn, c):
        conn.execute(
            """INSERT INTO chunks(id,doc_id,chunk_idx,content,source_file,course,chapter,chunk_type,image_path)
               VALUES(?, 'doc', ?, 'test','test','软件工程','1','visual_asset',?)""",
            (c["chunk_id"], c["index"], c["image_path"]),
        )

    def _get(self, index=1, who="student", sid=None, mid=None):
        return self.client.get(
            f"/api/sessions/{sid or self.sid}/messages/{mid or self.mid}/visuals/{index}",
            headers=self.tokens.get(who, {}),
        )

    def _replace_path(self, path, *, update_chunk=True):
        data = [cite(1, path)]
        conn = database.connect_db()
        try:
            conn.execute("UPDATE messages SET citations_json=? WHERE id=?", (json.dumps(data), self.mid))
            if update_chunk:
                conn.execute("UPDATE chunks SET image_path=? WHERE id='visual-1'", (path,))
            conn.commit()
        finally:
            conn.close()

    def test_fresh_answer_and_history_share_persisted_id_and_image(self):
        r = self._get()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, PNG)
        self.assertEqual(r.headers["content-type"], "image/png")
        self.assertEqual(r.headers["cache-control"], "private, no-store")
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        history = self.client.get(f"/api/sessions/{self.sid}/messages", headers=self.tokens["student"]).json()
        self.assertEqual(history[-1]["id"], self.mid)
        self.assertEqual(history[-1]["citations"][1]["printed_pages"], [4])

    def test_only_first_three_unique_visual_citations(self):
        self.assertEqual(visuals.selected_visual_indices(self.citations), [1, 3, 4])
        for index in (1, 3, 4):
            self.assertEqual(self._get(index).status_code, 200)
        for index in (0, 2, 5, 99):
            self.assertEqual(self._get(index).status_code, 404)

    def test_unauthenticated_and_other_users(self):
        self.assertEqual(self._get(who="anonymous").status_code, 401)
        self.assertEqual(self._get(who="other").status_code, 404)
        self.assertEqual(self._get(who="admin").status_code, 403)
        self.assertEqual(self._get(sid="incorrect").status_code, 404)
        self.assertEqual(self._get(mid=self.mid - 1).status_code, 404)

    def test_oversize_id_rejected(self):
        self.assertEqual(self._get(mid=10**30).status_code, 422)

    def test_logical_delete_preserves_authorized_historical_picture(self):
        conn = database.connect_db()
        try:
            conn.execute("UPDATE documents SET status='deleted',is_current=0 WHERE id='doc'")
            conn.execute("UPDATE chunks SET status='deleted',vector_status='deleted' WHERE doc_id='doc'")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self._get().status_code, 200)
        self.assertEqual(self._get(who="other").status_code, 404)

    def test_deleted_session_has_no_image_access(self):
        r = self.client.delete(f"/api/sessions/{self.sid}", headers=self.tokens["student"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self._get().status_code, 404)

    def test_tampered_citation_path_not_equal_to_database(self):
        self._replace_path("visual_assets/figures/2.png", update_chunk=False)
        self.assertEqual(self._get(0).status_code, 404)

    def test_traversal_absolute_windows_and_nonimage_paths_rejected(self):
        (self.root / "secret.png").write_bytes(PNG)
        for path in ("visual_assets/../secret.png", "visual_assets/figures/../../secret.png",
                     "/secret.png", "C:/secret.png", "visual_assets/figures/..\\..\\secret.png",
                     "visual_assets/figures/1.png:secret", "visual_assets/figures/x.svg"):
            with self.subTest(path=path):
                self._replace_path(path)
                self.assertEqual(self._get(0).status_code, 404)

    def test_missing_or_invalid_image_does_not_leak_path(self):
        file = visuals.VISUAL_ROOT / "figures/1.png"
        file.write_bytes(b"<svg></svg>")
        r = self._get()
        self.assertEqual(r.status_code, 404)
        self.assertNotIn(str(self.root), r.text)
        file.unlink()
        self.assertEqual(self._get().status_code, 404)

    def test_symlink_escape_rejected(self):
        outside = self.root / "secret.png"
        outside.write_bytes(PNG)
        link = visuals.VISUAL_ROOT / "figures/escape.png"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("Symlink creation unavailable on this OS")
        self._replace_path("visual_assets/figures/escape.png")
        self.assertEqual(self._get(0).status_code, 404)

    def test_legacy_or_invalid_citations_do_not_grant_access(self):
        conn = database.connect_db()
        try:
            for payload in ('{}', 'invalid', '[null,{"chunk_type":"visual_asset"}]'):
                conn.execute("UPDATE messages SET citations_json=? WHERE id=?", (payload, self.mid))
                conn.commit()
                self.assertEqual(self._get(0).status_code, 404)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.database as database_module
import app.api.dependencies as dependencies_module
import app.api.document_repository as document_repository_module
import app.api.routers.documents as documents_router_module
import app.api.repositories as repositories_module
import app.api.security as security_module
from app.api.main import create_app
from app.api.repositories import create_user
from app.api.security import hash_password


class DocumentsApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.db_path = self.root / "AIAgentDB.db"
        self.upload_dir = self.root / "uploads"
        self.upload_dir.mkdir()
        conn = sqlite3.connect(self.db_path)
        try:
            conn.executescript(
                """
                PRAGMA foreign_keys=ON;
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('student','admin')),
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE TABLE documents (
                    id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    file_type TEXT NOT NULL CHECK(file_type IN ('pdf','md','txt')),
                    file_path TEXT NOT NULL,
                    course TEXT NOT NULL DEFAULT '软件工程',
                    chapter TEXT NOT NULL DEFAULT '未分类',
                    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','deleted')),
                    uploaded_by INTEGER,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                    processing_status TEXT NOT NULL DEFAULT 'pending'
                      CHECK(processing_status IN ('pending','processing','indexed','failed','deleting','deleted')),
                    processing_error TEXT,
                    file_size_bytes INTEGER,
                    file_sha256 TEXT,
                    processed_at TEXT,
                    index_collection TEXT,
                    index_model TEXT,
                    document_title TEXT,
                    document_key TEXT,
                    version_no INTEGER NOT NULL DEFAULT 1 CHECK(version_no > 0),
                    is_current INTEGER NOT NULL DEFAULT 0 CHECK(is_current IN (0,1)),
                    review_status TEXT NOT NULL DEFAULT 'pending_review'
                      CHECK(review_status IN ('pending_review','accepted','rejected')),
                    source_kind TEXT NOT NULL DEFAULT 'upload'
                      CHECK(source_kind IN ('upload','curated_jsonl')),
                    source_pdf_sha256 TEXT,
                    published_at TEXT,
                    deleted_at TEXT,
                    FOREIGN KEY(uploaded_by) REFERENCES users(id)
                );
                CREATE TABLE chunks (
                    id TEXT PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    chunk_idx INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    source_file TEXT NOT NULL,
                    course TEXT NOT NULL,
                    chapter TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','deleted')),
                    vector_status TEXT NOT NULL DEFAULT 'pending'
                      CHECK(vector_status IN ('pending','indexed','failed','delete_pending','deleted')),
                    vector_error TEXT,
                    indexed_at TEXT,
                    chunk_type TEXT,
                    chapter_no INTEGER,
                    chapter_title TEXT,
                    section_id TEXT,
                    section_title TEXT,
                    printed_page_start INTEGER,
                    printed_page_end INTEGER,
                    printed_pages_json TEXT,
                    pdf_file_page_indices_json TEXT,
                    source_page_ids_json TEXT,
                    source_title TEXT,
                    source_author TEXT,
                    source_pdf_sha256 TEXT,
                    content_hash TEXT,
                    contains_formula INTEGER NOT NULL DEFAULT 0,
                    rag_ready INTEGER NOT NULL DEFAULT 0,
                    review_status TEXT NOT NULL DEFAULT 'legacy',
                    asset_id TEXT,
                    asset_type TEXT,
                    asset_no TEXT,
                    image_path TEXT,
                    label TEXT,
                    metadata_json TEXT,
                    FOREIGN KEY(doc_id) REFERENCES documents(id) ON DELETE CASCADE,
                    UNIQUE(doc_id, chunk_idx)
                );
                """
            )
            conn.commit()
        finally:
            conn.close()

        self.patches = []
        for module, name in [
            (database_module, "get_db_path"),
            (security_module, "get_db_path"),
        ]:
            patcher = patch.object(module, name, lambda: self.db_path)
            patcher.start()
            self.patches.append(patcher)
        for module in (dependencies_module, repositories_module, document_repository_module):
            patcher = patch.object(module, "connect_db", database_module.connect_db)
            patcher.start()
            self.patches.append(patcher)
        self.upload_patch = patch.object(documents_router_module, "UPLOAD_DIR", self.upload_dir)
        self.upload_patch.start()
        self.patches.append(self.upload_patch)

        self.admin_id = create_user("admin01", hash_password("admin-pass-123"), "admin")
        self.student_id = create_user("student01", hash_password("student-pass-123"), "student")
        self.client = TestClient(create_app(agent_factory=lambda: None))
        self.client.__enter__()
        self.admin_token = self._login("admin01", "admin-pass-123")
        self.student_token = self._login("student01", "student-pass-123")

    def tearDown(self):
        try:
            self.client.__exit__(None, None, None)
        finally:
            for patcher in reversed(self.patches):
                patcher.stop()
            self.temp_dir.cleanup()

    def _login(self, username, password):
        response = self.client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access_token"]

    @staticmethod
    def _headers(token, filename="chapter1.txt", title="软件工程导论"):
        from urllib.parse import quote
        return {
            "Authorization": f"Bearer {token}",
            "X-Filename": quote(filename),
            "X-Document-Title": quote(title),
            "Content-Type": "application/octet-stream",
        }

    def _upload(self, content: bytes, filename="chapter1.txt", title="软件工程导论"):
        return self.client.post(
            "/api/admin/documents/upload",
            headers=self._headers(self.admin_token, filename, title),
            content=content,
        )

    def test_student_cannot_access_document_admin_api(self):
        response = self.client.get(
            "/api/admin/documents",
            headers={"Authorization": f"Bearer {self.student_token}"},
        )
        self.assertEqual(response.status_code, 403)

    def test_upload_and_duplicate_content_rejection(self):
        content = "第1章 软件工程\n[印刷页码：1]\n软件工程是工程学科。".encode("utf-8")
        first = self._upload(content)
        self.assertEqual(first.status_code, 201, first.text)
        item = first.json()["document"]
        self.assertEqual(item["version_no"], 1)
        self.assertEqual(item["is_current"], 0)
        self.assertEqual(item["review_status"], "pending_review")
        self.assertTrue((self.upload_dir / item["id"] / "chapter1.txt").is_file())

        duplicate = self._upload(content)
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()["detail"]["existing_document_id"], item["id"])

    def test_same_title_different_content_creates_next_version(self):
        first = self._upload(b"# Chapter 1\n[printed_page: 1]\nFirst content")
        second = self._upload(b"# Chapter 1\n[printed_page: 1]\nSecond content")
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(second.status_code, 201, second.text)
        self.assertEqual(first.json()["document"]["version_no"], 1)
        self.assertEqual(second.json()["document"]["version_no"], 2)
        self.assertEqual(second.json()["document"]["is_current"], 0)

    def test_logical_delete_and_manual_restore(self):
        created = self._upload(b"# Chapter 1\n[printed_page: 1]\nContent")
        self.assertEqual(created.status_code, 201, created.text)
        doc_id = created.json()["document"]["id"]

        deleted = self.client.delete(
            f"/api/admin/documents/{doc_id}",
            headers={"Authorization": f"Bearer {self.admin_token}"},
        )
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["document"]["status"], "deleted")

        restored = self.client.post(
            f"/api/admin/documents/{doc_id}/restore",
            headers={"Authorization": f"Bearer {self.admin_token}"},
        )
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored.json()["document"]["status"], "active")
        self.assertEqual(restored.json()["document"]["is_current"], 0)
        self.assertEqual(restored.json()["document"]["processing_status"], "pending")

    def test_curated_baseline_logical_delete_and_manual_restore(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """INSERT INTO documents(id,filename,file_type,file_path,source_kind,
                          status,is_current,review_status,processing_status,published_at)
                   VALUES('curated','textbook_ch1_3.jsonl','txt','data/chunks/textbook_ch1_3.jsonl',
                          'curated_jsonl','active',1,'accepted','indexed',datetime('now'))"""
            )
            conn.commit()
        finally:
            conn.close()
        headers = {"Authorization": f"Bearer {self.admin_token}"}
        deleted = self.client.delete("/api/admin/documents/curated", headers=headers)
        restored = self.client.post("/api/admin/documents/curated/restore", headers=headers)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(restored.status_code, 200, restored.text)
        item = self.client.get("/api/admin/documents/curated", headers=headers).json()
        self.assertEqual((item["status"], item["is_current"]), ("active", 0))

    def test_publish_api_requires_admin_and_accepted_review(self):
        created = self._upload(b"# Chapter 4\n[printed_page: 80]\nTest material")
        self.assertEqual(created.status_code, 201, created.text)
        doc_id = created.json()["document"]["id"]
        url = f"/api/admin/documents/{doc_id}/publish"
        student = self.client.post(url, headers={"Authorization": f"Bearer {self.student_token}"})
        self.assertEqual(student.status_code, 403)
        admin = self.client.post(url, headers={"Authorization": f"Bearer {self.admin_token}"})
        self.assertEqual(admin.status_code, 409)
        with patch("app.managed_index.publish_document", return_value={"status":"published"}) as fn:
            result = self.client.post(url, headers={"Authorization": f"Bearer {self.admin_token}"})
            self.assertEqual(result.status_code, 200)
            fn.assert_called_once_with(doc_id)

    def test_full_management_workflow_and_summary(self):
        # Actual HTTP endpoints and isolated SQLite; only GPU/Chroma are simulated.
        from test_managed_index import FakeCollection, fake_embed
        from app import managed_index
        headers = {"Authorization": f"Bearer {self.admin_token}"}
        content = "[印刷页码：80]\n第4章 测试章节\n4.1 测试小节\n临时 OCR 测试文本。".encode()
        uploaded = self._upload(content)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        doc_id = uploaded.json()["document"]["id"]
        url = f"/api/admin/documents/{doc_id}"
        self.assertEqual(self.client.post(url+"/process", headers=headers).status_code, 200)
        chunk = self.client.get(url+"/chunks", headers=headers).json()["items"][0]
        patched = self.client.patch(url+"/chunks/"+chunk["id"], headers=headers,
                                    json={"content": "校对文本", "printed_pages": [81]})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(self.client.post(url+"/review", headers=headers, json={"decision":"accept"}).status_code, 200)
        with patch.object(managed_index, "managed_collection", return_value=FakeCollection()), patch("app.embedding.embed", side_effect=fake_embed):
            published = self.client.post(url+"/publish", headers=headers)
            self.assertEqual(published.status_code, 200, published.text)
            summary = self.client.get("/api/admin/documents", headers=headers).json()["summary"]
            self.assertEqual((summary["current_documents"],summary["searchable_chunks"]), (1,1))
            current = self.client.get(url, headers=headers).json()
            self.assertEqual(current["is_current"], 1)
            self.assertEqual(self.client.delete(url, headers=headers).status_code, 200)
            summary = self.client.get("/api/admin/documents", headers=headers).json()["summary"]
            self.assertEqual((summary["current_documents"],summary["searchable_chunks"]), (0,0))
            self.assertEqual(self.client.post(url+"/restore", headers=headers).status_code, 200)
            self.assertEqual(self.client.get(url, headers=headers).json()["is_current"], 0)
            self.assertEqual(self.client.post(url+"/publish", headers=headers).status_code, 200)
            self.assertEqual(self.client.get(url+"/chunks", headers=headers).json()["items"][0]["printed_pages"], [81])

    def test_document_list_summary_is_global_not_page_local(self):
        first = self._upload(b"first")
        second = self._upload(b"second")
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        headers = {"Authorization": f"Bearer {self.admin_token}"}
        result = self.client.get("/api/admin/documents?limit=1&offset=0", headers=headers).json()
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["summary"]["pending_review_documents"], 2)
        self.assertEqual(result["summary"]["current_documents"], 0)
        self.assertEqual(result["summary"]["searchable_chunks"], 0)
        self.assertEqual(result["summary"]["cleanup_pending_chunks"], 0)
        self.client.delete(f"/api/admin/documents/{first.json()['document']['id']}", headers=headers)
        result = self.client.get("/api/admin/documents?include_deleted=false", headers=headers).json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["summary"]["pending_review_documents"], 1)

    def test_admin_can_list_and_read_document_without_local_path_leak(self):
        created = self._upload(b"# Chapter 1\n[printed_page: 1]\nContent")
        self.assertEqual(created.status_code, 201, created.text)
        doc_id = created.json()["document"]["id"]
        headers = {"Authorization": f"Bearer {self.admin_token}"}

        listed = self.client.get("/api/admin/documents?limit=10&offset=0", headers=headers)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["total"], 1)
        self.assertEqual(listed.json()["items"][0]["id"], doc_id)
        self.assertNotIn("file_path", listed.json()["items"][0])

        detail = self.client.get(f"/api/admin/documents/{doc_id}", headers=headers)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["document_title"], "软件工程导论")
        self.assertNotIn("file_path", detail.json())

    def test_invalid_pdf_signature_is_rejected(self):
        response = self._upload(b"this is not a pdf", filename="scan.pdf")
        self.assertEqual(response.status_code, 415)

    def test_unsupported_extension_is_rejected(self):
        response = self._upload(b"hello", filename="notes.jsonl")
        self.assertEqual(response.status_code, 415)

    def test_process_text_file_creates_reviewable_chunks_and_acceptance_does_not_publish(self):
        content = (
            "[印刷页码：1]\n"
            "第1章 软件工程学概述\n"
            "1.1 软件危机\n"
            "软件危机是软件开发和维护过程中遇到的一系列严重问题。\n"
            "软件工程通过系统化方法改进软件开发过程。"
        ).encode("utf-8")
        uploaded = self._upload(content)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        doc_id = uploaded.json()["document"]["id"]
        headers = {"Authorization": f"Bearer {self.admin_token}"}

        processed = self.client.post(f"/api/admin/documents/{doc_id}/process", headers=headers)
        self.assertEqual(processed.status_code, 200, processed.text)
        result = processed.json()
        self.assertEqual(result["chunk_count"], 1)
        self.assertEqual(result["rag_ready_count"], 1)
        self.assertFalse(result["published"])

        listed = self.client.get(f"/api/admin/documents/{doc_id}/chunks", headers=headers)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["total"], 1)
        chunk = listed.json()["items"][0]
        self.assertEqual(chunk["printed_pages"], [1])
        self.assertEqual(chunk["chapter_no"], 1)
        self.assertEqual(chunk["section_id"], "1.1")
        self.assertNotIn("pdf_file_page_indices", chunk)

        reviewed = self.client.post(
            f"/api/admin/documents/{doc_id}/review",
            headers=headers, json={"decision": "accept"},
        )
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        self.assertEqual(reviewed.json()["review_status"], "accepted")
        self.assertFalse(reviewed.json()["published"])
        detail = self.client.get(f"/api/admin/documents/{doc_id}", headers=headers).json()
        self.assertEqual(detail["is_current"], 0)
        self.assertIsNone(detail["published_at"])

    def test_missing_printed_page_blocks_review_until_admin_fixes_chunk(self):
        content = (
            "第1章 软件工程学概述\n"
            "1.1 软件危机\n"
            "软件危机是软件开发和维护过程中遇到的一系列严重问题。"
        ).encode("utf-8")
        uploaded = self._upload(content)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        doc_id = uploaded.json()["document"]["id"]
        headers = {"Authorization": f"Bearer {self.admin_token}"}

        processed = self.client.post(f"/api/admin/documents/{doc_id}/process", headers=headers)
        self.assertEqual(processed.status_code, 200, processed.text)
        self.assertEqual(processed.json()["needs_review_count"], 1)

        blocked = self.client.post(
            f"/api/admin/documents/{doc_id}/review",
            headers=headers, json={"decision": "accept"},
        )
        self.assertEqual(blocked.status_code, 409)
        chunk = self.client.get(f"/api/admin/documents/{doc_id}/chunks", headers=headers).json()["items"][0]
        before_hash = chunk["content_hash"]

        edited = self.client.patch(
            f"/api/admin/documents/{doc_id}/chunks/{chunk['id']}",
            headers=headers,
            json={"printed_pages": [7], "content": "软件危机是软件开发和维护过程中遇到的一系列严重问题。"},
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["chunk"]["printed_pages"], [7])
        self.assertNotEqual(edited.json()["chunk"]["content_hash"], before_hash)
        self.assertEqual(edited.json()["chunk"]["rag_ready"], 1)

        accepted = self.client.post(
            f"/api/admin/documents/{doc_id}/review",
            headers=headers, json={"decision": "accept"},
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)

    def test_student_cannot_process_read_or_edit_document_chunks(self):
        content = (
            "[印刷页码：1]\n第1章 软件工程学概述\n1.1 软件危机\n正文内容。"
        ).encode("utf-8")
        uploaded = self._upload(content)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        doc_id = uploaded.json()["document"]["id"]
        admin_headers = {"Authorization": f"Bearer {self.admin_token}"}
        processed = self.client.post(f"/api/admin/documents/{doc_id}/process", headers=admin_headers)
        self.assertEqual(processed.status_code, 200, processed.text)
        chunk = self.client.get(f"/api/admin/documents/{doc_id}/chunks", headers=admin_headers).json()["items"][0]

        student_headers = {"Authorization": f"Bearer {self.student_token}"}
        self.assertEqual(self.client.post(f"/api/admin/documents/{doc_id}/process", headers=student_headers).status_code, 403)
        self.assertEqual(self.client.get(f"/api/admin/documents/{doc_id}/chunks", headers=student_headers).status_code, 403)
        self.assertEqual(self.client.patch(
            f"/api/admin/documents/{doc_id}/chunks/{chunk['id']}",
            headers=student_headers, json={"printed_pages": [1]},
        ).status_code, 403)

    def test_review_reject_marks_document_and_chunks_rejected(self):
        content = (
            "[印刷页码：1]\n第1章 软件工程学概述\n1.1 软件危机\n正文内容。"
        ).encode("utf-8")
        uploaded = self._upload(content)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        doc_id = uploaded.json()["document"]["id"]
        headers = {"Authorization": f"Bearer {self.admin_token}"}
        processed = self.client.post(f"/api/admin/documents/{doc_id}/process", headers=headers)
        self.assertEqual(processed.status_code, 200, processed.text)

        rejected = self.client.post(
            f"/api/admin/documents/{doc_id}/review",
            headers=headers, json={"decision": "reject"},
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["review_status"], "rejected")
        chunk = self.client.get(f"/api/admin/documents/{doc_id}/chunks", headers=headers).json()["items"][0]
        self.assertEqual(chunk["review_status"], "rejected")


    def test_reprocessing_unpublished_pending_document_replaces_chunks_without_duplicates(self):
        content = (
            "[印刷页码：1]\n第1章 软件工程学概述\n1.1 软件危机\n正文内容。"
        ).encode("utf-8")
        uploaded = self._upload(content)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        doc_id = uploaded.json()["document"]["id"]
        headers = {"Authorization": f"Bearer {self.admin_token}"}

        first = self.client.post(f"/api/admin/documents/{doc_id}/process", headers=headers)
        second = self.client.post(f"/api/admin/documents/{doc_id}/process", headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        chunks = self.client.get(f"/api/admin/documents/{doc_id}/chunks", headers=headers).json()
        self.assertEqual(chunks["total"], 1)

        self.client.post(
            f"/api/admin/documents/{doc_id}/review", headers=headers, json={"decision": "accept"},
        )
        blocked = self.client.post(f"/api/admin/documents/{doc_id}/process", headers=headers)
        self.assertEqual(blocked.status_code, 409)


if __name__ == "__main__":
    unittest.main()

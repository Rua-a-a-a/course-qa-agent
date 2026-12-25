from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.database.migrate_documents import migrate


class DatabaseV12MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "AIAgentDB.db"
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
                    FOREIGN KEY(doc_id) REFERENCES documents(id) ON DELETE CASCADE,
                    UNIQUE(doc_id, chunk_idx)
                );
                INSERT INTO users(username,password_hash,role) VALUES('admin01','hash','admin');
                INSERT INTO documents(id,filename,file_type,file_path,uploaded_by,created_at)
                  VALUES('old-doc','old.txt','txt','data/uploads/old.txt',1,'2026-01-01 00:00:00');
                INSERT INTO chunks(id,doc_id,chunk_idx,content,source_file,course,chapter)
                  VALUES('old-chunk','old-doc',0,'old content','old.txt','软件工程','第1章');
                INSERT INTO documents(id,filename,file_type,file_path,uploaded_by,created_at,processing_status)
                  VALUES('old-doc-v2','old.txt','txt','data/uploads/old-v2.txt',1,'2026-01-02 00:00:00','indexed');
                PRAGMA user_version=1;
                """
            )
            conn.commit()
        finally:
            conn.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_migration_adds_columns_and_preserves_rows(self):
        result = migrate(self.db_path)
        self.assertEqual(result["status"], "migrated")
        self.assertEqual(result["user_version"], 2)
        self.assertTrue(Path(result["backup"]).is_file())

        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0], 1)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(documents)")}
            self.assertTrue({"document_key", "version_no", "is_current", "review_status"} <= columns)
            versions = conn.execute(
                "SELECT id, version_no, is_current, review_status FROM documents ORDER BY version_no"
            ).fetchall()
            self.assertEqual([tuple(row) for row in versions], [
                ("old-doc", 1, 0, "pending_review"),
                ("old-doc-v2", 2, 1, "accepted"),
            ])
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            conn.close()

    def test_migration_is_idempotent(self):
        first = migrate(self.db_path)
        second = migrate(self.db_path)
        self.assertEqual(first["status"], "migrated")
        self.assertEqual(second["status"], "already_current")

    def test_wrong_version_is_rejected_without_schema_change(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("PRAGMA user_version=0")
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(RuntimeError):
            migrate(self.db_path)
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 0)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(documents)")}
            self.assertNotIn("document_key", columns)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()

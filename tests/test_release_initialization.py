"""Validate packaged content and fresh initialization without GPU or external services."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app import baseline_registration, managed_index, store
from app.config import DATA
from scripts.deployment import initialize
from scripts.deployment.sync_knowledge_base import synchronize
from test_managed_index import FakeCollection


class ReleaseInitializationTests(unittest.TestCase):
    def test_full_corpus_and_repeat_without_overwrite(self):
        class Collection(FakeCollection):
            add = FakeCollection.upsert

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            db = root / "AIAgentDB.db"
            initialize.copy_seed_data(DATA, root)
            (root / "chroma").mkdir()
            (root / "chroma/chroma.sqlite3").touch()
            hashes = {"student01": "test-only", "admin01": "test-only"}
            with patch.object(baseline_registration, "verify_index_snapshot"):
                initialize.create_seed_database(db, initialize.SCHEMA, hashes,
                    lambda path: baseline_registration.register_baseline(
                        apply=True, db_path=path, corpus=root / "chunks/textbook_ch1_3.jsonl",
                        asset_root=root, db_dir=root / "chroma"))
            collection = Collection()
            with patch.object(store, "open_index"), \
                 patch.object(baseline_registration, "verify_collection"), \
                 patch.object(managed_index, "managed_collection", return_value=collection):
                first, _ = synchronize(DATA, root, db, apply=True, backup_existing=False)
                again, _ = synchronize(DATA, root, db, apply=True, backup_existing=False)
            self.assertEqual((first, again), ("published", "already_published"))
            self.assertEqual(len(collection.rows), 148)
            self.assertEqual(len(list((root / "visual_assets").rglob("*.png"))), 111)
            conn = sqlite3.connect(db)
            try:
                self.assertEqual(conn.execute("SELECT count(*) FROM chunks").fetchone()[0], 356)
                self.assertEqual(conn.execute("SELECT count(*) FROM users").fetchone()[0], 2)
                self.assertTrue({"is_active", "token_version"} <=
                                {r[1] for r in conn.execute("PRAGMA table_info(users)")})
                self.assertIsNone(conn.execute("PRAGMA foreign_key_check").fetchone())
            finally:
                conn.close()

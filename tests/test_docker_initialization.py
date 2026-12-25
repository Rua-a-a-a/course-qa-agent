"""Offline tests of Compose seeding. Never modify the original project data."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import baseline_registration
from app.api.security import hash_password, verify_password
from app.config import CORPUS
from scripts.deployment import initialize as seed


class DockerSeedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source, self.target = self.root / "source", self.root / "target"
        corpus = self.source / "chunks" / CORPUS.name
        corpus.parent.mkdir(parents=True)
        corpus.write_bytes(CORPUS.read_bytes())
        # Synthetic nonempty files only for path/copy tests, never deployment data.
        self.records = [json.loads(line) for line in corpus.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
        for record in self.records:
            if record["chunk_type"] == "visual_asset":
                path = self.source / record["image_path"]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"test image")
        (self.source / "private.db").write_bytes(b"private original database")

    def test_copy_only_seed_material_and_idempotent(self):
        fingerprint = seed.copy_seed_data(self.source, self.target)
        self.assertEqual(fingerprint, hashlib.sha256(CORPUS.read_bytes()).hexdigest())
        self.assertEqual(seed.copy_seed_data(self.source, self.target), fingerprint)
        self.assertFalse((self.target / "private.db").exists())
        self.assertEqual((self.source / "private.db").read_bytes(), b"private original database")
        self.assertEqual(sum(p.is_file() for p in (self.target / "visual_assets").rglob("*")), 45)

    def test_conflicting_destination_is_not_overwritten(self):
        seed.copy_seed_data(self.source, self.target)
        record = next(r for r in self.records if r["chunk_type"] == "visual_asset")
        target = self.target / record["image_path"]
        target.write_bytes(b"do not overwrite")
        with self.assertRaises(seed.SeedError):
            seed.copy_seed_data(self.source, self.target)
        self.assertEqual(target.read_bytes(), b"do not overwrite")

    def test_missing_source_asset_refuses_seed(self):
        record = next(r for r in self.records if r["chunk_type"] == "visual_asset")
        (self.source / record["image_path"]).unlink()
        with self.assertRaises(ValueError):
            seed.copy_seed_data(self.source, self.target)

    def test_full_sqlite_migrations_and_registration_with_mock_index(self):
        seed.copy_seed_data(self.source, self.target)
        db = self.target / "AIAgentDB.db"
        chroma = self.target / "chroma"
        chroma.mkdir()
        (chroma / "chroma.sqlite3").write_bytes(b"mock vector index")
        hashes = {u: hash_password("test-password-" + u) for u in ("student01", "admin01")}
        with patch.object(baseline_registration, "verify_index_snapshot"):
            def register(path):
                return baseline_registration.register_baseline(
                    apply=True, db_path=path, corpus=self.target / "chunks" / CORPUS.name,
                    asset_root=self.target, db_dir=chroma)
            seed.create_seed_database(db, seed.SCHEMA, hashes, register)
        self.assertFalse(seed.check_initialized(self.target, db))
        (self.target / seed.MARKER_NAME).write_text("{}", encoding="utf-8")
        self.assertTrue(seed.check_initialized(self.target, db))
        conn = sqlite3.connect(db)
        try:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0], 208)
            rows = conn.execute("SELECT username, role, password_hash FROM users ORDER BY username").fetchall()
            self.assertEqual([(r[0], r[1]) for r in rows], [("admin01", "admin"), ("student01", "student")])
            for username, _, password_hash in rows:
                self.assertTrue(verify_password("test-password-" + username, password_hash))
        finally:
            conn.close()
        with self.assertRaises(seed.SeedError):
            seed.create_seed_database(db, seed.SCHEMA, hashes, lambda _: None)

    def test_native_host_guard(self):
        with patch.dict("os.environ", {"COURSE_QA_DOCKER_SEED": "1"}):
            with patch.object(seed, "ROOT", self.root):
                with self.assertRaises(seed.SeedError):
                    seed._guard_container()


if __name__ == "__main__":
    unittest.main()

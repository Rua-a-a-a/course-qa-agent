from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import baseline_registration as b
from app.corpus import metadata
from scripts.database.migrate_documents import migrate


class FakeCollection:
    """Chroma get() contract; not a claim about actual local Chroma files."""

    def __init__(self, records, fingerprint):
        self.rows = {r["chunk_id"]: r for r in copy.deepcopy(records)}
        self.metadata = {"ready": True, "model": b.MODEL, "dimension": b.DIMENSION,
                         "max_length": b.MAX_LENGTH, "expected_count": b.EXPECTED_COUNT,
                         "corpus_sha256": fingerprint}
        self.bad_dimension = False
        self.bad_vector = False
        self.bad_meta = False

    def count(self):
        return len(self.rows)

    def get(self, *, ids, include):
        found = [cid for cid in reversed(ids) if cid in self.rows]
        metas = [metadata(self.rows[cid]) for cid in found]
        if self.bad_meta and metas:
            metas[0]["printed_pages"] = "[999]"
        vector = [1.0] + [0.0] * (b.DIMENSION - 1)
        if self.bad_dimension:
            vector.pop()
        if self.bad_vector:
            vector[0] = float("nan")
        return {"ids": found, "documents": [self.rows[cid]["text"] for cid in found],
                "metadatas": metas, "embeddings": [vector[:] for cid in found]}


class BaselineRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "AIAgentDB.db"
        self.corpus = self.root / "chunks" / "textbook_ch1_3.jsonl"
        self.corpus.parent.mkdir()
        self.chroma = self.root / "chroma"
        self.chroma.mkdir()
        (self.chroma / "chroma.sqlite3").write_bytes(b"mock index original bytes")
        records = []
        asset_types = [t for t, n in b.EXPECTED_ASSETS.items() for _ in range(n)]
        for i in range(208):
            page = i % 32 + 1
            text = f"人工校对教材 {i}\n保留空格  "
            visual = i >= 163
            r = {"chunk_id": f"fixture-{i}", "chunk_type": "visual_asset" if visual else "body_text",
                 "chapter_no": i % 3 + 1, "chapter_title": "测试章节", "section_id": "1.1",
                 "section_title": "测试小节", "printed_page_start": page, "printed_page_end": page,
                 "printed_pages": [page], "pdf_file_page_indices": [page + 16],
                 "text": text, "source_title": "测试教材", "source_author": "甲、乙",
                 "source_file": "book.pdf", "source_pdf_sha256": "a" * 64,
                 "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                 "source_page_ids": [f"page-{page}"], "contains_formula": False,
                 "rag_ready": True, "review_status": "accepted"}
            if visual:
                path = self.root / "visual_assets" / f"asset-{i}.png"
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"synthetic placeholder for path validation")
                r.update(asset_id=f"asset-{i}", asset_type=asset_types[i - 163],
                         asset_no=f"图{i}", image_path=path.relative_to(self.root).as_posix())
            else:
                r["cross_page_continuation"] = False
            records.append(r)
        self.records = records
        self.write_records()
        conn = sqlite3.connect(self.db)
        try:
            conn.executescript((Path(__file__).parent / "fixtures" / "baseline_schema_v1_1.sql")
                               .read_text(encoding="utf-8-sig"))
        finally:
            conn.close()
        migrate(self.db)
        self.collection = FakeCollection(self.records, b.sha256_file(self.corpus))
        self.verify = patch.object(b, "verify_index_snapshot", side_effect=self.verify_fake)
        self.verify.start()
        self.addCleanup(self.verify.stop)

    def write_records(self):
        self.corpus.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in self.records),
                               encoding="utf-8")

    def verify_fake(self, path, records, fingerprint):
        self.assertEqual(path, self.chroma)
        b.verify_collection(self.collection, records, fingerprint)

    def register(self, apply=False):
        return b.register_baseline(apply=apply, db_path=self.db, corpus=self.corpus,
                                   asset_root=self.root, db_dir=self.chroma)

    def query(self, sql, args=()):
        conn = sqlite3.connect(self.db)
        try:
            result = conn.execute(sql, args).fetchall()
            conn.commit()
            return result
        finally:
            conn.close()

    def counts(self):
        return (self.query("SELECT COUNT(*) FROM documents")[0][0],
                self.query("SELECT COUNT(*) FROM chunks")[0][0])

    def test_check_is_read_only(self):
        before = b.sha256_file(self.db)
        result = self.register()
        self.assertEqual(result["status"], "ready_to_register")
        self.assertEqual(result["registered_chunks"], 0)
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(b.sha256_file(self.db), before)

    def test_register_preserves_every_record_and_backup(self):
        hashes = [b.sha256_file(self.corpus), b.sha256_file(self.chroma / "chroma.sqlite3")]
        self.query("INSERT INTO users(username,password_hash,role) VALUES('student01','test','student')")
        result = self.register(True)
        self.assertEqual(result["status"], "registered")
        self.assertEqual(self.counts(), (1, 208))
        self.assertEqual(self.query("SELECT COUNT(*) FROM users"), [(1,)])
        self.assertEqual(self.query("SELECT chunk_type, COUNT(*) FROM chunks GROUP BY chunk_type"),
                         [("body_text", 163), ("visual_asset", 45)])
        self.assertEqual(self.query("SELECT id,content,content_hash FROM chunks ORDER BY chunk_idx"),
                         [(r["chunk_id"], r["text"], r["content_hash"]) for r in self.records])
        self.assertEqual(self.query("SELECT status,is_current,review_status,index_collection,index_model FROM documents"),
                         [("active", 1, "accepted", b.COLLECTION, b.MODEL)])
        self.assertEqual(self.query("SELECT DISTINCT vector_status,rag_ready,review_status FROM chunks"),
                         [("indexed", 1, "accepted")])
        for (metadata_json,), r in zip(self.query("SELECT metadata_json FROM chunks ORDER BY chunk_idx"), self.records):
            self.assertEqual(json.loads(metadata_json), {k: v for k, v in r.items() if k != "text"})
        conn = sqlite3.connect(result["backup"])
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)
        finally:
            conn.close()
        self.assertEqual(self.query("PRAGMA foreign_key_check"), [])
        self.assertEqual(hashes, [b.sha256_file(self.corpus), b.sha256_file(self.chroma / "chroma.sqlite3")])

    def test_repeat_does_not_duplicate_or_make_backup(self):
        self.register(True)
        before = b.sha256_file(self.db)
        second = self.register(True)
        self.assertEqual(second["status"], "already_registered")
        self.assertIsNone(second["backup"])
        self.assertEqual(self.counts(), (1, 208))
        self.assertEqual(b.sha256_file(self.db), before)

    def test_hash_mismatch_aborts(self):
        self.records[0]["text"] += "tampered"
        self.write_records()
        with self.assertRaisesRegex(ValueError, "文本哈希"):
            self.register(True)
        self.assertEqual(self.counts(), (0, 0))

    def test_missing_asset_aborts(self):
        (self.root / self.records[-1]["image_path"]).unlink()
        with self.assertRaisesRegex(ValueError, "visual asset"):
            self.register(True)
        self.assertEqual(self.counts(), (0, 0))

    def test_duplicate_id_aborts(self):
        self.records[1]["chunk_id"] = self.records[0]["chunk_id"]
        self.write_records()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.register(True)
        self.assertEqual(self.counts(), (0, 0))

    def test_wrong_count_aborts(self):
        self.records.pop()
        self.write_records()
        with self.assertRaisesRegex(ValueError, "类型/数量"):
            self.register(True)
        self.assertEqual(self.counts(), (0, 0))

    def test_model_metadata_mismatch_aborts(self):
        self.collection.metadata["model"] = "wrong"
        with self.assertRaisesRegex(ValueError, "model"):
            self.register(True)
        self.assertEqual(self.counts(), (0, 0))

    def test_corpus_fingerprint_mismatch_aborts(self):
        self.collection.metadata["corpus_sha256"] = "wrong"
        with self.assertRaisesRegex(ValueError, "corpus_sha256"):
            self.register(True)
        self.assertEqual(self.counts(), (0, 0))

    def test_same_count_wrong_ids_abort(self):
        self.collection.rows["wrong-id"] = self.collection.rows.pop("fixture-0")
        with self.assertRaisesRegex(ValueError, "Chunk ID"):
            self.register(True)
        self.assertEqual(self.counts(), (0, 0))

    def test_index_text_or_metadata_mismatch_aborts(self):
        self.collection.rows["fixture-0"]["text"] = "different"
        with self.assertRaisesRegex(ValueError, "Chroma 文本"):
            self.register(True)
        self.collection.rows["fixture-0"]["text"] = self.records[0]["text"]
        self.collection.bad_meta = True
        with self.assertRaisesRegex(ValueError, "printed_pages"):
            self.register(True)
        self.assertEqual(self.counts(), (0, 0))

    def test_invalid_vectors_abort(self):
        self.collection.bad_dimension = True
        with self.assertRaisesRegex(ValueError, "维数"):
            self.register(True)
        self.collection.bad_dimension = False
        self.collection.bad_vector = True
        with self.assertRaisesRegex(ValueError, "向量无效"):
            self.register(True)
        self.assertEqual(self.counts(), (0, 0))

    def test_id_conflict_keeps_existing_data(self):
        self.query("INSERT INTO documents(id,filename,file_type,file_path) VALUES('other','a.txt','txt','a.txt')")
        self.query("""INSERT INTO chunks(id,doc_id,chunk_idx,content,source_file,course,chapter)
                      VALUES('fixture-0','other',0,'old','a.txt','软件工程','chapter')""")
        with self.assertRaisesRegex(ValueError, "ID 冲突"):
            self.register(True)
        self.assertEqual(self.counts(), (1, 1))
        self.assertEqual(self.query("SELECT content FROM chunks"), [("old",)])

    def test_existing_divergence_not_overwritten(self):
        self.register(True)
        self.query("UPDATE chunks SET content='changed' WHERE id='fixture-0'")
        with self.assertRaisesRegex(ValueError, "不一致"):
            self.register(True)
        self.assertEqual(self.query("SELECT content FROM chunks WHERE id='fixture-0'"), [("changed",)])

    def test_write_failure_rolls_back(self):
        self.query("""CREATE TRIGGER test_failure BEFORE INSERT ON chunks WHEN NEW.chunk_idx=100
                      BEGIN SELECT RAISE(ABORT,'forced failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.register(True)
        self.assertEqual(self.counts(), (0, 0))
        self.assertTrue(list((self.root / "backups").glob("*before_baseline*")))

    def test_unrelated_document_survives(self):
        self.query("INSERT INTO documents(id,filename,file_type,file_path) VALUES('other','a.txt','txt','a.txt')")
        self.register(True)
        self.assertEqual(self.counts(), (2, 208))
        self.assertEqual(self.query("SELECT filename FROM documents WHERE id='other'"), [("a.txt",)])

    def test_snapshot_uses_copy_and_missing_index_does_not_create(self):
        self.verify.stop()
        original = self.chroma / "chroma.sqlite3"

        def fake_subprocess(args, **kwargs):
            copied = Path(args[-2]) / "chroma.sqlite3"
            self.assertNotEqual(copied, original)
            self.assertEqual(copied.read_bytes(), original.read_bytes())
            copied.write_bytes(b"client modifies only its temporary copy")
            self.assertTrue(Path(args[-1]).is_file())
            return type("Completed", (), {"returncode": 0})()

        with patch.object(b.subprocess, "run", side_effect=fake_subprocess):
            b.verify_index_snapshot(self.chroma, self.records, b.sha256_file(self.corpus))
        self.assertEqual(original.read_bytes(), b"mock index original bytes")
        missing = self.root / "missing"
        with self.assertRaisesRegex(ValueError, "不存在"):
            b.verify_index_snapshot(missing, self.records, b.sha256_file(self.corpus))
        self.assertFalse(missing.exists())


if __name__ == "__main__":
    unittest.main()

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import index_rebuild as rebuild_module
from app.config import COLLECTION, DIMENSION
from app.managed_index import MANAGED_COLLECTION


def record(cid,text):
    return {"chunk_id":cid,"text":text,"content_hash":hashlib.sha256(text.encode()).hexdigest()}


def snapshot():
    return {"baseline":[record(f"b{i}",f"baseline {i}") for i in range(208)],
            "managed":[record("m1","managed 1"),record("m2","managed 2")],
            "active_baseline_count":208,"corpus_sha256":"a"*64}


class FakeCollection:
    def __init__(self,name,metadata):
        self.name=name
        self.metadata=metadata
        self.rows={}
    def add(self,ids,documents,metadatas,embeddings):
        for i,d,m,e in zip(ids,documents,metadatas,embeddings):
            if i in self.rows: raise ValueError("duplicate")
            self.rows[i]=(d,m,e)
    def count(self):
        return len(self.rows)
    def modify(self,metadata):
        self.metadata=metadata
    def get(self,ids,include):
        return {"ids":ids,"documents":[self.rows[i][0] for i in ids],
                "metadatas":[self.rows[i][1] for i in ids],"embeddings":[self.rows[i][2] for i in ids]}


class FakeDB:
    def __init__(self):
        self.collections={}
    def list_collections(self):
        return list(self.collections)
    def create_collection(self,name,embedding_function,configuration,metadata):
        if name in self.collections: raise ValueError("duplicate")
        result=FakeCollection(name,metadata)
        self.collections[name]=result
        return result


class RebuildTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.live=self.root/"chroma"
        self.live.mkdir()
        (self.live/"chroma.sqlite3").write_bytes(b"original")
        (self.live/"other").write_bytes(b"keep")
        self.snap=snapshot()

    def worker(self,stage,payload):
        self.assertEqual(json.loads(payload.read_text(encoding="utf-8")),self.snap)
        self.assertEqual((self.live/"chroma.sqlite3").read_bytes(),b"original")
        (stage/"chroma.sqlite3").write_bytes(b"rebuilt")

    def test_build_collections_and_validation(self):
        db=FakeDB()
        def embed(texts):
            return [[1.0]+[0.0]*(DIMENSION-1) for _ in texts]
        rebuild_module.build_collections(db,self.snap,embed)
        self.assertEqual(db.collections[COLLECTION].count(),208)
        self.assertEqual(db.collections[MANAGED_COLLECTION].count(),2)
        self.assertTrue(db.collections[COLLECTION].metadata["ready"])
        self.assertEqual(set(db.collections[MANAGED_COLLECTION].rows),{"m1","m2"})
        with self.assertRaises(RuntimeError):
            rebuild_module.build_collections(FakeDB(),self.snap,lambda texts:[[0.0]*DIMENSION for _ in texts])

    def test_success_and_restore(self):
        result=rebuild_module.rebuild(live=self.live,snapshot_fn=lambda:self.snap,worker=self.worker)
        backup=Path(result["backup"])
        self.assertEqual(result["status"],"completed")
        self.assertEqual((self.live/"chroma.sqlite3").read_bytes(),b"rebuilt")
        self.assertEqual((backup/"chroma.sqlite3").read_bytes(),b"original")
        self.assertEqual((backup/"other").read_bytes(),b"keep")
        restored=rebuild_module.restore(backup.name,live=self.live,snapshot_fn=lambda:self.snap)
        self.assertEqual((self.live/"chroma.sqlite3").read_bytes(),b"original")
        self.assertEqual((Path(restored["retained"])/"chroma.sqlite3").read_bytes(),b"rebuilt")

    def test_failed_worker_does_not_touch_original(self):
        def fail(stage,payload):
            (stage/"chroma.sqlite3").write_bytes(b"corrupt")
            raise RuntimeError("embedding failed")
        with self.assertRaises(RuntimeError):
            rebuild_module.rebuild(live=self.live,snapshot_fn=lambda:self.snap,worker=fail)
        self.assertEqual((self.live/"chroma.sqlite3").read_bytes(),b"original")
        self.assertFalse(list(self.root.glob("chroma_backup_*")))
        self.assertFalse(list(self.root.glob("chroma_staging_*")))
        self.assertFalse((self.root/".chroma_rebuild.lock").exists())

    def test_source_or_old_store_changes_abort(self):
        def changed(stage,payload):
            self.worker(stage,payload)
            self.snap["active_baseline_count"]=207
        with self.assertRaisesRegex(RuntimeError,"发生变化"):
            rebuild_module.rebuild(live=self.live,snapshot_fn=lambda:self.snap,worker=changed)
        self.assertEqual((self.live/"chroma.sqlite3").read_bytes(),b"original")
        def altered(stage,payload):
            self.worker(stage,payload)
            (self.live/"other").write_bytes(b"external modification")
        with self.assertRaisesRegex(RuntimeError,"发生变化"):
            rebuild_module.rebuild(live=self.live,snapshot_fn=lambda:self.snap,worker=altered)
        self.assertEqual((self.live/"other").read_bytes(),b"external modification")

    def test_switch_failure_rolls_back(self):
        stage=self.root/"stage"
        stage.mkdir()
        (stage/"chroma.sqlite3").write_bytes(b"new")
        backup=self.root/"backup"
        original=Path.rename
        def rename(path,target):
            if path==stage: raise PermissionError("simulated Windows rename failure")
            return original(path,target)
        with patch.object(Path,"rename",rename),self.assertRaises(PermissionError):
            rebuild_module._switch(self.live,stage,backup)
        self.assertEqual((self.live/"chroma.sqlite3").read_bytes(),b"original")
        self.assertFalse(backup.exists())

    def test_restore_rejects_changed_source_or_backup(self):
        result=rebuild_module.rebuild(live=self.live,snapshot_fn=lambda:self.snap,worker=self.worker)
        backup=Path(result["backup"])
        changed={**self.snap,"active_baseline_count":0}
        with self.assertRaises(ValueError):
            rebuild_module.restore(backup.name,live=self.live,snapshot_fn=lambda:changed)
        (backup/"other").write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            rebuild_module.restore(backup.name,live=self.live,snapshot_fn=lambda:self.snap)
        self.assertEqual((self.live/"chroma.sqlite3").read_bytes(),b"rebuilt")

    def test_source_snapshot_registered_content_and_active_only(self):
        db=self.root/"qa.db"
        conn=sqlite3.connect(db)
        conn.executescript("""PRAGMA user_version=2;
            CREATE TABLE documents(id TEXT,status TEXT,is_current INTEGER,review_status TEXT,processing_status TEXT,published_at TEXT);
            CREATE TABLE chunks(id TEXT,doc_id TEXT,content TEXT,content_hash TEXT,status TEXT,review_status TEXT,rag_ready INTEGER,vector_status TEXT);
            INSERT INTO documents VALUES('textbook_ch1_3_baseline_v1','active',1,'accepted','indexed','2026');
        """)
        row=self.snap["baseline"][0]
        conn.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?)",(row["chunk_id"],"textbook_ch1_3_baseline_v1",row["text"],row["content_hash"],"active","accepted",1,"indexed"))
        conn.commit();conn.close()
        managed=self.snap["managed"][0]
        active=[{**row,"index_collection":COLLECTION},{**managed,"index_collection":MANAGED_COLLECTION}]
        def connect():
            c=sqlite3.connect(db);c.row_factory=sqlite3.Row;return c
        with patch.object(rebuild_module,"read_baseline",return_value=([row],"abc")),patch.object(rebuild_module,"connect_db",connect),patch.object(rebuild_module,"active_records",return_value=active):
            actual=rebuild_module.source_snapshot()
            self.assertEqual(actual["managed"],[managed])
            c=connect()
            c.execute("UPDATE chunks SET content='changed'");c.commit();c.close()
            with self.assertRaisesRegex(ValueError,"不一致"):
                rebuild_module.source_snapshot()

if __name__=="__main__":
    unittest.main()

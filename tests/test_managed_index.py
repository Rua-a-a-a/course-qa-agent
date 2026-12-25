import json
import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import database, managed_index as m, store
from app.api import document_repository as repo
from scripts.database.migrate_documents import migrate


def make_db(path):
    conn=sqlite3.connect(path)
    try:
        conn.executescript((Path(__file__).parent/"fixtures/baseline_schema_v1_1.sql").read_text(encoding="utf-8-sig"))
    finally:
        conn.close()
    migrate(path)


def add_doc(doc_id, version=1, key="book", text="LangGraph 测试内容", chapter=4, accepted=True,
            curated=False, asset=False):
    conn=database.connect_db()
    try:
        rv="accepted" if accepted else "pending_review"
        conn.execute("""INSERT INTO documents(id,filename,file_type,file_path,document_title,document_key,
            version_no,is_current,review_status,source_kind) VALUES(?,?,?,?,?,?,?,0,?,?)""",
            (doc_id,doc_id+".txt","txt","data/uploads/"+doc_id,"教材",key,version,rv,
             "curated_jsonl" if curated else "upload"))
        conn.execute("""INSERT INTO chunks(id,doc_id,chunk_idx,content,source_file,course,chapter,
            chunk_type,chapter_no,chapter_title,section_id,section_title,printed_page_start,printed_page_end,
            printed_pages_json,pdf_file_page_indices_json,source_page_ids_json,source_title,
            content_hash,rag_ready,review_status,asset_no,asset_type)
            VALUES(?,?,0,?,?,?,?,?,?,?,?,?,?,?,?,'[]','[]','教材',?,1,?,?,?)""",
            (doc_id+"_c0",doc_id,text,doc_id+".txt","软件工程",f"第{chapter}章","visual_asset" if asset else "body_text",
             chapter,"设计",f"{chapter}.1","小节",80,80,"[80]",hashlib.sha256(text.encode()).hexdigest(),
             rv,"图4.1" if asset else None,"figure" if asset else None))
        conn.commit()
    finally:
        conn.close()


class FakeCollection:
    def __init__(self):
        self.rows={}
        self.metadata=m.MANAGED_METADATA
        self.fail_upsert=False
        self.fail_delete=False

    def upsert(self,ids,documents,metadatas,embeddings):
        for cid,t,meta,v in zip(ids,documents,metadatas,embeddings):
            self.rows[cid]=(t,meta,v)
        if self.fail_upsert:
            raise RuntimeError("forced failure")

    def get(self,ids,include):
        ids=[i for i in ids if i in self.rows]
        return {"ids":ids,"documents":[self.rows[i][0] for i in ids],
                "metadatas":[self.rows[i][1] for i in ids],"embeddings":[self.rows[i][2] for i in ids]}

    def delete(self,ids):
        if self.fail_delete:
            raise RuntimeError("forced delete failure")
        for i in ids:
            self.rows.pop(i,None)

    def query(self,query_embeddings,n_results,include,where):
        ids=[i for i in where["chunk_id"]["$in"] if i in self.rows][:n_results]
        r=self.get(ids,include)
        return {"ids":[ids],"documents":[r["documents"]],"metadatas":[r["metadatas"]],
                "distances":[[.1]*len(ids)]}


def fake_embed(texts):
    return [[1.0]+[0.0]*(m.DIMENSION-1) for _ in texts]


class ManagedTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db=Path(self.temp.name)/"test.db"
        make_db(self.db)
        self.col=FakeCollection()
        for p in (patch.object(database,"get_db_path",return_value=self.db),
                  patch.object(m,"managed_collection",return_value=self.col),
                  patch("app.embedding.embed",side_effect=fake_embed)):
            p.start(); self.addCleanup(p.stop)

    def test_review_required(self):
        add_doc("v1",accepted=False)
        with self.assertRaises(ValueError): m.publish_document("v1")
        self.assertEqual(m.active_records(),[])

    def test_publish_idempotent_and_search_new_chapter(self):
        add_doc("v1")
        self.assertEqual(m.publish_document("v1")["status"],"published")
        self.assertEqual(m.publish_document("v1")["status"],"already_published")
        self.assertEqual([r["chunk_id"] for r in store.knowledge_base_search("测试",chapter=4)],["v1_c0"])
        self.assertEqual(store.knowledge_base_search("测试",chapter=1),[])

    def test_failed_new_version_never_displaces_old(self):
        add_doc("v1"); m.publish_document("v1")
        add_doc("v2",2)
        self.col.fail_upsert=True
        with self.assertRaises(RuntimeError): m.publish_document("v2")
        self.assertEqual([r["chunk_id"] for r in m.active_records()],["v1_c0"])
        self.assertEqual([r["chunk_id"] for r in store.knowledge_base_search("测试")],["v1_c0"])
        self.assertEqual(repo.get_document("v2")["processing_status"],"failed")
        self.col.fail_upsert=False
        m.publish_document("v2")
        self.assertEqual([r["chunk_id"] for r in m.active_records()],["v2_c0"])
        self.assertNotIn("v1_c0",self.col.rows)

    def test_delete_cleanup_retry_and_no_fallback(self):
        add_doc("v1"); m.publish_document("v1")
        add_doc("v2",2); m.publish_document("v2")
        self.col.fail_delete=True
        repo.soft_delete_document("v2")
        self.assertEqual(m.retry_cleanup("v2")["status"],"delete_pending")
        self.assertEqual(store.knowledge_base_search("测试"),[])
        self.col.fail_delete=False
        self.assertEqual(m.retry_cleanup("v2")["status"],"synced")
        repo.restore_document("v2")
        self.assertEqual(m.active_records(),[])
        m.publish_document("v2")
        self.assertEqual([r["chunk_id"] for r in m.active_records()],["v2_c0"])

    def test_restore_historical_explicit_publish(self):
        add_doc("v1"); m.publish_document("v1")
        add_doc("v2",2); m.publish_document("v2")
        m.publish_document("v1")
        self.assertEqual([r["chunk_id"] for r in m.active_records()],["v1_c0"])

    def test_invalid_dimension_never_publishes(self):
        add_doc("v1")
        with patch("app.embedding.embed",return_value=[[1.0]]):
            with self.assertRaises(RuntimeError): m.publish_document("v1")
        self.assertEqual(m.active_records(),[])

    def test_exact_visual_and_deleted_exclusion(self):
        add_doc("fig",asset=True); m.publish_document("fig")
        self.assertEqual(store.knowledge_base_search("图4.1")[0]["asset_no"],"图4.1")
        repo.soft_delete_document("fig")
        self.assertEqual(store.knowledge_base_search("图4.1"),[])

    def test_distinct_document_context_does_not_mix(self):
        add_doc("a",key="a"); add_doc("b",key="b")
        m.publish_document("a"); m.publish_document("b")
        hits=store.knowledge_base_search("测试",top_k=1,comparison_expansion=False)
        self.assertEqual(len(hits),1)

    def test_curated_delete_preserves_original_vectors(self):
        add_doc("base",curated=True,chapter=1)
        base=FakeCollection()
        conn=database.connect_db()
        try:
            r=m.record_from_row(conn.execute("SELECT * FROM chunks WHERE doc_id='base'").fetchone())
        finally: conn.close()
        from app.corpus import metadata
        base.upsert([r["chunk_id"]],[r["text"]],[metadata(r)],fake_embed([r["text"]]))
        with patch.object(store,"open_index",return_value=base):
            m.publish_document("base")
            self.assertEqual(store.knowledge_base_search("测试")[0]["chunk_id"],"base_c0")
            repo.soft_delete_document("base"); m.retry_cleanup("base")
            self.assertIn("base_c0",base.rows)
            self.assertEqual(store.knowledge_base_search("测试"),[])
            repo.restore_document("base"); m.publish_document("base")
            self.assertEqual(store.knowledge_base_search("测试")[0]["chunk_id"],"base_c0")

    def test_merge_collections(self):
        add_doc("base",key="base",curated=True,chapter=1); add_doc("new",key="new")
        base=FakeCollection()
        conn=database.connect_db()
        try: r=m.record_from_row(conn.execute("SELECT * FROM chunks WHERE doc_id='base'").fetchone())
        finally: conn.close()
        from app.corpus import metadata
        base.upsert([r["chunk_id"]],[r["text"]],[metadata(r)],fake_embed([r["text"]]))
        with patch.object(store,"open_index",return_value=base):
            m.publish_document("base"); m.publish_document("new")
            self.assertEqual({h["chunk_id"] for h in store.knowledge_base_search("测试")},{"base_c0","new_c0"})

    def test_anchor_and_course_dynamic(self):
        from app.tools.knowledge import check_named_technical_anchors
        from app.tools.course import course_info
        from app.tools.models import CourseInfoArgs
        add_doc("new"); m.publish_document("new")
        self.assertFalse(check_named_technical_anchors("LangGraph")["blocked"])
        self.assertEqual(course_info(CourseInfoArgs())["coverage"]["accepted_corpus_chapters"],[4])
        repo.soft_delete_document("new")
        self.assertTrue(check_named_technical_anchors("LangGraph")["blocked"])
        self.assertEqual(course_info(CourseInfoArgs())["coverage"]["accepted_corpus_chapters"],[])

    def test_dynamic_comparison_side_expansion(self):
        add_doc("waterfall",key="a",text="瀑布模型")
        add_doc("prototype",key="b",text="快速原型模型")
        m.publish_document("waterfall"); m.publish_document("prototype")
        def queries(texts):
            return [[float(i+1)]+[0.0]*1023 for i in range(len(texts))]
        def routed(query_embeddings,n_results,include,where):
            cid="prototype_c0" if query_embeddings[0][0] == 3 else "waterfall_c0"
            ids=[cid] if cid in where["chunk_id"]["$in"] else []
            r=self.col.get(ids,include)
            return {"ids":[ids],"documents":[r["documents"]],"metadatas":[r["metadatas"]],
                    "distances":[[.1]*len(ids)]}
        with patch("app.embedding.embed",side_effect=queries), patch.object(self.col,"query",side_effect=routed):
            hits=store.knowledge_base_search("瀑布模型与快速原型模型的区别是什么？",top_k=1)
        by_id={r["chunk_id"]:r for r in hits}
        self.assertEqual(by_id["waterfall_c0"]["retrieval_method"],"dense")
        self.assertEqual(by_id["prototype_c0"]["retrieval_method"],"comparison_side")

    def test_concurrent_delete_cannot_return_stale_hits(self):
        add_doc("v1"); m.publish_document("v1")
        snapshot=m.active_records()
        with patch.object(m,"active_records",side_effect=[snapshot,[]]):
            self.assertEqual(store.knowledge_base_search("测试"),[])

    def test_missing_db_fails_closed(self):
        with patch.object(database,"get_db_path",return_value=self.db.parent/"does-not-exist.db"):
            with self.assertRaises(FileNotFoundError): store.knowledge_base_search("测试")


if __name__=="__main__":
    unittest.main()

"""SQLite is the publication authority; Chroma stores vectors only."""
from __future__ import annotations

import hashlib
import json
import math

from app.config import COLLECTION, MODEL, DIMENSION, MAX_LENGTH
from app.corpus import metadata
from app.database import connect_db

MANAGED_COLLECTION = "software_engineering_managed_bge_m3_v1"
MANAGED_METADATA = {"model": MODEL, "dimension": DIMENSION, "max_length": MAX_LENGTH,
                    "kind": "managed", "distance": "cosine"}


def managed_collection(create=False, missing_ok=False):
    from app.store import client
    db = client()
    exists = MANAGED_COLLECTION in {c if isinstance(c,str) else c.name for c in db.list_collections()}
    if not exists and missing_ok:
        return None
    if create and not exists:
        col = db.create_collection(MANAGED_COLLECTION, embedding_function=None,
            configuration={"hnsw": {"space": "cosine"}}, metadata=MANAGED_METADATA)
    else:
        col = db.get_collection(MANAGED_COLLECTION, embedding_function=None)
    if any((col.metadata or {}).get(k) != v for k, v in MANAGED_METADATA.items()):
        raise RuntimeError("管理型向量库元数据不匹配，禁止使用或覆盖。")
    return col


def record_from_row(row):
    r = dict(row)
    # Read authoritative columns, never trust a stale metadata_json after an edit.
    result = {k: r[k] for k in (
        "chunk_type", "chapter_no", "chapter_title", "section_id", "section_title",
        "printed_page_start", "printed_page_end", "source_title", "source_author",
        "source_file", "source_pdf_sha256", "content_hash", "asset_id", "asset_type",
        "asset_no", "image_path", "label") if r.get(k) is not None}
    result.update(chunk_id=r["id"], doc_id=r["doc_id"], text=r["content"],
                  contains_formula=bool(r["contains_formula"]), rag_ready=bool(r["rag_ready"]),
                  review_status=r["review_status"], chunk_idx=r["chunk_idx"])
    for key in ("printed_pages", "pdf_file_page_indices", "source_page_ids"):
        result[key] = json.loads(r.get(key + "_json") or "[]")
    original = json.loads(r.get("metadata_json") or "{}")
    if isinstance(original, dict) and type(original.get("cross_page_continuation")) is bool:
        result["cross_page_continuation"] = original["cross_page_continuation"]
    return result


def active_records():
    """Fail closed if SQLite cannot be read; never fall back to static JSONL."""
    conn = connect_db()
    try:
        if conn.execute("PRAGMA user_version").fetchone()[0] != 2:
            raise RuntimeError("知识库数据库版本错误。")
        rows = conn.execute("""SELECT c.*, d.index_collection, d.index_model FROM chunks c
            JOIN documents d ON d.id=c.doc_id
            WHERE d.status='active' AND d.is_current=1 AND d.review_status='accepted'
              AND d.processing_status='indexed' AND d.published_at IS NOT NULL
              AND c.status='active' AND c.review_status='accepted' AND c.rag_ready=1
              AND c.vector_status='indexed'
            ORDER BY c.doc_id,c.chunk_idx""").fetchall()
        records = []
        for row in rows:
            if row["index_model"] != MODEL or row["index_collection"] not in (COLLECTION, MANAGED_COLLECTION):
                raise RuntimeError("有效资料的索引配置不匹配。")
            r = record_from_row(row)
            r["index_collection"] = row["index_collection"]
            records.append(r)
        return records
    finally:
        conn.close()


def _snapshot(conn, document_id):
    doc = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
    if doc is None:
        raise KeyError("资料不存在。")
    doc = dict(doc)
    if doc["status"] != "active" or doc["review_status"] != "accepted" or doc["processing_status"] == "processing":
        raise ValueError("只有已审核且未删除的资料可以发布。")
    rows = [dict(r) for r in conn.execute("SELECT * FROM chunks WHERE doc_id=? ORDER BY chunk_idx", (document_id,))]
    if not rows:
        raise ValueError("资料没有 Chunk。")
    for r in rows:
        pages = json.loads(r["printed_pages_json"] or "[]")
        if not (r["status"] == "active" and r["review_status"] == "accepted" and r["rag_ready"] == 1
                and r["chunk_type"] in ("body_text", "visual_asset")
                and type(r["chapter_no"]) is int and r["chapter_no"] > 0
                and r["chapter_title"] and r["section_id"] and r["section_title"]
                and r["source_title"] and r["content"].strip()
                and isinstance(pages,list) and pages and all(type(p) is int and p>0 for p in pages)
                and pages == sorted(set(pages)) and pages[0] == r["printed_page_start"]
                and pages[-1] == r["printed_page_end"]
                and hashlib.sha256(r["content"].encode("utf-8")).hexdigest() == r["content_hash"]):
            raise ValueError(f"Chunk 未通过发布校验：{r['id']}")
    return doc, rows


def _validate_vectors(vectors, count):
    if len(vectors) != count or any(len(v) != DIMENSION or
            not all(math.isfinite(x) for x in v) or not any(x != 0 for x in v) for v in vectors):
        raise RuntimeError("向量数量、维度或数值不正确。")


def _check_stored(col, records, *, managed):
    for start in range(0, len(records), 64):
        part = records[start:start+64]
        expected = {r["chunk_id"]: r for r in part}
        raw = col.get(ids=list(expected), include=["documents","metadatas","embeddings"])
        if len(raw["ids"]) != len(part) or set(raw["ids"]) != set(expected):
            raise RuntimeError("向量索引 ID 校验失败。")
        if any(raw.get(k) is None or len(raw[k]) != len(part) for k in ("documents","metadatas","embeddings")):
            raise RuntimeError("向量索引记录不完整。")
        _validate_vectors(raw["embeddings"], len(part))
        for cid, text, meta in zip(raw["ids"], raw["documents"], raw["metadatas"]):
            r = expected[cid]
            if text != r["text"] or meta.get("content_hash") != r["content_hash"]:
                raise RuntimeError("向量索引原文/哈希校验失败。")
            if managed and meta != metadata(r):
                raise RuntimeError("管理型向量索引元数据校验失败。")


def publish_document(document_id):
    """Embeddings staged before transaction; old version switches only after verified upsert."""
    conn = connect_db()
    try:
        conn.execute("BEGIN")
        before_doc, before_rows = _snapshot(conn, document_id)
    finally:
        conn.close()
    if before_doc["is_current"]:
        return {"status": "already_published", "document_id": document_id,
                "chunk_count": len(before_rows), "is_current": 1}
    curated = before_doc["source_kind"] == "curated_jsonl"
    collection_name = COLLECTION if curated else MANAGED_COLLECTION
    records = [record_from_row(r) for r in before_rows]
    try:
        # Batch inference avoids holding SQLite's write lock during GPU computation.
        vectors = []
        if not curated:
            from app.embedding import embed
            for start in range(0,len(records),32):
                batch = records[start:start+32]
                result = embed([r["text"] for r in batch])
                _validate_vectors(result, len(batch))
                vectors.extend(result)
        conn = connect_db()
        old_ids = []
        try:
            conn.execute("BEGIN IMMEDIATE")
            doc, rows = _snapshot(conn, document_id)
            if (doc, rows) != (before_doc, before_rows):
                raise ValueError("资料状态已改变，请重新发布。")
            if curated:
                from app.store import open_index
                col = open_index()
            else:
                col = managed_collection(create=True)
                for i in range(0,len(records),64):
                    part = records[i:i+64]
                    col.upsert(ids=[r["chunk_id"] for r in part],
                               documents=[r["text"] for r in part],
                               metadatas=[metadata(r) for r in part], embeddings=vectors[i:i+64])
            _check_stored(col, records, managed=not curated)
            old_ids = [r[0] for r in conn.execute(
                "SELECT id FROM documents WHERE document_key=? AND is_current=1 AND id<>?",
                (doc["document_key"],document_id))]
            for old_id in old_ids:
                conn.execute("UPDATE documents SET is_current=0,updated_at=datetime('now') WHERE id=?", (old_id,))
                # Keep the original baseline index forever. Historical managed vectors may be reclaimed.
                conn.execute("""UPDATE chunks SET vector_status='delete_pending'
                   WHERE doc_id=? AND vector_status='indexed' AND
                   (SELECT index_collection FROM documents WHERE id=?)=?""",
                   (old_id,old_id,MANAGED_COLLECTION))
            conn.execute("""UPDATE documents SET is_current=1,processing_status='indexed',processing_error=NULL,
                index_collection=?,index_model=?,published_at=datetime('now'),processed_at=datetime('now'),
                deleted_at=NULL,updated_at=datetime('now') WHERE id=?""", (collection_name,MODEL,document_id))
            conn.execute("""UPDATE chunks SET vector_status='indexed',vector_error=NULL,indexed_at=datetime('now')
                WHERE doc_id=?""", (document_id,))
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:
        # Do not overwrite a concurrent successful publish or review/edit.
        conn = connect_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                now = _snapshot(conn, document_id)
            except (KeyError, ValueError):
                now = None
            if now == (before_doc,before_rows):
                conn.execute("UPDATE documents SET processing_status='failed',processing_error=? WHERE id=?",
                             (f"索引发布失败：{type(exc).__name__}",document_id))
                conn.execute("UPDATE chunks SET vector_status='failed',vector_error=? WHERE doc_id=?",
                             (f"索引发布失败：{type(exc).__name__}",document_id))
                conn.commit()
        finally:
            conn.close()
        raise
    cleanup = []
    for old_id in old_ids:
        try:
            cleanup.append(retry_cleanup(old_id))
        except Exception:
            cleanup.append({"status":"delete_pending","document_id":old_id})
    return {"status": "published", "document_id": document_id, "is_current": 1,
            "chunk_count": len(records),"collection": collection_name,"dimension": DIMENSION,
            "superseded":old_ids,"cleanup":cleanup}


def retry_cleanup(document_id):
    """Only remove managed vectors for an inactive version; SQLite already excludes it."""
    conn = connect_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        d = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if d is None:
            raise KeyError("资料不存在。")
        if d["is_current"]:
            return {"status":"not_needed","document_id":document_id}
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM chunks WHERE doc_id=? AND vector_status='delete_pending'", (document_id,))]
        if not ids:
            return {"status":"not_needed","document_id":document_id}
        try:
            if d["source_kind"] != "curated_jsonl":
                # Failed unpublished upserts can also leave vectors in the managed collection.
                col = managed_collection(missing_ok=True)
                for i in range(0,len(ids),64) if col is not None else ():
                    batch = ids[i:i+64]
                    existing = col.get(ids=batch,include=[])["ids"]
                    if existing:
                        col.delete(ids=existing)
                    if col.get(ids=batch,include=[])["ids"]:
                        raise RuntimeError("删除后仍有向量。")
            conn.execute("UPDATE chunks SET vector_status='deleted',vector_error=NULL WHERE doc_id=? AND vector_status='delete_pending'",
                         (document_id,))
            conn.execute("UPDATE documents SET processing_status='deleted',processing_error=NULL WHERE id=? AND status='deleted'",
                         (document_id,))
            conn.commit()
            return {"status":"synced","document_id":document_id}
        except Exception as exc:
            conn.execute("UPDATE chunks SET vector_error=? WHERE doc_id=? AND vector_status='delete_pending'",
                         (f"删除同步失败：{type(exc).__name__}",document_id))
            conn.execute("UPDATE documents SET processing_error=? WHERE id=? AND status='deleted'",
                         (f"删除同步失败：{type(exc).__name__}",document_id))
            conn.commit()
            return {"status":"delete_pending","document_id":document_id}
    finally:
        conn.close()

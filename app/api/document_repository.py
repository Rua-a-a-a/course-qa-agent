from __future__ import annotations

import unicodedata
from uuid import uuid4

from app.database import connect_db
from app.metadata_errata import apply_metadata_errata


def normalize_document_key(title: str) -> str:
    normalized = unicodedata.normalize("NFKC", title).casefold()
    key = "".join(ch for ch in normalized if unicodedata.category(ch)[0] in {"L", "N"})
    return key[:180] or f"document-{uuid4().hex}"


def find_duplicate(file_sha256: str) -> dict | None:
    conn = connect_db()
    try:
        row = conn.execute(
            """
            SELECT id, filename, document_title, status, processing_status,
                   review_status, version_no, is_current
            FROM documents
            WHERE file_sha256 = ? OR source_pdf_sha256 = ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (file_sha256, file_sha256),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def create_uploaded_document(
    *,
    document_id: str,
    filename: str,
    file_type: str,
    file_path: str,
    file_size_bytes: int,
    file_sha256: str,
    document_title: str,
    uploaded_by: int,
) -> dict:
    document_key = normalize_document_key(document_title)
    conn = connect_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        duplicate = conn.execute(
            "SELECT id, status FROM documents WHERE file_sha256 = ? OR source_pdf_sha256 = ? LIMIT 1",
            (file_sha256, file_sha256),
        ).fetchone()
        if duplicate:
            conn.rollback()
            raise FileExistsError(dict(duplicate))
        version_no = int(conn.execute(
            "SELECT COALESCE(MAX(version_no), 0) + 1 FROM documents WHERE document_key = ?",
            (document_key,),
        ).fetchone()[0])
        conn.execute(
            """
            INSERT INTO documents(
                id, filename, file_type, file_path, course, chapter, status,
                uploaded_by, processing_status, file_size_bytes, file_sha256,
                document_title, document_key, version_no, is_current,
                review_status, source_kind, source_pdf_sha256
            ) VALUES (?, ?, ?, ?, '软件工程', '待解析', 'active', ?, 'pending', ?, ?, ?, ?, ?, 0,
                      'pending_review', 'upload', ?)
            """,
            (
                document_id, filename, file_type, file_path, uploaded_by,
                file_size_bytes, file_sha256, document_title, document_key,
                version_no, file_sha256 if file_type == "pdf" else None,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        return dict(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _document_query() -> str:
    return """
        SELECT d.id, d.filename, d.file_type, d.course, d.chapter,
               d.status, d.processing_status, d.processing_error, d.file_size_bytes,
               d.file_sha256, d.created_at, d.updated_at, d.processed_at, d.index_collection, d.index_model,
               d.document_title, d.document_key, d.version_no, d.is_current,
               d.review_status, d.source_kind, d.source_pdf_sha256,
               d.published_at, d.deleted_at,
               (SELECT COUNT(*) FROM chunks c WHERE c.doc_id=d.id) AS chunk_count,
               (SELECT COUNT(*) FROM chunks c WHERE c.doc_id=d.id AND c.vector_status='indexed') AS indexed_chunk_count,
               (SELECT COUNT(*) FROM chunks c WHERE c.doc_id=d.id AND c.vector_status='delete_pending') AS cleanup_pending_count
        FROM documents d
    """


def list_documents(*, limit: int = 20, offset: int = 0, include_deleted: bool = True) -> dict:
    conn = connect_db()
    try:
        conn.execute("BEGIN")
        where = "" if include_deleted else "WHERE d.status='active'"
        total = int(conn.execute(f"SELECT COUNT(*) FROM documents d {where}").fetchone()[0])
        rows = conn.execute(
            _document_query() + f" {where} ORDER BY d.created_at DESC, d.rowid DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        # Summary is global (independent of pagination and deleted-row toggle).
        summary = dict(conn.execute("""SELECT
          COUNT(CASE WHEN status='active' AND is_current=1 AND review_status='accepted'
                        AND processing_status='indexed' AND published_at IS NOT NULL THEN 1 END) AS current_documents,
          COUNT(CASE WHEN status='active' AND review_status='pending_review' THEN 1 END) AS pending_review_documents
          FROM documents""").fetchone())
        summary.update(dict(conn.execute("""SELECT
          COUNT(CASE WHEN d.status='active' AND d.is_current=1 AND d.review_status='accepted'
                        AND d.processing_status='indexed' AND d.published_at IS NOT NULL
                        AND c.status='active' AND c.review_status='accepted' AND c.rag_ready=1
                        AND c.vector_status='indexed' THEN 1 END) AS searchable_chunks,
          COUNT(CASE WHEN c.vector_status='delete_pending' THEN 1 END) AS cleanup_pending_chunks
          FROM chunks c JOIN documents d ON c.doc_id=d.id""").fetchone()))
        return {"items": [dict(row) for row in rows], "total": total, "limit": limit, "offset": offset,
                "summary": summary}
    finally:
        conn.close()


def get_document(document_id: str) -> dict | None:
    conn = connect_db()
    try:
        row = conn.execute(_document_query() + " WHERE d.id = ?", (document_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def soft_delete_document(document_id: str) -> dict | None:
    conn = connect_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT id, status, source_kind FROM documents WHERE id=?", (document_id,)).fetchone()
        if row is None:
            conn.rollback()
            return None
        if row["status"] == "deleted":
            conn.commit()
            return get_document(document_id)
        indexed_count = int(conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE doc_id=? AND vector_status IN ('indexed','failed','delete_pending')",
            (document_id,),
        ).fetchone()[0])
        conn.execute(
            """
            UPDATE documents
            SET status='deleted', is_current=0, deleted_at=datetime('now'),
                processing_status=? , updated_at=datetime('now')
            WHERE id=?
            """,
            ("deleting" if indexed_count else "deleted", document_id),
        )
        conn.execute(
            """
            UPDATE chunks
            SET status='deleted',
                vector_status=CASE WHEN vector_status IN ('indexed','failed','delete_pending') THEN 'delete_pending' ELSE 'deleted' END
            WHERE doc_id=?
            """,
            (document_id,),
        )
        conn.commit()
        return get_document(document_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def restore_document(document_id: str) -> dict | None:
    conn = connect_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT id, status, source_kind FROM documents WHERE id=?", (document_id,)).fetchone()
        if row is None:
            conn.rollback()
            return None
        if row["status"] != "deleted":
            conn.rollback()
            raise ValueError("只有已删除的资料可以恢复。")
        conn.execute(
            """
            UPDATE documents
            SET status='active', is_current=0, deleted_at=NULL,
                processing_status='pending', processing_error=NULL,
                updated_at=datetime('now')
            WHERE id=?
            """,
            (document_id,),
        )
        conn.execute(
            """
            UPDATE chunks
            SET status='active', vector_status='pending', vector_error=NULL, indexed_at=NULL
            WHERE doc_id=?
            """,
            (document_id,),
        )
        conn.commit()
        return get_document(document_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()



def get_document_for_processing(document_id: str) -> dict | None:
    """Internal lookup including the relative source path; never return this directly to clients."""
    conn = connect_db()
    try:
        row = conn.execute(
            """
            SELECT id, filename, file_type, file_path, file_sha256, source_pdf_sha256, document_title,
                   source_kind, status, is_current, review_status, published_at
            FROM documents WHERE id=?
            """,
            (document_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def set_document_processing_state(document_id: str, state: str, error: str | None = None) -> None:
    if state not in {"pending", "processing", "failed"}:
        raise ValueError("Unsupported document processing state")
    conn = connect_db()
    try:
        conn.execute(
            "UPDATE documents SET processing_status=?, processing_error=?, updated_at=datetime('now') WHERE id=? AND status='active' AND is_current=0 AND published_at IS NULL",
            (state, error[:1000] if error else None, document_id),
        )
        conn.commit()
    finally:
        conn.close()


def replace_document_chunks(document_id: str, chunks: list[dict]) -> dict:
    """Atomically replace only unpublished, unindexed chunks after successful parsing."""
    if not chunks:
        raise ValueError("解析结果为空，不能保存 Chunk。")
    conn = connect_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        document = conn.execute(
            "SELECT id, status, is_current, review_status, published_at FROM documents WHERE id=?",
            (document_id,),
        ).fetchone()
        if document is None:
            raise KeyError("教材资料不存在。")
        if document["status"] != "active":
            raise ValueError("已删除的资料不能重新解析。")
        if document["is_current"] or document["published_at"]:
            raise ValueError("已发布的当前版本不能重新解析或覆盖。")
        indexed = int(conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE doc_id=? AND vector_status='indexed'",
            (document_id,),
        ).fetchone()[0])
        if indexed:
            raise ValueError("该资料已有已索引 Chunk，禁止直接覆盖。")

        conn.execute("DELETE FROM chunks WHERE doc_id=?", (document_id,))
        columns = (
            "id, doc_id, chunk_idx, content, source_file, course, chapter, status, "
            "chunk_type, chapter_no, chapter_title, section_id, section_title, "
            "printed_page_start, printed_page_end, printed_pages_json, "
            "pdf_file_page_indices_json, source_page_ids_json, source_title, source_author, "
            "source_pdf_sha256, content_hash, contains_formula, rag_ready, review_status, "
            "asset_id, asset_type, asset_no, image_path, label, metadata_json, "
            "vector_status, vector_error, indexed_at"
        )
        placeholders = ",".join("?" for _ in columns.split(","))
        sql = f"INSERT INTO chunks({columns}) VALUES ({placeholders})"
        for item in chunks:
            values = (
                item["id"], document_id, item["chunk_idx"], item["content"],
                item["source_file"], item["course"], item["chapter"], item.get("status", "active"),
                item["chunk_type"], item.get("chapter_no"), item.get("chapter_title"),
                item.get("section_id"), item.get("section_title"),
                item.get("printed_page_start"), item.get("printed_page_end"),
                item.get("printed_pages_json", "[]"), item.get("pdf_file_page_indices_json", "[]"),
                item.get("source_page_ids_json", "[]"), item.get("source_title"),
                item.get("source_author"), item.get("source_pdf_sha256"), item["content_hash"],
                item.get("contains_formula", 0), item.get("rag_ready", 0),
                item.get("review_status", "pending_review"), item.get("asset_id"),
                item.get("asset_type"), item.get("asset_no"), item.get("image_path"),
                item.get("label"), item.get("metadata_json"),
                item.get("vector_status", "pending"), item.get("vector_error"), item.get("indexed_at"),
            )
            conn.execute(sql, values)

        chapter_rows = conn.execute(
            "SELECT DISTINCT chapter_no, chapter_title FROM chunks WHERE doc_id=? ORDER BY chapter_no",
            (document_id,),
        ).fetchall()
        chapter_values = [
            f"第{row['chapter_no']}章 {row['chapter_title']}"
            for row in chapter_rows if row["chapter_no"] and row["chapter_title"]
        ]
        chapter_label = chapter_values[0] if len(chapter_values) == 1 else ("多章节" if chapter_values else "待人工校验")
        ready_count = sum(int(bool(item.get("rag_ready"))) for item in chunks)
        conn.execute(
            """
            UPDATE documents
            SET chapter=?, processing_status='pending', processing_error=NULL,
                processed_at=datetime('now'), review_status='pending_review',
                updated_at=datetime('now')
            WHERE id=?
            """,
            (chapter_label, document_id),
        )
        conn.commit()
        return {"chunk_count": len(chunks), "rag_ready_count": ready_count, "needs_review_count": len(chunks) - ready_count}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def list_document_chunks(document_id: str, *, limit: int = 50, offset: int = 0) -> dict | None:
    conn = connect_db()
    try:
        exists = conn.execute("SELECT 1 FROM documents WHERE id=?", (document_id,)).fetchone()
        if exists is None:
            return None
        total = int(conn.execute("SELECT COUNT(*) FROM chunks WHERE doc_id=?", (document_id,)).fetchone()[0])
        rows = conn.execute(
            """
            SELECT id, chunk_idx, content, chunk_type, chapter_no, chapter_title,
                   section_id, section_title, printed_page_start, printed_page_end,
                   printed_pages_json, content_hash, contains_formula, rag_ready,
                   review_status, asset_type, asset_no, label, vector_status, source_pdf_sha256
            FROM chunks WHERE doc_id=? ORDER BY chunk_idx LIMIT ? OFFSET ?
            """,
            (document_id, limit, offset),
        ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            try:
                import json
                item["printed_pages"] = json.loads(item.pop("printed_pages_json") or "[]")
            except (TypeError, ValueError):
                item["printed_pages"] = []
                item.pop("printed_pages_json", None)
            # Keep the existing API shape and correct only verified baseline metadata.
            source_hash = item.pop("source_pdf_sha256")
            corrected = apply_metadata_errata({**item, "doc_id": document_id,
                                               "chunk_id": item["id"],
                                               "source_pdf_sha256": source_hash})
            item["section_id"] = corrected["section_id"]
            item["section_title"] = corrected["section_title"]
            items.append(item)
        return {"items": items, "total": total, "limit": limit, "offset": offset}
    finally:
        conn.close()


def update_document_chunk(document_id: str, chunk_id: str, changes: dict) -> dict | None:
    """Edit a not-yet-published chunk and reopen document review if needed."""
    import hashlib
    import json

    allowed = {
        "content", "chapter_no", "chapter_title", "section_id", "section_title",
        "printed_pages", "asset_no", "asset_type", "label",
    }
    unknown = sorted(set(changes) - allowed)
    if unknown:
        raise ValueError(f"不允许修改这些字段：{', '.join(unknown)}")
    if not changes:
        raise ValueError("没有提供需要修改的字段。")

    conn = connect_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        document = conn.execute(
            "SELECT status, is_current, published_at FROM documents WHERE id=?",
            (document_id,),
        ).fetchone()
        if document is None:
            conn.rollback()
            return None
        if document["status"] != "active" or document["is_current"] or document["published_at"]:
            raise ValueError("只能编辑尚未发布的有效资料。")
        row = conn.execute(
            "SELECT * FROM chunks WHERE id=? AND doc_id=?",
            (chunk_id, document_id),
        ).fetchone()
        if row is None:
            conn.rollback()
            return None
        current = dict(row)
        updates: dict[str, object] = {}

        if "content" in changes:
            content = changes["content"]
            if not isinstance(content, str) or not content.strip() or len(content) > 100000:
                raise ValueError("Chunk 正文不能为空，且不能超过100000个字符。")
            updates["content"] = content.strip()
            updates["content_hash"] = hashlib.sha256(content.strip().encode("utf-8")).hexdigest()

        if "chapter_no" in changes:
            value = changes["chapter_no"]
            if value is not None and (type(value) is not int or value < 1 or value > 99):
                raise ValueError("chapter_no 必须为1—99的整数或 null。")
            updates["chapter_no"] = value
        for field, max_len in (("chapter_title", 200), ("section_id", 40), ("section_title", 200),
                               ("asset_no", 40), ("asset_type", 40), ("label", 500)):
            if field in changes:
                value = changes[field]
                if value is not None and (not isinstance(value, str) or len(value) > max_len):
                    raise ValueError(f"{field} 必须为不超过{max_len}个字符的文本或 null。")
                updates[field] = value.strip() if isinstance(value, str) else None

        printed_pages = None
        if "printed_pages" in changes:
            value = changes["printed_pages"]
            if not isinstance(value, list) or any(type(page) is not int or page < 1 for page in value):
                raise ValueError("printed_pages 必须为正整数数组。")
            printed_pages = sorted(set(value))
            updates["printed_pages_json"] = json.dumps(printed_pages, ensure_ascii=False)
            updates["printed_page_start"] = printed_pages[0] if printed_pages else None
            updates["printed_page_end"] = printed_pages[-1] if printed_pages else None
        else:
            try:
                printed_pages = json.loads(current.get("printed_pages_json") or "[]")
            except (TypeError, ValueError):
                printed_pages = []

        merged = {**current, **updates}
        ready = bool(
            str(merged.get("content") or "").strip()
            and printed_pages
            and merged.get("chapter_no")
            and merged.get("chapter_title")
            and merged.get("section_id")
            and merged.get("section_title")
        )
        updates.update({
            "rag_ready": int(ready),
            "review_status": "pending_review",
            "vector_status": "pending",
            "vector_error": None,
            "indexed_at": None,
        })
        assignments = ", ".join(f'"{field}"=?' for field in updates)
        conn.execute(
            f"UPDATE chunks SET {assignments} WHERE id=? AND doc_id=?",
            (*updates.values(), chunk_id, document_id),
        )
        conn.execute(
            "UPDATE chunks SET review_status='pending_review' WHERE doc_id=? AND status='active'",
            (document_id,),
        )
        conn.execute(
            "UPDATE documents SET review_status='pending_review', updated_at=datetime('now') WHERE id=?",
            (document_id,),
        )
        conn.commit()
        result = conn.execute(
            """
            SELECT id, chunk_idx, content, chapter_no, chapter_title, section_id, section_title,
                   printed_pages_json, content_hash, rag_ready, review_status
            FROM chunks WHERE id=? AND doc_id=?
            """,
            (chunk_id, document_id),
        ).fetchone()
        item = dict(result)
        item["printed_pages"] = json.loads(item.pop("printed_pages_json") or "[]")
        return item
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def review_document(document_id: str, decision: str) -> dict | None:
    """Accept/reject content for review only; publication and indexing happen later."""
    if decision not in {"accept", "reject"}:
        raise ValueError("decision 必须是 accept 或 reject。")
    conn = connect_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        document = conn.execute(
            "SELECT id, status, is_current, published_at FROM documents WHERE id=?",
            (document_id,),
        ).fetchone()
        if document is None:
            conn.rollback()
            return None
        if document["status"] != "active" or document["is_current"] or document["published_at"]:
            raise ValueError("已删除或已发布的资料不能在此处审核。")
        total = int(conn.execute("SELECT COUNT(*) FROM chunks WHERE doc_id=? AND status='active'", (document_id,)).fetchone()[0])
        if total == 0:
            raise ValueError("资料尚无 Chunk，请先执行文本解析。")
        if decision == "accept":
            not_ready = int(conn.execute(
                """
                SELECT COUNT(*) FROM chunks
                WHERE doc_id=? AND status='active'
                  AND (rag_ready<>1 OR printed_page_start IS NULL OR chapter_no IS NULL
                       OR chapter_title IS NULL OR section_id IS NULL OR section_title IS NULL)
                """,
                (document_id,),
            ).fetchone()[0])
            if not_ready:
                raise ValueError(f"仍有 {not_ready} 个 Chunk 缺少可信印刷页码或章节/小节信息，请补充后再通过审核。")
            doc_review = "accepted"
            chunk_review = "accepted"
        else:
            doc_review = "rejected"
            chunk_review = "rejected"
        conn.execute(
            "UPDATE chunks SET review_status=? WHERE doc_id=? AND status='active'",
            (chunk_review, document_id),
        )
        conn.execute(
            "UPDATE documents SET review_status=?, updated_at=datetime('now') WHERE id=?",
            (doc_review, document_id),
        )
        conn.commit()
        return {"document_id": document_id, "review_status": doc_review, "chunk_count": total,
                "is_current": 0, "published": False}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

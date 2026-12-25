"""Register the existing curated textbook without rebuilding or modifying its index."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

from app.config import ROOT, DATA, CORPUS, DB_DIR, COLLECTION, MODEL, DIMENSION, MAX_LENGTH
from app.corpus import load_corpus, metadata
from app.database import connect_db, get_db_path, get_database_status
from app.api.document_repository import normalize_document_key

BASELINE_ID = "textbook_ch1_3_baseline_v1"
EXPECTED_TYPES = {"body_text": 163, "visual_asset": 45}
EXPECTED_ASSETS = {"figure": 31, "formula": 9, "table": 3,
                   "notation": 1, "data_dictionary_card_set": 1}
EXPECTED_COUNT = sum(EXPECTED_TYPES.values())


def require(condition, message: str) -> None:
    if not condition:
        raise ValueError(message)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_baseline(corpus: Path, asset_root: Path):
    """Validate exactly the existing curated corpus, retaining its source order."""
    fingerprint = sha256_file(corpus)
    records = load_corpus(corpus, asset_root)
    require(sha256_file(corpus) == fingerprint, "JSONL 在读取期间发生变化，请停止其他程序后重试。")
    require(Counter(r["chunk_type"] for r in records) == EXPECTED_TYPES,
            "基准 JSONL 类型/数量不符，预期正文163、视觉45。")
    visual = [r for r in records if r["chunk_type"] == "visual_asset"]
    require(Counter(r["asset_type"] for r in visual) == EXPECTED_ASSETS, "视觉资源类型/数量不符。")
    require(len({r["asset_id"] for r in visual}) == len(visual), "视觉资源 ID 重复。")
    for key in ("source_title", "source_author", "source_file", "source_pdf_sha256"):
        require(all(isinstance(r[key], str) and r[key].strip() and r[key] == records[0][key]
                    for r in records), f"基准语料来源字段不一致：{key}")
    require(re.fullmatch(r"[a-f0-9]{64}", records[0]["source_pdf_sha256"]) is not None,
            "原 PDF 哈希格式无效。")
    for r in records:
        require(hashlib.sha256(r["text"].encode("utf-8")).hexdigest() == r["content_hash"],
                f"文本哈希不符：{r['chunk_id']}")
        require(type(r["contains_formula"]) is bool, f"公式标志无效：{r['chunk_id']}")
        for key in ("chapter_title", "section_id", "section_title"):
            require(isinstance(r[key], str) and r[key].strip(), f"章节信息无效：{r['chunk_id']} / {key}")
    return records, fingerprint


def verify_collection(col, records, fingerprint: str) -> None:
    """Use only Chroma read APIs and compare each stored item with the JSONL."""
    expected = {"ready": True, "model": MODEL, "dimension": DIMENSION,
                "max_length": MAX_LENGTH, "expected_count": EXPECTED_COUNT,
                "corpus_sha256": fingerprint}
    info = col.metadata or {}
    for key, value in expected.items():
        require(type(info.get(key)) is type(value) and info[key] == value,
                f"Chroma collection 元数据不符：{key}（实际 {info.get(key)!r}，预期 {value!r}）")
    require(col.count() == EXPECTED_COUNT, "Chroma collection 数量不为208。")
    found = set()
    # Batch retrieval keeps memory small; check the complete ID set (not just count).
    for start in range(0, len(records), 64):
        part = records[start:start + 64]
        by_id = {r["chunk_id"]: r for r in part}
        raw = col.get(ids=list(by_id), include=["documents", "metadatas", "embeddings"])
        ids = raw["ids"]
        require(len(ids) == len(by_id) and set(ids) == set(by_id), "Chroma 缺少或重复基准 Chunk ID。")
        docs, metas, vectors = raw["documents"], raw["metadatas"], raw["embeddings"]
        require(all(x is not None and len(x) == len(ids) for x in (docs, metas, vectors)),
                "Chroma 返回的文本、元数据或向量数量不符。")
        for cid, doc, meta, vector in zip(ids, docs, metas, vectors):
            r = by_id[cid]
            require(doc == r["text"], f"Chroma 文本不符：{cid}")
            require(isinstance(meta, dict), f"Chroma 元数据缺失：{cid}")
            # Lists were stored as JSON strings by app.corpus.metadata.
            for key, value in metadata(r).items():
                actual = meta.get(key)
                if isinstance(r[key], (list, dict)):
                    try:
                        actual = json.loads(actual)
                    except (TypeError, ValueError):
                        raise ValueError(f"Chroma 元数据 JSON 无效：{cid} / {key}") from None
                    value = r[key]
                require(type(actual) is type(value) and actual == value,
                        f"Chroma 元数据不符：{cid} / {key}")
            require(vector is not None and len(vector) == DIMENSION,
                    f"Chroma 向量维数不符：{cid}")
            require(all(math.isfinite(x) for x in vector) and any(x != 0 for x in vector),
                    f"Chroma 向量无效：{cid}")
            found.add(cid)
    require(len(found) == EXPECTED_COUNT, "Chroma ID 集合不完整。")


def _snapshot_worker(snapshot: Path, payload: Path) -> None:
    # Chroma PersistentClient may maintain/migrate its local database even for get().
    # It is deliberately launched ONLY against a temporary copy, never against DB_DIR.
    import chromadb
    from chromadb.config import Settings

    data = json.loads(payload.read_text(encoding="utf-8"))
    db = chromadb.PersistentClient(path=str(snapshot), settings=Settings(anonymized_telemetry=False))
    col = db.get_collection(COLLECTION, embedding_function=None)
    verify_collection(col, data["records"], data["fingerprint"])


def verify_index_snapshot(db_dir: Path, records, fingerprint: str) -> None:
    """Copy the stopped local Chroma store and verify it in a child process.
    
    Child process exit releases Windows file handles before temporary cleanup.
    Never call get_or_create_collection(), add(), modify(), or build_index().
    """
    require(db_dir.is_dir() and (db_dir / "chroma.sqlite3").is_file(),
            f"现有 ChromaDB 不存在：{db_dir}；禁止自动创建或重建。")
    require(not any(p.is_symlink() for p in db_dir.rglob("*")),
            "ChromaDB 存在符号链接，拒绝复制，请检查目录。")
    with tempfile.TemporaryDirectory(prefix="course-qa-baseline-") as temp:
        folder = Path(temp)
        snapshot = folder / "chroma"
        shutil.copytree(db_dir, snapshot)
        payload = folder / "records.json"
        payload.write_text(json.dumps({"records": records, "fingerprint": fingerprint},
                                      ensure_ascii=False), encoding="utf-8")
        child = subprocess.run(
            [sys.executable, "-m", "app.baseline_registration", "--snapshot-worker",
             str(snapshot), str(payload)],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "ANONYMIZED_TELEMETRY": "FALSE"},
            timeout=180,
        )
        if child.returncode:
            detail = (child.stderr or child.stdout or "无详细输出").strip()
            raise RuntimeError("Chroma 临时副本核验失败；原向量库未修改。\n" + detail[-4000:])


def _document_row(corpus: Path, records, fingerprint: str) -> dict:
    source = records[0]
    return {
        "id": BASELINE_ID, "filename": corpus.name,
        # V1.2 permits only pdf/md/txt. JSONL is a text data source, distinguished by source_kind.
        "file_type": "txt", "file_path": corpus.relative_to(ROOT).as_posix()
        if corpus.is_relative_to(ROOT) else str(corpus),
        "course": "软件工程", "chapter": "第1-3章",
        "status": "active", "uploaded_by": None,
        "processing_status": "indexed", "processing_error": None,
        "file_size_bytes": corpus.stat().st_size, "file_sha256": fingerprint,
        "index_collection": COLLECTION, "index_model": MODEL,
        "document_title": source["source_title"],
        "document_key": normalize_document_key(source["source_title"]),
        "version_no": 1, "is_current": 1, "review_status": "accepted",
        "source_kind": "curated_jsonl", "source_pdf_sha256": source["source_pdf_sha256"],
        "deleted_at": None,
    }


def _chunk_row(r: dict, idx: int) -> dict:
    row = {
        "id": r["chunk_id"], "doc_id": BASELINE_ID, "chunk_idx": idx,
        "content": r["text"], "course": "软件工程",
        "chapter": f"第{r['chapter_no']}章 {r['chapter_title']}", "status": "active",
        "contains_formula": int(r["contains_formula"]), "rag_ready": 1,
        "review_status": "accepted", "vector_status": "indexed", "vector_error": None,
        "metadata_json": json.dumps({k: v for k, v in r.items() if k != "text"}, ensure_ascii=False),
    }
    for k in ("source_file", "chunk_type", "chapter_no", "chapter_title", "section_id",
              "section_title", "printed_page_start", "printed_page_end", "source_title",
              "source_author", "source_pdf_sha256", "content_hash", "asset_id", "asset_type",
              "asset_no", "image_path", "label"):
        row[k] = r.get(k)
    for k in ("printed_pages", "pdf_file_page_indices", "source_page_ids"):
        row[k + "_json"] = json.dumps(r[k], ensure_ascii=False)
    return row


def _assert_equal_row(actual, expected: dict, label: str) -> None:
    for key, value in expected.items():
        stored = actual[key]
        if key.endswith("_json"):
            stored = json.loads(stored)
            value = json.loads(value)
        require(stored == value, f"SQLite 已有基准记录不一致：{label} / {key}；拒绝覆盖。")


def _inspect_registration(conn, doc, chunks) -> bool:
    """Return True for an identical registration, otherwise check for collisions."""
    current = conn.execute("SELECT * FROM documents WHERE id=?", (BASELINE_ID,)).fetchone()
    if current is not None:
        _assert_equal_row(current, doc, BASELINE_ID)
        require(current["published_at"] and current["processed_at"], "已有基准文档缺少发布时间。")
        stored = conn.execute("SELECT * FROM chunks WHERE doc_id=? ORDER BY chunk_idx", (BASELINE_ID,)).fetchall()
        require(len(stored) == len(chunks), "SQLite 基准 Chunk 数量不一致；拒绝修补或覆盖。")
        for actual, expected in zip(stored, chunks):
            _assert_equal_row(actual, expected, expected["id"])
            require(actual["indexed_at"], f"已有 Chunk 缺少索引登记时间：{expected['id']}")
        return True

    # A different document with the same key/hash/source must be resolved explicitly.
    collision = conn.execute(
        """SELECT id FROM documents WHERE document_key=? OR file_sha256=?
           OR source_pdf_sha256=? OR file_sha256=? OR source_pdf_sha256=? LIMIT 1""",
        (doc["document_key"], doc["file_sha256"], doc["source_pdf_sha256"],
         doc["source_pdf_sha256"], doc["file_sha256"]),
    ).fetchone()
    require(collision is None, "已有同名/同源/同哈希文档，拒绝覆盖或创建冲突版本。")
    ids = [c["id"] for c in chunks]
    placeholders = ",".join("?" for _ in ids)
    collision = conn.execute(f"SELECT id FROM chunks WHERE id IN ({placeholders}) LIMIT 1", ids).fetchone()
    require(collision is None, "已有 Chunk ID 冲突，拒绝覆盖。")
    return False


def _insert(conn, table: str, row: dict) -> None:
    columns = ",".join(row)
    placeholders = ",".join("?" for _ in row)
    conn.execute(f"INSERT INTO {table}({columns}) VALUES ({placeholders})", tuple(row.values()))


def _backup(db_path: Path) -> Path:
    """SQLite backup API captures committed WAL data, under the caller's writer lock."""
    directory = db_path.parent / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{db_path.stem}_before_baseline_{datetime.now():%Y%m%d_%H%M%S_%f}.db"
    source = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        dest = sqlite3.connect(path)
        try:
            source.backup(dest)
            dest.commit()
        finally:
            dest.close()
    finally:
        source.close()
    return path


def register_baseline(*, apply: bool = False, db_path: Path | None = None,
                      corpus: Path = CORPUS, asset_root: Path = DATA,
                      db_dir: Path = DB_DIR) -> dict:
    """Check everything before inserting. No UPDATE, DELETE or vector writes."""
    db_path = Path(db_path or get_db_path()).resolve()
    corpus, asset_root, db_dir = (Path(p).resolve() for p in (corpus, asset_root, db_dir))
    health = get_database_status(db_path)
    require(health["status"] == "ready", f"SQLite V1.2 状态异常：{health}")
    records, fingerprint = read_baseline(corpus, asset_root)
    verify_index_snapshot(db_dir, records, fingerprint)
    require(sha256_file(corpus) == fingerprint, "JSONL 在核验过程中发生变化。")
    doc = _document_row(corpus, records, fingerprint)
    chunks = [_chunk_row(r, i) for i, r in enumerate(records)]
    conn = connect_db(db_path)
    backup = None
    try:
        conn.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        require(conn.execute("PRAGMA user_version").fetchone()[0] == 2, "SQLite 版本不是2。")
        require(not conn.execute("PRAGMA foreign_key_check").fetchone(), "SQLite 外键检查失败。")
        # Validate schema BEFORE any writes (including fields used for the entire import).
        for table, row in (("documents", doc), ("chunks", chunks[0])):
            columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            extra = {"processed_at", "published_at"} if table == "documents" else {"indexed_at"}
            require(set(row) | extra <= columns, f"SQLite {table} 缺少注册所需字段。")
        already = _inspect_registration(conn, doc, chunks)
        if already:
            status = "already_registered"
        elif not apply:
            status = "ready_to_register"
        else:
            backup = _backup(db_path)
            stamp = conn.execute("SELECT datetime('now')").fetchone()[0]
            _insert(conn, "documents", {**doc, "published_at": stamp, "processed_at": stamp})
            for chunk in chunks:
                _insert(conn, "chunks", {**chunk, "indexed_at": stamp})
            require(_inspect_registration(conn, doc, chunks), "注册后复核失败。")
            require(not conn.execute("PRAGMA foreign_key_check").fetchone(), "注册后外键检查失败。")
            conn.commit()
            status = "registered"
        return {
            "status": status, "database": str(db_path), "document_id": BASELINE_ID,
            "source_jsonl_sha256": fingerprint, "total_chunks": len(chunks),
            "body_text": EXPECTED_TYPES["body_text"], "visual_asset": EXPECTED_TYPES["visual_asset"],
            "visual_paths_verified": EXPECTED_TYPES["visual_asset"],
            "collection": COLLECTION, "model": MODEL, "dimension": DIMENSION,
            "verified_indexed_chunks": len(chunks),
            "registered_chunks": len(chunks) if status != "ready_to_register" else 0,
            "foreign_key_check": "OK",
            "backup": str(backup) if backup else None,
        }
    finally:
        conn.close()  # Rolls back uncommitted work on every failure.


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "--snapshot-worker":
        raise SystemExit("Use python -m scripts.knowledge.register_baseline_corpus")
    _snapshot_worker(Path(sys.argv[2]), Path(sys.argv[3]))

"""Offline, staged rebuild of the two dedicated course Chroma collections.

No writes to SQLite or the original corpus. The embedding/Chroma process exits
before renaming directories, including on Windows.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4
from datetime import datetime, timezone

from app.config import ROOT, DATA, CORPUS, DB_DIR, COLLECTION, MODEL, DIMENSION, MAX_LENGTH
from app.baseline_registration import BASELINE_ID, read_baseline, verify_collection
from app.database import connect_db
from app.managed_index import MANAGED_COLLECTION, MANAGED_METADATA, active_records, _check_stored, _validate_vectors
from app.corpus import metadata


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")).hexdigest()


def source_snapshot():
    baseline, fingerprint = read_baseline(CORPUS, DATA)
    expected = {r["chunk_id"]: (r["text"], r["content_hash"]) for r in baseline}
    conn = connect_db()
    try:
        if conn.execute("PRAGMA user_version").fetchone()[0] != 2:
            raise ValueError("需要 V1.2 知识库数据库。")
        stored = {r["id"]:(r["content"],r["content_hash"]) for r in conn.execute(
            "SELECT id,content,content_hash FROM chunks WHERE doc_id=?", (BASELINE_ID,))}
        if stored != expected:
            raise ValueError("基准 JSONL 与 SQLite 已注册教材的 ID 或文本不一致，停止重建。")
        # Do not silently omit an otherwise published chunk with inconsistent vector status.
        inconsistent = conn.execute("""SELECT COUNT(*) FROM chunks c JOIN documents d ON c.doc_id=d.id
           WHERE d.status='active' AND d.is_current=1 AND d.review_status='accepted'
             AND d.processing_status='indexed' AND d.published_at IS NOT NULL
             AND c.status='active' AND c.review_status='accepted' AND c.rag_ready=1
             AND (c.vector_status IS NULL OR c.vector_status<>'indexed')""").fetchone()[0]
        if inconsistent:
            raise ValueError("存在发布状态与 Chunk 索引状态不一致的资料，请先检查资料状态。")
    finally:
        conn.close()
    active = active_records()
    seen = set()
    managed = []
    for row in active:
        cid = row["chunk_id"]
        if cid in seen or hashlib.sha256(row["text"].encode("utf-8")).hexdigest() != row["content_hash"]:
            raise ValueError("有效 Chunk 重复或内容哈希错误，停止重建。")
        seen.add(cid)
        if row["index_collection"] == COLLECTION:
            if expected.get(cid) != (row["text"], row["content_hash"]):
                raise ValueError("有效基准 Chunk 不一致。")
        elif row["index_collection"] == MANAGED_COLLECTION:
            managed.append({k:v for k,v in row.items() if k!="index_collection"})
        else:
            raise ValueError("未知索引集合。")
    return {"baseline":baseline,"managed":managed,"corpus_sha256":fingerprint,
            "active_baseline_count":sum(r["index_collection"]==COLLECTION for r in active)}


def tree_digest(path):
    """Fingerprint old store before and after staging to detect changes."""
    path = Path(path)
    if not path.is_dir() or path.is_symlink():
        raise ValueError("现有 Chroma 目录不存在或为符号链接。")
    digest=hashlib.sha256()
    for p in sorted(path.rglob("*"),key=lambda p:p.relative_to(path).as_posix()):
        if p.is_symlink():
            raise ValueError("Chroma 目录存在符号链接，停止操作。")
        if p.is_file():
            digest.update(p.relative_to(path).as_posix().encode("utf-8")+b"\0")
            with p.open("rb") as f:
                for block in iter(lambda:f.read(1024*1024),b""):
                    digest.update(block)
            digest.update(b"\0")
    return digest.hexdigest()


@contextmanager
def exclusive_job(parent):
    lock=parent/".chroma_rebuild.lock"
    try:
        fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError:
        raise RuntimeError("存在离线重建锁。请勿同时运行；如上次异常退出，先检查备份目录及运行进程。") from None
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            f.write(str(os.getpid()))
        yield
    finally:
        lock.unlink(missing_ok=True)


def build_collections(db, snapshot, embed):
    """Only called on an empty staging store. No access to the live Chroma."""
    if db.list_collections():
        raise ValueError("临时 Chroma 目录不是空库。")
    baseline = snapshot["baseline"]
    managed = snapshot["managed"]
    info = {"model":MODEL,"dimension":DIMENSION,"max_length":MAX_LENGTH,
            "corpus_sha256":snapshot["corpus_sha256"],"expected_count":len(baseline),"ready":False}
    baseline_col=db.create_collection(COLLECTION,embedding_function=None,
        configuration={"hnsw":{"space":"cosine"}},metadata=info)
    managed_col=db.create_collection(MANAGED_COLLECTION,embedding_function=None,
        configuration={"hnsw":{"space":"cosine"}},metadata=MANAGED_METADATA)
    for col,records in ((baseline_col,baseline),(managed_col,managed)):
        for start in range(0,len(records),32):
            batch=records[start:start+32]
            vectors=embed([r["text"] for r in batch])
            _validate_vectors(vectors,len(batch))
            col.add(ids=[r["chunk_id"] for r in batch],documents=[r["text"] for r in batch],
                    metadatas=[metadata(r) for r in batch],embeddings=vectors)
            print(f"{col.name}: {start+len(batch)}/{len(records)}",flush=True)
        if col.count()!=len(records):
            raise RuntimeError("重建索引数量不一致。")
    baseline_col.modify(metadata={**info,"ready":True})
    verify_collection(baseline_col,baseline,snapshot["corpus_sha256"])
    if any((managed_col.metadata or {}).get(k)!=v for k,v in MANAGED_METADATA.items()):
        raise RuntimeError("管理型索引元数据不符。")
    _check_stored(managed_col,managed,managed=True)


def _worker(stage,payload):
    import chromadb
    from app.embedding import embed
    snapshot=json.loads(Path(payload).read_text(encoding="utf-8"))
    db=chromadb.PersistentClient(path=str(stage))
    build_collections(db,snapshot,embed)


def _verify_worker(stage,payload):
    # Reopen in a second process to verify persisted records, not just in-memory objects.
    import chromadb
    snapshot=json.loads(Path(payload).read_text(encoding="utf-8"))
    db=chromadb.PersistentClient(path=str(stage))
    baseline=db.get_collection(COLLECTION,embedding_function=None)
    managed=db.get_collection(MANAGED_COLLECTION,embedding_function=None)
    verify_collection(baseline,snapshot["baseline"],snapshot["corpus_sha256"])
    if managed.count()!=len(snapshot["managed"]) or any((managed.metadata or {}).get(k)!=v for k,v in MANAGED_METADATA.items()):
        raise RuntimeError("持久化后的管理型索引校验失败。")
    _check_stored(managed,snapshot["managed"],managed=True)
    print("STAGED INDEX VERIFIED",flush=True)


def _run_worker(stage,payload):
    for mode in ("--worker","--verify-worker"):
        subprocess.run([sys.executable,"-m","scripts.knowledge.rebuild_knowledge_index",mode,
                        str(stage),str(payload)],cwd=ROOT,check=True,
                       env={**os.environ,"PYTHONIOENCODING":"utf-8","ANONYMIZED_TELEMETRY":"FALSE"})


def _switch(live,stage,backup):
    # Same-parent renames, with automatic rollback if the second rename fails.
    if backup.exists() or not stage.is_dir():
        raise RuntimeError("重建临时目录或备份路径异常。")
    live.rename(backup)
    try:
        stage.rename(live)
    except BaseException:
        try:
            backup.rename(live)
        except BaseException as exc:
            raise RuntimeError(f"自动恢复失败！请保持服务关闭，原索引备份：{backup}") from exc
        raise


def plan():
    snapshot=source_snapshot()
    return {"baseline_chunks":len(snapshot["baseline"]),
            "active_baseline_chunks":snapshot["active_baseline_count"],
            "managed_chunks":len(snapshot["managed"]),
            "corpus_sha256":snapshot["corpus_sha256"],
            "source_snapshot_sha256":_digest(snapshot)}


def rebuild(*, live=DB_DIR, snapshot_fn=source_snapshot, worker=_run_worker):
    live=Path(live).resolve()
    parent=live.parent
    if not (live/"chroma.sqlite3").is_file():
        raise ValueError("找不到现有 Chroma 数据库；此命令用于现有项目的安全重建。")
    with exclusive_job(parent):
        before=tree_digest(live)
        snap=snapshot_fn()
        signature=_digest(snap)
        token=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")+"_"+uuid4().hex[:8]
        stage=parent/(live.name+"_staging_"+token)
        backup=parent/(live.name+"_backup_"+token)
        payload=parent/(live.name+"_rebuild_payload_"+token+".json")
        manifest=parent/(live.name+"_rebuild_"+token+".json")
        result={"status":"prepared","backup":str(backup),"staging":str(stage),
                "source_snapshot_sha256":signature,"original_index_sha256":before,
                "baseline_chunks":len(snap["baseline"]),"managed_chunks":len(snap["managed"])}
        def write_manifest():
            temp=manifest.with_suffix(".json.tmp")
            temp.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
            temp.replace(manifest)
        try:
            payload.write_text(json.dumps(snap,ensure_ascii=False),encoding="utf-8")
            stage.mkdir()
            worker(stage,payload)
            if not (stage/"chroma.sqlite3").is_file():
                raise RuntimeError("临时 Chroma 缺少数据库文件。")
            if _digest(snapshot_fn())!=signature or tree_digest(live)!=before:
                raise RuntimeError("重建期间资料或原索引发生变化，未切换。请停止全部服务后重试。")
            result["new_index_sha256"]=tree_digest(stage)
            write_manifest()
            _switch(live,stage,backup)
            result["status"]="completed"
            write_manifest()
            return result
        finally:
            payload.unlink(missing_ok=True)
            # If the live directory disappeared, preserve staging for manual recovery.
            if live.is_dir() and stage.exists():
                shutil.rmtree(stage)


def restore(backup_name,*,live=DB_DIR,snapshot_fn=source_snapshot):
    live=Path(live).resolve()
    parent=live.parent
    prefix=live.name+"_backup_"
    if not backup_name.startswith(prefix) or Path(backup_name).name!=backup_name:
        raise ValueError("仅接受本命令生成的备份目录名称。")
    token=backup_name[len(prefix):]
    backup=parent/backup_name
    manifest=parent/(live.name+"_rebuild_"+token+".json")
    if not manifest.is_file() or not (backup/"chroma.sqlite3").is_file():
        raise ValueError("备份或对应重建记录不存在。")
    with exclusive_job(parent):
        info=json.loads(manifest.read_text(encoding="utf-8"))
        if info["source_snapshot_sha256"]!=_digest(snapshot_fn()):
            raise ValueError("知识库资料已改变；禁止恢复旧索引，请重新构建。")
        if tree_digest(backup)!=info["original_index_sha256"]:
            raise ValueError("备份目录已改变，停止恢复。")
        if live.exists():
            if not live.is_dir():
                raise ValueError("现有路径不是目录。")
            retained=parent/(live.name+"_before_restore_"+uuid4().hex[:12])
            _switch(live,backup,retained)
            return {"status":"restored","retained":str(retained)}
        backup.rename(live)
        return {"status":"restored","retained":None}

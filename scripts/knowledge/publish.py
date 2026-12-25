"""Publish the reviewed extension only; never replace the protected baseline."""
from __future__ import annotations
import argparse,json,math,shutil,sqlite3,sys
from datetime import datetime,timezone
from pathlib import Path
from uuid import uuid4
from collections import Counter
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from scripts.knowledge.freeze_corpus import BASELINE_HASH,REVIEW_HASH,digest,read_jsonl,require,sha
DOC_ID="textbook_ch4_6_extension_v1"
DOC_KEY="softwareengineeringtextbookch4to6extensionv1"
STAGED_COLLECTION="software_engineering_ch1_6_staging"
ACTIVE_SQL="""SELECT c.*,d.index_collection,d.index_model FROM chunks c JOIN documents d ON d.id=c.doc_id
WHERE d.status='active' AND d.is_current=1 AND d.review_status='accepted'
AND d.processing_status='indexed' AND d.published_at IS NOT NULL
AND c.status='active' AND c.review_status='accepted' AND c.rag_ready=1 AND c.vector_status='indexed'
ORDER BY c.doc_id,c.chunk_idx"""
def stamp():return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"_"+uuid4().hex[:8]
def load_inputs(root,run_id=None):
    folder=root/"data/chunks"; old=read_jsonl(folder/"textbook_ch1_3.jsonl")
    path=folder/"textbook_ch4_6_frozen.jsonl"; new=read_jsonl(path)
    merged=read_jsonl(folder/"textbook_ch1_6.jsonl")
    results=root/"evaluation/results/staging"
    manifest=json.loads((results/"freeze_manifest.json").read_text(encoding="utf-8"))
    require(len(old)==208 and digest(old)==BASELINE_HASH,"Original baseline differs")
    require(len(new)==148 and Counter(r["chapter_no"] for r in new)=={4:43,5:51,6:54},"Extension counts")
    require(all(r["rag_ready"] is True and r["review_status"]=="accepted" for r in new),"Extension not frozen")
    require(digest([dict(r,rag_ready=False,review_status="pending_review") for r in new])==REVIEW_HASH,"Reviewed snapshot differs")
    require(merged==old+new and len({r["chunk_id"] for r in merged})==356,"Merged snapshot differs")
    require(manifest["merged_digest"]==digest(merged) and manifest["frozen_digest"]==digest(new),"Freeze manifest differs")
    assets={r["chunk_id"]:r for r in manifest["assets"]};expected={r["chunk_id"]:r for r in merged if r["chunk_type"]=="visual_asset"}
    require(len(assets)==len(manifest["assets"])==111 and set(assets)==set(expected),"Asset coverage")
    for cid,r in expected.items():
        a=assets[cid];f=(root/"data"/r["image_path"]).resolve()
        require(a["image_path"]==r["image_path"] and f.is_relative_to((root/"data/visual_assets").resolve()) and f.is_file() and sha(f.read_bytes())==a["sha256"],f"Asset changed: {cid}")
    if run_id is None:
        runs=sorted(p for p in results.iterdir() if p.is_dir())
        require(bool(runs),"No isolated index run");run=runs[-1]
    else:
        require(Path(run_id).name==run_id and run_id not in (".",".."),"Invalid run_id");run=results/run_id
    report=json.loads((run/"summary.json").read_text(encoding="utf-8"))
    require(report["gate_pass"] is True and report["total"]==356 and report["corpus_digest"]==digest(merged)
        and not report["old_hit5_lost"] and not report["new_hit5_missed"] and report["asset_pass"]==report["asset_total"]==115
        and report["collection"]==STAGED_COLLECTION,"Staging index gate invalid")
    index=(root/report["index_dir"]).resolve()
    require(index==(root/"data/chroma_staging"/run.name).resolve() and (index/"chroma.sqlite3").is_file(),"Staging index path invalid")
    return old,new,path,index,run.name,manifest
def chunks_for(new):
    out=[]
    for i,r in enumerate(new):
        row=dict(id=r["chunk_id"],doc_id=DOC_ID,chunk_idx=i,content=r["text"],course="软件工程",
            chapter=f"第{r['chapter_no']}章 {r['chapter_title']}",status="active",contains_formula=int(r["contains_formula"]),
            rag_ready=1,review_status="accepted",vector_status="indexed",vector_error=None,
            metadata_json=json.dumps({k:v for k,v in r.items() if k!="text"},ensure_ascii=False))
        for k in ("source_file","chunk_type","chapter_no","chapter_title","section_id","section_title","printed_page_start","printed_page_end","source_title","source_author","source_pdf_sha256","content_hash","asset_id","asset_type","asset_no","image_path","label"):row[k]=r.get(k)
        for k in ("printed_pages","pdf_file_page_indices","source_page_ids"):row[k+"_json"]=json.dumps(r[k],ensure_ascii=False)
        out.append(row)
    return out
def doc_for(root,path,new,collection,model):
    return dict(id=DOC_ID,filename=path.name,file_type="txt",file_path=path.relative_to(root).as_posix(),
        course="软件工程",chapter="第4-6章",status="active",uploaded_by=None,processing_status="indexed",processing_error=None,
        file_size_bytes=path.stat().st_size,file_sha256=sha(path.read_bytes()),index_collection=collection,index_model=model,
        document_title=new[0]["source_title"]+"（第4—6章扩充资料）",document_key=DOC_KEY,version_no=1,is_current=1,
        review_status="accepted",source_kind="upload",source_pdf_sha256=new[0]["source_pdf_sha256"],deleted_at=None)
def same_row(a,b):
    return all(json.loads(a[k])==json.loads(v) if k.endswith("_json") and v is not None else a[k]==v for k,v in b.items())
def insert(conn,table,row):
    fields=",".join(row);params=",".join("?" for _ in row)
    conn.execute(f"INSERT INTO {table}({fields}) VALUES ({params})",tuple(row.values()))
def inspect_sql(conn,old,new,doc,chunks,record_from_row,baseline_collection,model):
    require(conn.execute("PRAGMA user_version").fetchone()[0]==2,"Expected database version 2")
    require(conn.execute("PRAGMA foreign_key_check").fetchone() is None,"Foreign key check failed")
    for table,row,extra in [("documents",doc,{"published_at","processed_at"}),("chunks",chunks[0],{"indexed_at"})]:
        require(set(row)|extra<={x[1] for x in conn.execute(f"PRAGMA table_info({table})")},f"Missing columns {table}")
    active={r["id"]:r for r in conn.execute(ACTIVE_SQL)}
    for r in old:
        cid=r["chunk_id"];require(cid in active,f"Missing baseline {cid}")
        a=active[cid];converted=record_from_row(a)
        require(a["index_collection"]==baseline_collection and a["index_model"]==model,f"Baseline index mismatch {cid}")
        require(all(converted.get(k)==v for k,v in r.items()),f"Baseline SQLite mismatch {cid}")
    d=conn.execute("SELECT * FROM documents WHERE id=?",(DOC_ID,)).fetchone()
    if d is not None:
        require(same_row(d,doc) and d["published_at"] and d["processed_at"],"Extension exists in different state")
        actual=conn.execute("SELECT * FROM chunks WHERE doc_id=? ORDER BY chunk_idx",(DOC_ID,)).fetchall()
        require(len(actual)==len(chunks) and all(same_row(a,b) and a["indexed_at"] for a,b in zip(actual,chunks)),"Existing extension differs")
        require(all(r["chunk_id"] in active for r in new),"Extension is not active")
        return True,active
    require(conn.execute("SELECT id FROM documents WHERE document_key=? OR file_sha256=?",(doc["document_key"],doc["file_sha256"])).fetchone() is None,"Conflicting document")
    ids=[r["chunk_id"] for r in new];p=",".join("?" for _ in ids)
    require(conn.execute(f"SELECT id FROM chunks WHERE id IN ({p}) LIMIT 1",ids).fetchone() is None,"Conflicting Chunk ID")
    new_assets={r.get("asset_no") for r in new if r["chunk_type"]=="visual_asset"}
    require(not any(x["asset_no"] in new_assets for x in active.values() if x["asset_no"]),"Conflicting active asset number")
    return False,active
def vectors_from_staged(col,new,manifest,metadata,model,dimension,max_length):
    m=col.metadata or {}
    require(m.get("ready") is True and m.get("corpus_digest")==manifest["merged_digest"] and m.get("model")==model
        and m.get("dimension")==dimension and m.get("max_length")==max_length and m.get("expected_count")==356 and col.count()==356,"Staging collection metadata differs")
    vectors={}
    for start in range(0,len(new),32):
        by_id={r["chunk_id"]:r for r in new[start:start+32]}
        raw=col.get(ids=list(by_id),include=["documents","metadatas","embeddings"])
        require(len(raw["ids"])==len(by_id) and set(raw["ids"])==set(by_id),"Missing staged vector ID")
        require(all(raw.get(k) is not None and len(raw[k])==len(by_id) for k in ("documents","metadatas","embeddings")),"Staged result incomplete")
        for cid,t,m,v in zip(raw["ids"],raw["documents"],raw["metadatas"],raw["embeddings"]):
            r=by_id[cid];require(t==r["text"] and m==metadata(r),f"Staged content mismatch {cid}")
            v=[float(x) for x in v];require(len(v)==dimension and all(math.isfinite(x) for x in v) and any(x!=0 for x in v),f"Invalid vector {cid}")
            vectors[cid]=v
    return vectors
def verify_managed(col,records,vectors,metadata,allow_missing=False):
    found=set()
    for start in range(0,len(records),32):
        expected={r["chunk_id"]:r for r in records[start:start+32]}
        raw=col.get(ids=list(expected),include=["documents","metadatas","embeddings"]);ids=raw["ids"]
        require(len(ids)==len(set(ids)) and set(ids)<=set(expected),"Unexpected managed IDs")
        if not allow_missing:require(set(ids)==set(expected),"Managed records missing")
        if not ids:continue
        require(all(raw.get(k) is not None and len(raw[k])==len(ids) for k in ("documents","metadatas","embeddings")),"Managed result incomplete")
        for cid,t,m,v in zip(ids,raw["documents"],raw["metadatas"],raw["embeddings"]):
            r=expected[cid];original=vectors[cid]
            require(t==r["text"] and m==metadata(r),f"Managed vector collision {cid}")
            require(len(v)==len(original) and all(math.isclose(float(x),y,rel_tol=1e-6,abs_tol=1e-7) for x,y in zip(v,original)),f"Managed vector differs {cid}")
            found.add(cid)
    return found
def backup(db_path,db_dir):
    directory=db_path.parent/"backups"/("publication_"+stamp())
    require(not directory.resolve().is_relative_to(db_dir.resolve()),"Backup inside runtime Chroma")
    directory.mkdir(parents=True,exist_ok=False)
    source=sqlite3.connect(db_path.as_uri()+"?mode=ro",uri=True,timeout=30)
    try:
        target=sqlite3.connect(directory/"database.db")
        try:source.backup(target)
        finally:target.close()
    finally:source.close()
    require((db_dir/"chroma.sqlite3").is_file() and not any(p.is_symlink() for p in db_dir.rglob("*")),"Runtime Chroma invalid")
    shutil.copytree(db_dir,directory/"chroma")
    return directory
def publish_transaction(conn,old,new,doc,chunks,vectors,*,record_from_row,metadata,baseline_collection,model,collection_factory,apply,backup_factory):
    conn.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
    try:
        already,active=inspect_sql(conn,old,new,doc,chunks,record_from_row,baseline_collection,model)
        records=[record_from_row(r) for r in chunks]
        if not apply:
            conn.rollback();return "already_published" if already else "ready_to_publish",None
        if already:
            verify_managed(collection_factory(False),records,vectors,metadata);conn.rollback();return "already_published",None
        path=backup_factory();print("BACKUP:",path,flush=True)
        col=collection_factory(True);found=verify_managed(col,records,vectors,metadata,allow_missing=True)
        missing=[r for r in records if r["chunk_id"] not in found]
        for i in range(0,len(missing),32):
            part=missing[i:i+32];col.add(ids=[r["chunk_id"] for r in part],documents=[r["text"] for r in part],metadatas=[metadata(r) for r in part],embeddings=[vectors[r["chunk_id"]] for r in part])
        verify_managed(col,records,vectors,metadata)
        ts=conn.execute("SELECT datetime('now')").fetchone()[0]
        insert(conn,"documents",dict(doc,published_at=ts,processed_at=ts))
        for r in chunks:insert(conn,"chunks",dict(r,indexed_at=ts))
        ok,after=inspect_sql(conn,old,new,doc,chunks,record_from_row,baseline_collection,model)
        require(ok and set(after)==set(active)|{r["chunk_id"] for r in new},"Active records changed unexpectedly")
        require(all(dict(after[cid])==dict(r) for cid,r in active.items()),"Existing active records changed")
        conn.commit();return "published",path
    except Exception:
        conn.rollback()
        # Any unregistered vectors are excluded by the SQLite allowlist.
        raise
def main():
    p=argparse.ArgumentParser();p.add_argument("--apply",action="store_true");p.add_argument("--run-id");args=p.parse_args()
    old,new,path,index,run_id,manifest=load_inputs(ROOT,args.run_id)
    from app.database import connect_db,get_db_path,get_database_status
    from app.config import DB_DIR,COLLECTION,MODEL,DIMENSION,MAX_LENGTH
    from app.corpus import metadata
    from app.managed_index import managed_collection,MANAGED_COLLECTION,record_from_row
    import chromadb
    db_dir=Path(DB_DIR).resolve();db_path=get_db_path()
    require(db_dir!=index and not index.is_relative_to(db_dir) and not db_dir.is_relative_to(index),"Staging and runtime overlap")
    require((db_dir/"chroma.sqlite3").is_file(),"Runtime Chroma missing")
    require(get_database_status(db_path)["status"]=="ready","Runtime SQLite not ready")
    client=chromadb.PersistentClient(path=str(index))
    vectors=vectors_from_staged(client.get_collection(STAGED_COLLECTION,embedding_function=None),new,manifest,metadata,MODEL,DIMENSION,MAX_LENGTH)
    conn=connect_db(db_path)
    try:
        status,saved=publish_transaction(conn,old,new,doc_for(ROOT,path,new,MANAGED_COLLECTION,MODEL),chunks_for(new),vectors,
            record_from_row=record_from_row,metadata=metadata,baseline_collection=COLLECTION,model=MODEL,
            collection_factory=lambda create:managed_collection(create=create),apply=args.apply,backup_factory=lambda:backup(db_path,db_dir))
    finally:conn.close()
    print("BASELINE: 208 active records unchanged")
    if not args.apply:
        print("KNOWLEDGE PREFLIGHT PASS:",status,"; no publication");return
    print("EXTENSION: 148 active records; staged vectors reused")
    print("TEXTBOOK TOTAL: 356 active records")
    print("KNOWLEDGE PUBLISH PASS:",status)
    output=ROOT/"evaluation/results/publication";output.mkdir(parents=True,exist_ok=True)
    f=output/("publish_"+stamp()+".json")
    f.write_text(json.dumps(dict(status=status,document_id=DOC_ID,baseline_count=208,extension_count=148,staging_run=run_id,corpus_digest=manifest["merged_digest"],backup=str(saved) if saved else None),ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("RECEIPT:",f.relative_to(ROOT))
if __name__=="__main__":main()

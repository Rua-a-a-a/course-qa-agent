"""Export only reviewed CH4–6 vectors and manifest; no database, credentials or conversations."""
from __future__ import annotations
import argparse,json,math,os,sys,tempfile
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from scripts.knowledge.publish import (load_inputs,vectors_from_staged,inspect_sql,doc_for,chunks_for,
    verify_managed,STAGED_COLLECTION,BASELINE_HASH,REVIEW_HASH,digest,sha,read_jsonl,require)
TRANSFER_NAME="textbook_extension_vectors.json"
FROZEN="textbook_ch4_6_frozen.jsonl"
BASELINE="textbook_ch1_3.jsonl"
MERGED="textbook_ch1_6.jsonl"


def validate_bundle(source,bundle,model,dimension,max_length):
    old=read_jsonl(source/"chunks"/BASELINE)
    new=read_jsonl(source/"chunks"/FROZEN)
    merged=read_jsonl(source/"chunks"/MERGED)
    require(len(old)==208 and digest(old)==BASELINE_HASH,"Baseline source differs")
    require(len(new)==148 and Counter(r["chapter_no"] for r in new)=={4:43,5:51,6:54},"Extension counts differ")
    require(all(r["rag_ready"] is True and r["review_status"]=="accepted" for r in new),"Extension not accepted")
    require(digest([dict(r,rag_ready=False,review_status="pending_review") for r in new])==REVIEW_HASH,"Reviewed snapshot differs")
    require(merged==old+new and len({r["chunk_id"] for r in merged})==356,"Merged corpus differs")
    manifest=bundle["manifest"]
    require(bundle["format"]==1 and bundle["model"]==model and bundle["dimension"]==dimension
            and bundle["max_length"]==max_length and manifest["merged_digest"]==digest(merged)
            and manifest["frozen_digest"]==digest(new),"Transfer model or corpus digest differs")
    require(bundle["frozen_file_sha256"]==sha((source/"chunks"/FROZEN).read_bytes()),"Frozen file bytes differ")
    assets={a["chunk_id"]:a for a in manifest["assets"]}
    expected={r["chunk_id"]:r for r in merged if r["chunk_type"]=="visual_asset"}
    require(len(assets)==len(manifest["assets"])==len(expected)==111 and set(assets)==set(expected),"Asset coverage differs")
    for cid,r in expected.items():
        rel=Path(r["image_path"])
        require(not rel.is_absolute() and rel.parts[0]=="visual_assets" and ".." not in rel.parts,"Unsafe asset path")
        f=(source/rel).resolve()
        a=assets[cid]
        require(a["image_path"]==r["image_path"] and f.is_relative_to((source/"visual_assets").resolve())
                and f.is_file() and sha(f.read_bytes())==a["sha256"],f"Source asset differs: {cid}")
    vectors=bundle["vectors"]
    require(set(vectors)=={r["chunk_id"] for r in new} and digest(vectors)==bundle["vectors_digest"],"Vector IDs or digest differ")
    for cid,v in vectors.items():
        require(isinstance(v,list) and len(v)==dimension and all(type(x) in (int,float) and math.isfinite(x) for x in v)
                and any(x!=0 for x in v),f"Invalid vector: {cid}")
    return old,new,manifest,vectors


def main():
    p=argparse.ArgumentParser();p.add_argument("--run-id");args=p.parse_args()
    require(os.environ.get("COURSE_QA_DOCKER_SEED")!="1","Export must run on the local host")
    from app.config import COLLECTION,MODEL,DIMENSION,MAX_LENGTH
    from app.corpus import metadata
    from app.managed_index import MANAGED_COLLECTION,managed_collection,record_from_row
    from app.database import connect_db
    import chromadb
    old,new,path,index,run,manifest=load_inputs(ROOT,args.run_id)
    col=chromadb.PersistentClient(path=str(index)).get_collection(STAGED_COLLECTION,embedding_function=None)
    vectors=vectors_from_staged(col,new,manifest,metadata,MODEL,DIMENSION,MAX_LENGTH)
    doc=doc_for(ROOT,path,new,MANAGED_COLLECTION,MODEL)
    chunks=chunks_for(new)
    conn=connect_db()
    try:
        already,_=inspect_sql(conn,old,new,doc,chunks,record_from_row,COLLECTION,MODEL)
        require(already,"Local extension must be published before transfer")
    finally:conn.close()
    verify_managed(managed_collection(),[record_from_row(r) for r in chunks],vectors,metadata)
    bundle=dict(format=1,model=MODEL,dimension=DIMENSION,max_length=MAX_LENGTH,staging_run=run,
                manifest={k:manifest[k] for k in ("merged_digest","frozen_digest","assets")},
                frozen_file_sha256=sha(path.read_bytes()),vectors=vectors,vectors_digest=digest(vectors))
    validate_bundle(ROOT/"data",bundle,MODEL,DIMENSION,MAX_LENGTH)
    dest=ROOT/"data/chunks"/TRANSFER_NAME
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=dest.parent,delete=False) as f:
        tmp=Path(f.name)
        json.dump(bundle,f,ensure_ascii=False,separators=(",",":"),allow_nan=False)
        f.write("\n")
    try:tmp.replace(dest)
    finally:tmp.unlink(missing_ok=True)
    print("TRANSFER READY: 148 vectors; 111 asset hashes; no business data")
    print("SOURCE:",dest.relative_to(ROOT))

if __name__=="__main__":main()

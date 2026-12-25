"""Read-only seed inputs -> additive publication in existing Compose data volume."""
from __future__ import annotations
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from scripts.knowledge.publish import (backup,doc_for,chunks_for,publish_transaction,read_jsonl,require,sha,stamp)
from scripts.knowledge.export_vectors import (validate_bundle,TRANSFER_NAME,FROZEN,BASELINE)


def file_plan(seed,data,old,new,manifest):
    """Check every source and target before copying. Never overwrite an existing file."""
    assets={a["chunk_id"]:a for a in manifest["assets"]}
    pairs=[]
    require(read_jsonl(data/"chunks"/BASELINE)==old,"Container baseline file differs")
    for r in old+new:
        if r["chunk_type"]!="visual_asset":continue
        rel=Path(r["image_path"])
        source=seed/rel
        target=data/rel
        require(target.resolve().is_relative_to((data/"visual_assets").resolve()),"Target escapes visual_assets")
        expected=assets[r["chunk_id"]]["sha256"]
        require(source.is_file() and sha(source.read_bytes())==expected,"Seed image differs")
        if target.exists():
            require(target.is_file() and sha(target.read_bytes())==expected,f"Target image conflicts: {r['chunk_id']}")
        else:
            require(r in new,f"Baseline image missing: {r['chunk_id']}")
            pairs.append((source,target))
    original=seed/"chunks"/FROZEN; target=data/"chunks"/FROZEN
    if target.exists():require(target.is_file() and sha(target.read_bytes())==sha(original.read_bytes()),"Target frozen file conflicts")
    else:pairs.append((original,target))
    return list(dict.fromkeys(pairs))


def synchronize(seed, data, db, *, apply=False, backup_existing=True):
    from scripts.deployment.initialize import _copy_seed_file
    from app.config import COLLECTION,MODEL,DIMENSION,MAX_LENGTH
    from app.database import connect_db
    from app.corpus import metadata
    from app.managed_index import MANAGED_COLLECTION,managed_collection,record_from_row
    from app.baseline_registration import verify_collection
    from app.store import open_index
    bundle=json.loads((seed/"chunks"/TRANSFER_NAME).read_text(encoding="utf-8"))
    old,new,manifest,vectors=validate_bundle(seed,bundle,MODEL,DIMENSION,MAX_LENGTH)
    pairs=file_plan(seed,data,old,new,manifest)
    source=seed/"chunks"/FROZEN
    doc=doc_for(seed,source,new,MANAGED_COLLECTION,MODEL)
    doc["file_path"]="data/chunks/"+FROZEN
    chunks=chunks_for(new)
    # Baseline Chroma remains untouched. Validate it against the original container bytes.
    verify_collection(open_index(),old,sha((data/"chunks"/BASELINE).read_bytes()))
    def run(apply):
        conn=connect_db(db)
        try:
            return publish_transaction(conn,old,new,doc,chunks,vectors,record_from_row=record_from_row,
                metadata=metadata,baseline_collection=COLLECTION,model=MODEL,
                collection_factory=lambda create:managed_collection(create=create),
                apply=apply,backup_factory=lambda:backup(db,data/"chroma") if backup_existing else None)
        finally:conn.close()
    status,_=run(False)
    print("DOCKER PREFLIGHT PASS:",status,"; missing new files:",len(pairs))
    if not apply:return status,manifest
    # Additive file copy; failures do not activate any new chunk.
    for a,b in pairs:_copy_seed_file(a,b)
    require(not file_plan(seed,data,old,new,manifest),"Copy verification failed")
    status,saved=run(True)
    print("DOCKER SYNC PASS:",status)
    print("TEXTBOOK TOTAL: 356 records (208 baseline + 148 extension)")
    return status,manifest

def main():
    p=argparse.ArgumentParser();p.add_argument("--apply",action="store_true");args=p.parse_args()
    from scripts.deployment.initialize import _guard_container,check_initialized
    from app.config import DATA
    from app.database import get_db_path
    _guard_container()
    db=get_db_path()
    require(check_initialized(DATA,db),"Container not initialized")
    status,manifest=synchronize(Path("/seed"),DATA,db,apply=args.apply)
    if not args.apply:return
    output=ROOT/"evaluation/results/deployment";output.mkdir(parents=True,exist_ok=True)
    f=output/("sync_"+stamp()+".json")
    f.write_text(json.dumps(dict(status=status,baseline_count=208,extension_count=148,
        merged_digest=manifest["merged_digest"],),ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("RECEIPT:",f)

if __name__=="__main__":main()

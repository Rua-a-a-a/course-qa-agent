"""Build and evaluate a separate Chroma index; no writes to runtime SQLite or Chroma."""
from __future__ import annotations
import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from statistics import mean
from scripts.knowledge.freeze_corpus import ROOT, require, freeze, read_jsonl, digest, json_bytes, write_new

def scores(ids, gold):
    return {"hit@1":int(bool(set(ids[:1])&gold)),
            "hit@3":int(bool(set(ids[:3])&gold)),
            "hit@5":int(bool(set(ids[:5])&gold)),
            "recall@5":len(set(ids[:5])&gold)/len(gold)}
def average(rows):
    return {k:round(mean(r[k] for r in rows),4) for k in rows[0]}
def evaluate(col, cases, vectors, id_set, *, baseline=False):
    result=[]
    for case,vector in zip(cases,vectors):
        gold=set(case["required_chunk_ids"]); require(gold and gold<=id_set,f"Invalid gold {case['case_id']}")
        args=dict(query_embeddings=[vector], n_results=5,include=["distances"])
        ids=col.query(**args)["ids"][0]
        row=dict(case_id=case["case_id"],query=case["retrieval_query"],gold=sorted(gold),combined_ids=ids,combined=scores(ids,gold))
        if baseline:
            before=col.query(**args,where={"chapter_no":{"$lte":3}})["ids"][0]
            row.update(baseline_only_ids=before,baseline_only=scores(before,gold))
        result.append(row)
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=ROOT)
    root=p.parse_args().root.resolve()
    if root!=ROOT.resolve(): raise ValueError("Index script must run from its own project's scripts directory")
    sys.path.insert(0,str(root))
    from app.config import MODEL,DIMENSION,MAX_LENGTH
    from scripts.knowledge.export_vectors import validate_bundle, TRANSFER_NAME
    bundle = json.loads((root / "data/chunks" / TRANSFER_NAME).read_text(encoding="utf-8"))
    old, new, manifest, _ = validate_bundle(root / "data", bundle, MODEL, DIMENSION, MAX_LENGTH)
    rows = old + new
    manifest_path = root / "evaluation/results/staging/freeze_manifest.json"
    if manifest_path.exists():
        saved = json.loads(manifest_path.read_text(encoding="utf-8"))
        require(all(saved.get(k) == v for k, v in manifest.items()), "Existing freeze manifest differs")
    else:
        write_new(manifest_path, json_bytes(manifest))
    from app.embedding import embed
    from app.corpus import metadata
    import chromadb
    require(MODEL=="BAAI/bge-m3" and DIMENSION==1024 and MAX_LENGTH==1024,"Embedding config differs from baseline")
    old_cases=[x for x in read_jsonl(root/"evaluation/datasets/first_round_eval_v1_1.jsonl") if x["evaluation_role"]=="retrieval"]
    new_cases=read_jsonl(root/"evaluation/datasets/extension_retrieval.jsonl")
    require(len(old_cases)==17 and len(new_cases)==12,"Unexpected eval case count")
    run_id=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"_"+uuid4().hex[:8]
    run_dir=root/"evaluation/results/staging"/run_id
    index_dir=root/"data/chroma_staging"/run_id
    run_dir.mkdir(parents=True,exist_ok=False)
    index_dir.mkdir(parents=True,exist_ok=False)
    cfg=dict(model=MODEL,dimension=DIMENSION,max_length=MAX_LENGTH,corpus_digest=manifest["merged_digest"],ready=False,expected_count=len(rows))
    db=chromadb.PersistentClient(path=str(index_dir))
    col=db.create_collection("software_engineering_ch1_6_staging",embedding_function=None,configuration={"hnsw":{"space":"cosine"}},metadata=cfg)
    def check_vectors(vs,count):
        require(len(vs)==count and all(len(v)==DIMENSION and all(math.isfinite(x) for x in v) and any(x!=0 for x in v) for v in vs),"Invalid embeddings")
    for start in range(0,len(rows),32):
        batch=rows[start:start+32]; vectors=embed([r["text"] for r in batch]);check_vectors(vectors,len(batch))
        col.add(ids=[r["chunk_id"] for r in batch],documents=[r["text"] for r in batch],metadatas=[metadata(r) for r in batch],embeddings=vectors)
        print(f"INDEX BUILD: {min(start+32,len(rows))}/{len(rows)}",flush=True)
    require(col.count()==356,"Index count")
    for start in range(0,len(rows),32):
        batch=rows[start:start+32]; expected={r["chunk_id"]:r for r in batch}
        raw=col.get(ids=list(expected),include=["documents","metadatas","embeddings"])
        require(len(raw["ids"])==len(expected) and set(raw["ids"])==set(expected),"Index ID mismatch")
        check_vectors(raw["embeddings"],len(batch))
        for cid,t,m in zip(raw["ids"],raw["documents"],raw["metadatas"]):
            require(t==expected[cid]["text"] and m==metadata(expected[cid]),f"Index text/metadata mismatch {cid}")
    col.modify(metadata=dict(cfg,ready=True))
    print("ISOLATED INDEX READY: 356 records")
    idx={r["chunk_id"]:r for r in rows}
    asset_results=[]
    for r in rows:
        if r["chunk_type"]!="visual_asset": continue
        found=col.get(where={"asset_no":r["asset_no"]},include=["metadatas"])
        passed=found["ids"]==[r["chunk_id"]] and found["metadatas"][0]==metadata(r)
        asset_results.append(dict(asset_no=r["asset_no"],chunk_id=r["chunk_id"],passed=passed))
    negatives=["图1.99","图6.18","图6.19","图6.99"]
    for number in negatives:
        found=col.get(where={"asset_no":number},include=["metadatas"])
        asset_results.append(dict(asset_no=number,expect_empty=True,passed=not found["ids"]))
    all_cases=old_cases+new_cases
    v=embed([c["retrieval_query"] for c in all_cases]);check_vectors(v,len(all_cases))
    old=evaluate(col,old_cases,v[:len(old_cases)],set(idx),baseline=True)
    new=evaluate(col,new_cases,v[len(old_cases):],set(idx))
    base_avg=average([r["baseline_only"] for r in old]); full_avg=average([r["combined"] for r in old])
    new_avg=average([r["combined"] for r in new])
    lost=[r["case_id"] for r in old if r["baseline_only"]["hit@5"] and not r["combined"]["hit@5"]]
    new_missed=[r["case_id"] for r in new if not r["combined"]["hit@5"]]
    asset_pass=sum(r["passed"] for r in asset_results)
    # A retrieval gate, not Agent answer accuracy or full end-to-end regression.
    passed=not lost and not new_missed and asset_pass==len(asset_results)
    summary=dict(scope="isolated_dense_retrieval_and_exact_metadata_only",index_dir=str(index_dir.relative_to(root)),
        collection=col.name,corpus_digest=digest(rows),total=col.count(),
        old_ch1_3_filter_metrics=base_avg,old_ch1_6_unfiltered_metrics=full_avg,
        new_ch4_6_metrics=new_avg,old_hit5_lost=lost,new_hit5_missed=new_missed,
        asset_pass=asset_pass,asset_total=len(asset_results),gate_pass=passed)
    write_new(run_dir/"summary.json",json_bytes(summary))
    write_new(run_dir/"retrieval_cases.json",json_bytes(old+new))
    write_new(run_dir/"asset_cases.json",json_bytes(asset_results))
    print("OLD HIT@5 (CH1-3 filtered -> CH1-6):",base_avg["hit@5"],"->",full_avg["hit@5"])
    print("NEW HIT@5:",new_avg["hit@5"],"MISSED:",new_missed)
    print("OLD LOST:",lost)
    print(f"ASSET LOOKUP: {asset_pass}/{len(asset_results)}")
    print("REPORT:",run_dir.relative_to(root))
    print("STAGING INDEX GATE "+("PASS" if passed else "FAIL")+": no publication")
    if not passed: raise SystemExit(1)
if __name__=="__main__":main()

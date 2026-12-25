"""Freeze reviewed CH4–6 into an isolated CH1–6 snapshot; never publish."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE_HASH = "24362a605ca5c16e2a0630283ae72731e29f7db78cde6fc174f99a8aa5deecab"
REVIEW_HASH = "8cc345d1dc641235de01929e45e3ec56423e60db99eddf166672c80f176e636f"
CHAPTER_COUNTS = {1:89,2:59,3:60,4:43,5:51,6:54}
PAGE_RANGES = {1:(1,33),2:(35,49),3:(50,73),4:(75,89),5:(91,114),6:(117,140)}
def require(ok, msg):
    if not ok:
        raise ValueError(msg)
def sha(b): return hashlib.sha256(b).hexdigest()
def digest(rows):
    return sha(json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode("utf-8"))
def read_jsonl(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8-sig").splitlines() if l.strip()]
def csv_index(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        rows = list(csv.DictReader(f))
    out = {r["chunk_id"]:r for r in rows}
    require(len(out)==len(rows), f"Duplicate IDs: {path.name}")
    return out
def write_new(path, b):
    # Existing identical outputs are safe; never silently overwrite a different freeze.
    if path.exists():
        require(path.read_bytes()==b, f"Existing output differs: {path}; move it aside before retry")
    else:
        path.parent.mkdir(parents=True,exist_ok=True)
        tmp = path.with_suffix(path.suffix+".tmp")
        with tmp.open("wb") as f: f.write(b)
        tmp.replace(path)
def jsonl_bytes(rows):
    return "".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows).encode("utf-8")
def json_bytes(r):
    return (json.dumps(r,ensure_ascii=False,indent=2)+"\n").encode("utf-8")
def validate_inputs(root):
    data=root/"data"; chunks=data/"chunks"; ocr=data/"ocr/ch4_6"
    old=read_jsonl(chunks/"textbook_ch1_3.jsonl")
    new=read_jsonl(chunks/"textbook_ch4_6_review_round4.jsonl")
    require(len(old)==208 and digest(old)==BASELINE_HASH,
            "Baseline does not match the 208 uploaded records; do NOT replace it blindly")
    require(len(new)==148 and digest(new)==REVIEW_HASH, "Round4 corpus differs from reviewed snapshot")
    ledger=csv_index(ocr/"chapter6_review.csv")
    require(set(ledger)=={r["chunk_id"] for r in new} and len(ledger)==148,"Review ledger coverage")
    images={}
    for n,c in [(2,4),(3,5),(4,6)]:
        batch=csv_index(ocr/f"chapter{c}_ch{c}_images.csv")
        require(set(batch)=={r["chunk_id"] for r in new if r["chapter_no"]==c and r["chunk_type"]=="visual_asset"},"Image manifest coverage")
        images.update(batch)
    require(len(images)==66,"New asset count")
    source=old[0]["source_pdf_sha256"]
    ids=set(); asset_ids=set(); paths=set(); numbers=set()
    asset_snapshot=[]
    for r in old+new:
        cid=r["chunk_id"]; chapter=r["chapter_no"]
        require(cid not in ids and cid.startswith(f"ch{chapter}_"), f"Invalid/duplicate ID {cid}")
        ids.add(cid)
        p=r["printed_pages"]
        require(p and p==sorted(set(p)) and p[0]==r["printed_page_start"] and p[-1]==r["printed_page_end"],f"Page range {cid}")
        # Pre-existing baseline is hash-locked; new pages must match chapter ranges.
        if chapter>=4:
            lo,hi=PAGE_RANGES[chapter]; require(all(lo<=x<=hi for x in p), f"Chapter page {cid}")
        require(r["pdf_file_page_indices"]==[x+16 for x in p],f"PDF mapping {cid}")
        require(r["source_pdf_sha256"]==source and r["text"].strip(),f"Source/text {cid}")
        require(r["content_hash"]==sha(r["text"].encode("utf-8")),f"Content hash {cid}")
        if chapter<=3:
            require(r["rag_ready"] is True and r["review_status"]=="accepted",f"Baseline status {cid}")
        else:
            z=ledger[cid]
            require(r["rag_ready"] is False and r["review_status"]=="pending_review",f"Candidate status {cid}")
            require(z["decision"]=="approved" and z["reviewer"] and z["final_note"] and z["content_hash"]==r["content_hash"] and z["chapter"]==str(chapter) and z["section"]==r["section_id"] and z["printed_pages"]==",".join(map(str,p)),f"Review approval {cid}")
        require(r["chunk_type"] in ("body_text","visual_asset"),f"Chunk type {cid}")
        if r["chunk_type"]=="visual_asset":
            aid, num, rel = r["asset_id"],r["asset_no"],r["image_path"]
            require(aid not in asset_ids and rel not in paths and num not in numbers,f"Duplicate asset {cid}")
            asset_ids.add(aid);paths.add(rel);numbers.add(num)
            f=(data/rel).resolve()
            require(f.is_relative_to(data.resolve()) and f.is_file(),f"Missing/invalid asset: {rel}")
            b=f.read_bytes(); h=sha(b)
            require(b.startswith(b"\x89PNG\r\n\x1a\n"),f"Not PNG: {rel}")
            if chapter>=4:
                require(images[cid]["image_path"]==rel and images[cid]["sha256"]==h,f"Asset checksum {cid}")
            asset_snapshot.append(dict(chunk_id=cid,image_path=rel,sha256=h))
    require(Counter(r["chapter_no"] for r in old+new)==CHAPTER_COUNTS,"Chapter counts")
    require(len(asset_snapshot)==111,"All asset count")
    return old,new,asset_snapshot
def freeze(root):
    old,new,assets=validate_inputs(root)
    frozen=[dict(r,rag_ready=True,review_status="accepted") for r in new]
    for a,b in zip(new,frozen):
        require({k for k in a if a[k]!=b[k]}=={"rag_ready","review_status"},"Unexpected freeze change")
    merged=old+frozen
    require(len(merged)==356 and merged[:208]==old,"Merge integrity")
    chunks=root/"data/chunks"
    output=root/"evaluation/results/staging"
    manifest=dict(schema_version=1,scope="isolated_snapshot_not_published",baseline_records=208,new_records=148,total=356,
        by_chapter=CHAPTER_COUNTS,by_type=dict(Counter(r["chunk_type"] for r in merged)),
        baseline_digest=digest(old),candidate_digest=digest(new),frozen_digest=digest(frozen),merged_digest=digest(merged),
        assets=assets,review_scope="AI source-page semantic review; not verbatim human proofreading")
    write_new(chunks/"textbook_ch4_6_frozen.jsonl",jsonl_bytes(frozen))
    write_new(chunks/"textbook_ch1_6.jsonl",jsonl_bytes(merged))
    manifest_path = output / "freeze_manifest.json"
    if manifest_path.exists():
        saved = json.loads(manifest_path.read_text(encoding="utf-8"))
        require(all(saved.get(k) == manifest[k] for k in ("merged_digest", "frozen_digest", "assets")),
                "Existing freeze manifest differs")
    else:
        write_new(manifest_path, json_bytes(manifest))
    print("BASELINE: 208 records unchanged")
    print("FREEZE: 148 accepted records; 0 pending in frozen copy")
    print("MERGED: 356 records; 245 body; 111 visual assets")
    print("CORPUS FREEZE PASS: isolated snapshot; no publication")
    return merged,manifest
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=ROOT)
    freeze(p.parse_args().root.resolve())

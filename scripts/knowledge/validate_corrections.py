"""Validate the revised candidate only; optionally freeze after explicit review."""
import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def digest(b):
    return hashlib.sha256(b).hexdigest()

def jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]

def csvrows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    p.add_argument("--freeze", action="store_true", help="write separate accepted corpus only after every record is approved")
    args = p.parse_args()
    data = args.root.resolve() / "data"
    chunks = data / "chunks"
    ocr = data / "ocr" / "ch4_6"
    old = jsonl(chunks / "textbook_ch4_6_candidate.jsonl")
    current = jsonl(chunks / "textbook_ch4_6_reviewed_candidate.jsonl")
    old_map = {r["chunk_id"]:r for r in old}
    cur_map = {r["chunk_id"]:r for r in current}
    require(len(old)==len(old_map)==136 and len(current)==len(cur_map)==148, "record counts or duplicate IDs")
    require(old_map.keys() <= cur_map.keys(), "existing IDs removed")
    audit = jsonl(ocr / "initial_review_corrections.jsonl")
    changes = {r["chunk_id"]:r for r in audit}
    require(len(changes)==len(audit)==9, "correction audit count")
    changed = set()
    for cid, old_r in old_map.items():
        new_r = cur_map[cid]
        require({k:v for k,v in old_r.items() if k not in ("text","content_hash")} ==
                {k:v for k,v in new_r.items() if k not in ("text","content_hash")}, cid+": metadata changed")
        if old_r["text"] != new_r["text"]:
            changed.add(cid)
            a = changes[cid]
            require(a["old_hash"]==digest(old_r["text"].encode("utf-8")) and
                    a["new_hash"]==new_r["content_hash"] and a["reason"], cid+": correction audit mismatch")
    require(changed==changes.keys(), "correction coverage")
    review = csvrows(ocr / "initial_review_review.csv")
    review_map = {r["chunk_id"]:r for r in review}
    require(len(review)==len(review_map)==len(current) and review_map.keys()==cur_map.keys(), "review ledger coverage")
    for cid,r in cur_map.items():
        require(r["rag_ready"] is False and r["review_status"]=="pending_review", cid+": candidate must remain unpublished")
        require(digest(r["text"].encode("utf-8"))==r["content_hash"]==review_map[cid]["content_hash"], cid+": stale review or text hash")
        z = review_map[cid]
        require(z["decision"] in ("pending", "approved", "rejected"), cid+": invalid decision")
        require(z["decision"]!="approved" or (z["reviewer"].strip() and z["final_note"].strip()), cid+": approval needs reviewer and note")
    forms = csvrows(ocr / "initial_review_formula_manifest.csv")
    require(len(forms)==12 and len({r["asset_id"] for r in forms})==12, "formula count")
    require({r["chunk_id"] for r in forms}==cur_map.keys()-old_map.keys(), "new row mapping")
    assets = [r["asset_id"] for r in current if r["chunk_type"]=="visual_asset"]
    require(len(assets)==len(set(assets))==66, "duplicate visual asset")
    for a in forms:
        r = cur_map[a["chunk_id"]]
        page = int(a["printed_page"])
        parent=old_map[a["source_parent_chunk_id"]]
        require(r["chapter_no"]==parent["chapter_no"] and r["section_id"]==parent["section_id"] and page in parent["printed_pages"], "formula provenance")
        require(r["asset_type"]=="formula" and r["contains_formula"] is True and r["asset_id"]==a["asset_id"] and
                r["image_path"]==a["image_path"] and r["printed_pages"]==[page] and
                r["pdf_file_page_indices"]==[page+16] and int(a["pdf_file_page"])==page+16, "formula metadata")
        file = (data/a["image_path"]).resolve()
        require(file.is_relative_to(data.resolve()) and file.is_file(), "missing formula image")
        b = file.read_bytes()
        require(b[:8]==b"\x89PNG\r\n\x1a\n" and digest(b)==a["image_sha256"], "formula PNG checksum")
    counts=Counter(r["decision"] for r in review)
    print("CORRECTION AUDIT: PASS (9 revised records; 136 original IDs preserved)")
    print("FORMULA ASSETS: PASS (12 new PNGs)")
    print(f"REVIEW: approved={counts['approved']}; pending={counts['pending']}; rejected={counts['rejected']}")
    if not args.freeze:
        print("REVISED CANDIDATE VALIDATION PASS: 148 chunks; no publication")
        return
    require(counts["approved"]==148, "FREEZE BLOCKED: every record must be reviewed and explicitly approved")
    # This is a separate output, not an index build or knowledge-base publication.
    target=chunks/"textbook_ch4_6.jsonl"
    with target.open("x", encoding="utf-8", newline="\n") as f:
        for r in current:
            f.write(json.dumps(dict(r,rag_ready=True,review_status="accepted"),ensure_ascii=False)+"\n")
    print("FREEZE READY: 148 accepted records; no publication or index update")

if __name__=="__main__":
    main()

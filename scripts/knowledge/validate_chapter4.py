"""Check the incremental CH4 semantic review snapshot; never publish."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from collections import Counter

def require(ok, message):
    if not ok:
        raise ValueError(message)

def sha(b):
    return hashlib.sha256(b).hexdigest()

def jsonl(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8-sig").splitlines() if x.strip()]

def csvrows(p):
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))

def byid(rows):
    result = {x["chunk_id"]: x for x in rows}
    require(len(result) == len(rows), "duplicate chunk_id")
    return result

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    data = p.parse_args().root.resolve() / "data"
    chunks = data / "chunks"
    ocr = data / "ocr" / "ch4_6"
    old = byid(jsonl(chunks / "textbook_ch4_6_reviewed_candidate.jsonl"))
    new = byid(jsonl(chunks / "textbook_ch4_6_review_round2.jsonl"))
    audit = byid(jsonl(ocr / "chapter4_corrections.jsonl"))
    ledger = byid(csvrows(ocr / "chapter4_review.csv"))
    require(len(old) == len(new) == len(ledger) == 148 and old.keys() == new.keys() == ledger.keys(), "record coverage")
    require(len(audit) == 15, "correction count")
    changed = set()
    for cid, r in new.items():
        prev, review = old[cid], ledger[cid]
        require({k:v for k,v in r.items() if k not in ("text","content_hash")} ==
                {k:v for k,v in prev.items() if k not in ("text","content_hash")}, cid+": metadata changed")
        require(sha(r["text"].encode("utf-8")) == r["content_hash"] == review["content_hash"], cid+": hash mismatch")
        require(r["rag_ready"] is False and r["review_status"] == "pending_review", cid+": candidate must remain unpublished")
        require(review["chapter"] == str(r["chapter_no"]) and review["section"] == r["section_id"] and
                review["printed_pages"] == ",".join(map(str,r["printed_pages"])), cid+": ledger provenance")
        decision = "approved" if r["chapter_no"] == 4 else "pending"
        require(review["decision"] == decision, cid+": unexpected review decision")
        require(decision != "approved" or (review["reviewer"] and review["final_note"]), cid+": missing review evidence")
        if r != prev:
            require(r["chapter_no"] == 4, cid+": chapters 5/6 must remain unchanged")
            changed.add(cid)
            a = audit[cid]
            require(a["old_hash"] == sha(prev["text"].encode("utf-8")) == prev["content_hash"] and
                    a["new_hash"] == r["content_hash"] and a["reason"], cid+": audit mismatch")
    require(changed == audit.keys(), "audit coverage mismatch")
    assets = byid(csvrows(ocr / "chapter4_ch4_images.csv"))
    require(assets.keys() == {cid for cid,r in new.items() if r["chapter_no"] == 4 and r["chunk_type"] == "visual_asset"} and len(assets)==24, "CH4 image coverage")
    for cid, a in assets.items():
        require(a["image_path"] == new[cid]["image_path"], cid+": image path")
        path = (data/a["image_path"]).resolve()
        require(path.is_relative_to(data.resolve()) and path.is_file(), cid+": missing image")
        content = path.read_bytes()
        require(content.startswith(b"\x89PNG\r\n\x1a\n") and sha(content)==a["sha256"], cid+": image hash")
    counts = Counter(r["decision"] for r in ledger.values())
    require(counts == {"approved":43,"pending":105}, "review counts")
    print("CH4 SEMANTIC REVIEW: 43 records; 15 corrections; 24 original image checksums")
    print("CH5-6: 105 records pending final review; unchanged")
    print("CHAPTER REVIEW ROUND 2 VALIDATION PASS: 148 candidates; freeze not ready; no publication")

if __name__ == "__main__":
    main()

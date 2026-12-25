"""Verify the isolated CH6 review patch, without publishing."""
import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def sha(b):
    return hashlib.sha256(b).hexdigest()

def indexed(rows):
    d = {r["chunk_id"]: r for r in rows}
    require(len(d) == len(rows), "duplicate record")
    return d

def jsonl(path):
    return indexed([json.loads(x) for x in path.read_text(encoding="utf-8-sig").splitlines() if x.strip()])

def csvrows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return indexed(list(csv.DictReader(f)))

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    data = p.parse_args().root.resolve() / "data"
    chunks = data / "chunks"
    ocr = data / "ocr" / "ch4_6"
    old = jsonl(chunks / "textbook_ch4_6_review_round3.jsonl")
    new = jsonl(chunks / "textbook_ch4_6_review_round4.jsonl")
    old_ledger = csvrows(ocr / "chapter5_review.csv")
    ledger = csvrows(ocr / "chapter6_review.csv")
    audit = jsonl(ocr / "chapter6_corrections.jsonl")
    require(len(old) == len(new) == len(old_ledger) == len(ledger) == 148, "record counts")
    require(old.keys() == new.keys() == old_ledger.keys() == ledger.keys(), "record IDs")
    require(len(audit) == 41, "correction count")
    changed = set()
    for cid, r in new.items():
        prior = old[cid]
        z = ledger[cid]
        require(r["content_hash"] == sha(r["text"].encode("utf-8")) == z["content_hash"], cid+": hash")
        require(r["rag_ready"] is False and r["review_status"] == "pending_review", cid+": publication")
        require(z["chapter"] == str(r["chapter_no"]) and z["section"] == r["section_id"]
                and z["printed_pages"] == ",".join(map(str,r["printed_pages"])), cid+": ledger metadata")
        if r["chapter_no"] != 6:
            require(r == prior and z == old_ledger[cid], cid+": CH4/5 changed")
        else:
            require(z["decision"] == "approved" and z["reviewer"] and z["final_note"], cid+": review")
        if r != prior:
            changed.add(cid)
            a = audit[cid]
            fields = {k for k in r if r[k] != prior[k]}
            require(r.keys() == prior.keys(), cid+": schema changed")
            permitted = {"text", "content_hash"}
            require(fields <= permitted and fields == set(a["changed_fields"]), cid+": changed fields")
            require(a["old_hash"] == prior["content_hash"] == sha(prior["text"].encode("utf-8"))
                    and a["new_hash"] == r["content_hash"] and a["reason"]
                    and a["old_section"] == prior["section_id"] and a["new_section"] == r["section_id"], cid+": audit")
    require(changed == audit.keys(), "audit coverage")
    imgs = csvrows(ocr / "chapter6_ch6_images.csv")
    require(imgs.keys() == {cid for cid,r in new.items() if r["chapter_no"] == 6 and r["chunk_type"] == "visual_asset"}
            and len(imgs) == 21, "image coverage")
    for cid, a in imgs.items():
        require(a["image_path"] == new[cid]["image_path"], cid+": image path")
        path = (data / a["image_path"]).resolve()
        require(path.is_relative_to(data.resolve()) and path.is_file(), cid+": missing image")
        b = path.read_bytes()
        require(b.startswith(b"\x89PNG\r\n\x1a\n") and sha(b) == a["sha256"], cid+": image hash")
    counts = Counter(z["decision"] for z in ledger.values())
    require(counts == {"approved":148}, "review counts")
    c6 = [r for r in new.values() if r["chapter_no"] == 6]
    require(Counter(r["chunk_type"] for r in c6) == {"body_text":33,"visual_asset":21}, "CH6 counts")
    require(Counter(r["asset_type"] for r in c6 if r["chunk_type"] == "visual_asset") == {"figure":17,"table":1,"formula":3}, "CH6 asset types")
    require({r["asset_no"] for r in c6 if r.get("asset_type") == "figure"} == {f"图6.{i}" for i in range(1,18)}, "CH6 figure numbers")
    require(Counter(r["chapter_no"] for r in new.values()) == {4:43,5:51,6:54}, "chapter counts")
    print("CH6 SEMANTIC REVIEW: 54 records; 41 changed records; 21 original image checksums")
    print("CH4/CH5: 94 previous records and review decisions unchanged")
    print("REVIEW TOTAL: 148 approved; 0 pending; 148 candidates")
    print("CHAPTER REVIEW ROUND 4 VALIDATION PASS: no freeze or publication")

if __name__ == "__main__":
    main()

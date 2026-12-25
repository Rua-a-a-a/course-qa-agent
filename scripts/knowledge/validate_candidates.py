"""Read-only candidate validation; does not import app, build index or call model."""
import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

def require(condition, message):
    if not condition:
        raise ValueError(message)

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--baseline", type=Path, help="Optional explicit baseline corpus path")
    args = parser.parse_args()
    root = args.root.resolve()
    data = root / "data"
    ocr = data / "ocr" / "ch4_6"
    rows = read_jsonl(data / "chunks" / "textbook_ch4_6_candidate.jsonl")
    baseline = args.baseline or data / "chunks" / "textbook_ch1_3.jsonl"
    base = read_jsonl(baseline)
    require(len(base) == 208, "Baseline must have 208 records; stop on unexpected version")
    require(hashlib.sha256(json.dumps(base,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest() == "24362a605ca5c16e2a0630283ae72731e29f7db78cde6fc174f99a8aa5deecab",
            "Baseline record content differs; confirm baseline version before merging")
    seen = {r["chunk_id"] for r in base}
    known_assets = {r.get("asset_id") for r in base}
    ids = {}
    required = set(base[0]) - {"cross_page_continuation"}
    ranges = {4: range(75, 90), 5: range(91, 116), 6: range(117, 144)}
    for r in rows:
        require(required <= r.keys(), "Missing required fields")
        cid = r["chunk_id"]
        require(cid not in seen, "Duplicate chunk_id: " + cid)
        seen.add(cid)
        ids[cid] = r
        c = r["chapter_no"]
        p = r["printed_pages"]
        require(c in ranges and p and sorted(set(p)) == p and all(x in ranges[c] for x in p), cid + ": pages")
        require(r["printed_page_start"] == p[0] and r["printed_page_end"] == p[-1]
                and r["pdf_file_page_indices"] == [x + 16 for x in p]
                and r["source_page_ids"] == [f"ch{c}_p{x:02d}" for x in p], cid + ": page metadata")
        require(r["section_id"].split(".")[0] == str(c), cid + ": section")
        require(r["rag_ready"] is False and r["review_status"] == "pending_review", cid + ": unsafe status")
        require(r["text"].strip() and hashlib.sha256(r["text"].encode()).hexdigest() == r["content_hash"], cid + ": text hash")
        require(all(r[k] == base[0][k] for k in ("source_title","source_author","source_file","source_pdf_sha256")), cid + ": source")
        if r["chunk_type"] == "body_text":
            require(r["cross_page_continuation"] == (len(p)>1), cid + ": continuation")
        else:
            require(r["chunk_type"] == "visual_asset" and r["asset_id"] not in known_assets, cid + ": asset")
            known_assets.add(r["asset_id"])
    with (ocr / "candidate_asset_manifest.csv").open(encoding="utf-8-sig", newline="") as f:
        manifest = list(csv.DictReader(f))
    visual = {r["asset_id"]: r for r in rows if r["chunk_type"] == "visual_asset"}
    unique = {r["asset_no"] for r in manifest}
    expect = {f"图{c}.{n}" for c,last in ((4,15),(5,20),(6,19)) for n in range(1,last+1)} | {"表4.1","表6.1"}
    require(len(manifest)==len(unique)==56 and unique==expect, "Numbered asset coverage mismatch")
    for a in manifest:
        img = (data / a["image_path"]).resolve()
        require(img.is_relative_to(data.resolve()) and img.is_file(), "Missing asset " + a["image_path"])
        require(sha(img) == a["image_sha256"] and img.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", "Image integrity " + a["asset_id"])
        if a["included_in_candidate"] == "True":
            r = visual[a["asset_id"]]
            require(r["asset_no"] == a["asset_no"] and r["section_id"] == a["section_id"] and r["image_path"] == a["image_path"] and r["printed_pages"] == [int(a["printed_page"])], "Asset mapping " + a["asset_id"])
        else:
            require(a["asset_no"] in ("图6.18","图6.19") and a["asset_id"] not in visual, "Exercise leaked")
    prov = read_jsonl(ocr / "candidate_chunk_provenance.jsonl")
    source = ocr / "textbook_section_segments_candidate.jsonl"
    reconstructed = defaultdict(list)
    for p in prov:
        r = ids[p["chunk_id"]]
        start,end = p["chunk_text_start"],p["chunk_text_end"]
        require(r["chunk_type"]=="body_text" and 0 <= start < end <= len(r["text"]), "Invalid provenance")
        reconstructed[p["source_segment_line"]].append((p["part"],r["text"][start:end]))
    require({p["chunk_id"] for p in prov} == {r["chunk_id"] for r in rows if r["chunk_type"]=="body_text"}, "Missing body provenance")
    if source.is_file():
        segs = read_jsonl(source)
        require(all("".join(t for _,t in sorted(reconstructed[i])) == s["text"] for i,s in enumerate(segs,1) if s["kind"]!="exercise" and s["text"].strip()), "Source text reconstruction mismatch")
        print("OCR source reconstruction: PASS")
    else:
        print("OCR source reconstruction: SKIP (OCR source segments not present)")
    counts = Counter((r["chapter_no"],r["chunk_type"]) for r in rows)
    require(len(rows)==136 and len(visual)==54 and sum(r["chunk_type"]=="body_text" for r in rows)==82, "Candidate counts changed")
    require(len(read_jsonl(ocr / "candidate_exercise_segments_excluded.jsonl"))==7, "Exercise segment count")
    print("BASELINE: 208 records; unchanged record content SHA-256")
    for c in (4,5,6):
        print(f"CH{c}: body={counts[c,'body_text']}; visual={counts[c,'visual_asset']}")
    print("NUMBERED ASSETS: 56 PNGs (54 candidate + 2 exercise-only)")
    print("CANDIDATE VALIDATION PASS: 136 chunks; no publication")

if __name__ == "__main__":
    main()

import json
import hashlib
from collections import Counter
from pathlib import Path
from .config import CORPUS, DATA

REQUIRED = {"chunk_id", "chunk_type", "chapter_no", "chapter_title", "section_id",
            "section_title", "printed_page_start", "printed_page_end", "printed_pages",
            "pdf_file_page_indices", "text", "source_title", "source_author", "source_file",
            "source_pdf_sha256", "content_hash", "source_page_ids", "contains_formula",
            "rag_ready", "review_status"}

def load_corpus(path=CORPUS, asset_root=DATA):
    records, seen = [], set()
    for number, line in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        r = json.loads(line)
        def require(condition, message):
            if not condition:
                raise ValueError(f"JSONL line {number}: {message}")
        require(REQUIRED <= r.keys(), f"missing fields: {REQUIRED - r.keys()}")
        require(r["rag_ready"] is True and r["review_status"] == "accepted", "record is not accepted")
        require(isinstance(r["chunk_id"], str) and r["chunk_id"] and r["chunk_id"] not in seen, "invalid/duplicate chunk_id")
        require(isinstance(r["text"], str) and bool(r["text"].strip()), "empty text")
        require(r["chapter_no"] in (1, 2, 3), "chapter outside current corpus")
        pages = r["printed_pages"]
        require(isinstance(pages, list) and bool(pages) and all(type(p) is int for p in pages), "invalid printed_pages")
        require(pages == sorted(set(pages)) and pages[0] == r["printed_page_start"] and pages[-1] == r["printed_page_end"], "page range mismatch")
        require(all(1 <= p <= 74 and p not in (34, 74) for p in pages), "invalid/blank printed page")
        require(r["pdf_file_page_indices"] == [p+16 for p in pages], "PDF page mapping mismatch")
        require(r["chunk_type"] in ("body_text", "visual_asset"), "unknown chunk_type")
        if r["chunk_type"] == "visual_asset":
            require(all(r.get(k) for k in ("asset_id", "asset_type", "asset_no", "image_path")), "missing visual metadata")
            base = Path(asset_root).resolve()
            asset = (base / r["image_path"]).resolve()
            require(asset.is_relative_to(base) and asset.is_file(), "missing or invalid visual asset")
        seen.add(r["chunk_id"])
        records.append(r)
    if not records:
        raise ValueError("No accepted records")
    return records

def corpus_hash(path=CORPUS):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def statistics(records):
    return {"total": len(records), "by_type": dict(Counter(r["chunk_type"] for r in records)),
            "by_chapter": dict(Counter(r["chapter_no"] for r in records))}

def metadata(record):
    # Chroma scalar metadata; keep lists losslessly as JSON strings.
    result = {}
    for k,v in record.items():
        if k == "text":
            continue
        if isinstance(v, (list, dict)):
            result[k] = json.dumps(v, ensure_ascii=False)
        elif isinstance(v, (str, bool, int, float)):
            result[k] = v
    return result

def restore_metadata(meta):
    result = dict(meta)
    for k in ("printed_pages", "pdf_file_page_indices", "source_page_ids"):
        if k in result:
            result[k] = json.loads(result[k])
    return result

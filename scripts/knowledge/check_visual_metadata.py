"""Read-only verification of the visual errata; no LLM calls."""
from app.api.document_repository import list_document_chunks
from app.baseline_registration import BASELINE_ID
from app.corpus import load_corpus
from app.managed_index import active_records
from app.store import asset_numbers, knowledge_base_search

# Independently reviewed expected section metadata, keyed by frozen chunk ID.
EXPECTED_SECTIONS = {'ch1_p04-04_visual_asset_0011': ('1.1.2', '产生软件危机的原因'),
 'ch1_p16-16_visual_asset_0043': ('1.4.1', '瀑布模型'),
 'ch1_p17-17_visual_asset_0046': ('1.4.2', '快速原型模型'),
 'ch1_p19-19_visual_asset_0052': ('1.4.3', '增量模型'),
 'ch1_p21-21_visual_asset_0056': ('1.4.4', '螺旋模型'),
 'ch1_p22-22_visual_asset_0059': ('1.4.5', '喷泉模型'),
 'ch2_p39-39_visual_asset_0100': ('2.3.1', '符号'),
 'ch2_p39-39_visual_asset_0101': ('2.3.1', '符号'),
 'ch2_p40-40_visual_asset_0105': ('2.3.2', '例子'),
 'ch2_p41-41_visual_asset_0107': ('2.4.1', '符号'),
 'ch2_p43-43_visual_asset_0111': ('2.4.2', '例子'),
 'ch2_p43-43_visual_asset_0112': ('2.4.2', '例子'),
 'ch2_p44-44_visual_asset_0115': ('2.4.2', '例子'),
 'ch2_p44-44_visual_asset_0116': ('2.4.2', '例子'),
 'ch2_p48-48_visual_asset_0129': ('2.5.2', '定义数据的方法')}


def verify(output=print):
    records = [r for r in load_corpus() if r["chunk_type"] == "visual_asset"]
    if len(records) != 45 or not set(EXPECTED_SECTIONS) <= {r["chunk_id"] for r in records}:
        raise RuntimeError("Unexpected frozen visual corpus")
    raw = {r["chunk_id"]: r for r in active_records()
           if r.get("doc_id") == BASELINE_ID and r.get("chunk_type") == "visual_asset"}
    if len(raw) != 45:
        raise RuntimeError("Expected 45 active baseline visual records")
    page = list_document_chunks(BASELINE_ID, limit=500, offset=0)
    if page is None or page["total"] != 208:
        raise RuntimeError("Expected 208 registered baseline chunks")
    admin = {r["id"]: r for r in page["items"] if r["chunk_type"] == "visual_asset"}
    if len(admin) != 45:
        raise RuntimeError("Expected 45 admin visual records")

    def check(row, original, expected):
        cid = original["chunk_id"]
        if (row["section_id"], row["section_title"]) != expected:
            raise RuntimeError(f"{cid}: unexpected section {row['section_id']} {row['section_title']}")
        for field in ("content_hash", "printed_pages", "asset_no"):
            if row[field] != original[field]:
                raise RuntimeError(f"{cid}: unexpected {field}")

    for r in records:
        cid = r["chunk_id"]
        old = (r["section_id"], r["section_title"])
        expected = EXPECTED_SECTIONS.get(cid, old)
        check(raw[cid], r, old)
        check(admin[cid], r, expected)
    output("Admin/immutable baseline metadata: 45/45 PASS")

    checked = 0
    for r in records:
        cid = r["chunk_id"]
        if cid not in EXPECTED_SECTIONS or not asset_numbers(r["asset_no"]):
            continue
        hits = knowledge_base_search(r["asset_no"], top_k=50, chunk_type="visual_asset")
        hit = next((h for h in hits if h["chunk_id"] == cid and h.get("doc_id") == BASELINE_ID), None)
        if hit is None or hit.get("retrieval_method") != "exact_asset_no":
            raise RuntimeError(f"{cid}: missing exact baseline asset")
        check(hit, r, EXPECTED_SECTIONS[cid])
        if hit.get("image_path") != r.get("image_path"):
            raise RuntimeError(f"{cid}: changed image path")
        output(f"{r['asset_no']}: {hit['section_id']} {hit['section_title']} / {hit['printed_pages']} PASS")
        checked += 1
    if checked != 14:
        raise RuntimeError(f"Expected 14 numbered corrections, got {checked}")
    output("Exact numbered retrieval: 14/14 PASS")
    output("Unnumbered dictionary asset: metadata/admin verified; no embedding or LLM called.")
    output("Visual metadata errata verification: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(verify())

"""real baseline metadata, mocked vectors, no calls to LLM."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import database, managed_index, store
from app.agent.citations import EvidenceCatalog
from app.api.document_repository import list_document_chunks
from app.baseline_registration import BASELINE_ID, _chunk_row
from app.config import COLLECTION, MODEL
from app.corpus import load_corpus, metadata
from app.metadata_errata import apply_metadata_errata
from scripts.evaluation.evaluate_agent import load_cases, main, select_cases
from scripts.knowledge.check_visual_metadata import EXPECTED_SECTIONS, verify
from test_managed_index import FakeCollection, make_db, fake_embed


class MetadataErratumTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = load_corpus()
        cls.raw = {**next(r for r in cls.records if r.get("asset_no") == "图1.8"),
                   "doc_id": BASELINE_ID}

    def test_exact_correction_only(self):
        before = copy.deepcopy(self.raw)
        after = apply_metadata_errata(self.raw)
        self.assertEqual(after, {**before, "section_id": "1.4.4", "section_title": "螺旋模型"})
        self.assertEqual(self.raw, before)
        self.assertEqual(apply_metadata_errata(after), after)

    def test_unmatched_records_unchanged(self):
        for key in ("chunk_id", "doc_id", "content_hash", "source_pdf_sha256",
                    "section_title", "section_id", "asset_no", "chunk_type",
                    "printed_page_start", "printed_page_end", "printed_pages"):
            with self.subTest(key=key):
                changed = {**self.raw, key: None}
                self.assertEqual(apply_metadata_errata(changed), changed)
        for row in self.records:
            if row["chunk_id"] not in EXPECTED_SECTIONS:
                row = {**row, "doc_id": BASELINE_ID}
                self.assertEqual(apply_metadata_errata(row), row)

    def test_all_208_records_exact_correction_and_preservation(self):
        changed = 0
        for raw in self.records:
            row = {**raw, "doc_id": BASELINE_ID}
            before = copy.deepcopy(row)
            expected = EXPECTED_SECTIONS.get(row["chunk_id"])
            after = apply_metadata_errata(row)
            if expected:
                changed += 1
                self.assertEqual(after, {**before, "section_id": expected[0],
                                         "section_title": expected[1]})
                for field in ("source_pdf_sha256", "content_hash", "doc_id", "chunk_type",
                              "section_id", "section_title", "asset_no",
                              "printed_page_start", "printed_page_end", "printed_pages"):
                    with self.subTest(asset=row["asset_no"], field=field):
                        altered = {**row, field: None}
                        self.assertEqual(apply_metadata_errata(altered), altered)
            else:
                self.assertEqual(after, before)
            self.assertEqual(row, before)
            self.assertEqual(apply_metadata_errata(after), after)
        self.assertEqual(changed, 15)

    def test_live_check_against_mocked_full_baseline(self):
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "test.db"
            make_db(db)
            with patch.object(database, "get_db_path", return_value=db):
                conn = database.connect_db()
                try:
                    conn.execute("""INSERT INTO documents
                        (id,filename,file_type,file_path,status,is_current,review_status,
                        processing_status,published_at,index_collection,index_model,source_kind)
                        VALUES (?,?, 'txt','fixture','active',1,'accepted','indexed',
                        CURRENT_TIMESTAMP,?,?,'curated_jsonl')""",
                        (BASELINE_ID, "test", COLLECTION, MODEL))
                    for idx, r in enumerate(self.records):
                        row = _chunk_row(r, idx)
                        conn.execute("INSERT INTO chunks (" + ",".join(row) + ") VALUES (" +
                                     ",".join("?" for _ in row) + ")", list(row.values()))
                    conn.commit()
                finally:
                    conn.close()
                base = FakeCollection()
                base.upsert([r["chunk_id"] for r in self.records], [r["text"] for r in self.records],
                            [metadata(r) for r in self.records], fake_embed([r["text"] for r in self.records]))
                messages = []
                with patch.object(store, "open_index", return_value=base), \
                     patch("app.embedding.embed", side_effect=AssertionError("unexpected embedding")):
                    self.assertEqual(verify(output=messages.append), 0)
                self.assertIn("Admin/immutable baseline metadata: 45/45 PASS", messages)
                self.assertIn("Exact numbered retrieval: 14/14 PASS", messages)

    def test_search_admin_and_citation_share_correction_without_raw_write(self):
        r = self.raw
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "test.db"
            make_db(db)
            with patch.object(database, "get_db_path", return_value=db):
                conn = database.connect_db()
                try:
                    conn.execute("""INSERT INTO documents
                        (id,filename,file_type,file_path,status,is_current,review_status,
                        processing_status,published_at,index_collection,index_model,source_kind)
                        VALUES (?,?, 'txt','fixture','active',1,'accepted','indexed',
                        CURRENT_TIMESTAMP,?,?,'curated_jsonl')""",
                        (BASELINE_ID, "test", COLLECTION, MODEL))
                    row = _chunk_row(r, 0)
                    conn.execute("INSERT INTO chunks (" + ",".join(row) + ") VALUES (" +
                                 ",".join("?" for _ in row) + ")", list(row.values()))
                    conn.commit()
                finally:
                    conn.close()
                base = FakeCollection()
                # Chroma intentionally retains original frozen metadata.
                base.upsert([r["chunk_id"]], [r["text"]], [metadata(r)], fake_embed([r["text"]]))
                with patch.object(store, "open_index", return_value=base), \
                     patch("app.embedding.embed", side_effect=fake_embed):
                    exact = store.knowledge_base_search("图1.8")[0]
                    dense = store.knowledge_base_search("螺旋模型", comparison_expansion=False)[0]
                for hit in (exact, dense):
                    self.assertEqual(hit["section_id"], "1.4.4")
                    self.assertEqual(hit["section_title"], "螺旋模型")
                    self.assertEqual(hit["printed_pages"], [21])
                    self.assertEqual(hit["image_path"], r["image_path"])
                    self.assertEqual(hit["content_hash"], r["content_hash"])
                self.assertEqual(exact["retrieval_method"], "exact_asset_no")
                self.assertEqual(managed_index.active_records()[0]["section_id"], "1.4.5")
                self.assertEqual(base.rows[r["chunk_id"]][1]["section_id"], "1.4.5")
                admin = list_document_chunks(BASELINE_ID)["items"][0]
                self.assertEqual(admin["section_title"], "螺旋模型")
                self.assertNotIn("source_pdf_sha256", admin)
                evidence = EvidenceCatalog()
                result = evidence.annotate_tool_result({"ok": True, "data": {"hits": [exact]}})
                self.assertEqual(result["data"]["hits"][0]["evidence_id"], "E1")
                citation = evidence.finalize("完整螺旋模型【E1】").citations[0]
                self.assertEqual(citation["section_id"], "1.4.4")
                self.assertEqual(citation["printed_pages"], [21])


class TargetedEvaluationTests(unittest.TestCase):
    def test_selection_order_and_followup_dependencies(self):
        cases, _ = load_cases()
        picked = select_cases(cases, ["Q17", "Q02", "q16", "Q02", "Q14", "Q07"])
        self.assertEqual([c["case_id"] for c in picked],
                         ["Q02", "Q07", "Q10", "Q13", "Q14", "Q16", "Q17"])
        with self.assertRaises(ValueError):
            select_cases(cases, ["Q99"])

    def test_dry_run_never_calls_api_and_subset_requires_output_dir(self):
        messages = []
        def forbidden():
            self.fail("must not instantiate model")
        self.assertEqual(main(["--cases", "Q16", "Q17", "--dry-run"],
                              conversation_factory=forbidden, output=messages.append), 0)
        self.assertIn("本次题数：4", messages)
        self.assertEqual(main(["--cases", "Q16", "--yes"],
                              conversation_factory=forbidden, output=messages.append), 2)


if __name__ == "__main__":
    unittest.main()

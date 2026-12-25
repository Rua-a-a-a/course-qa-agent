import sys
import types
import unittest
from unittest.mock import patch
from app.corpus import load_corpus, metadata
from app.store import expand_context_hits, legacy_knowledge_base_search as knowledge_base_search


class ContextExpansionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = load_corpus()
        cls.by_id = {r["chunk_id"]: r for r in cls.records}

    def seed(self, chunk_id):
        row = dict(self.by_id[chunk_id])
        row.update(similarity=0.8, cosine_distance=0.2, retrieval_method="dense")
        return row

    def ids(self, hits):
        return [h["chunk_id"] for h in hits]

    def test_expands_two_neighbors_within_same_section(self):
        hits = expand_context_hits([self.seed("ch1_p01-02_body_text_0002")], window=2)
        ids = self.ids(hits)
        self.assertEqual(ids[0], "ch1_p01-02_body_text_0002")
        self.assertIn("ch1_p02-02_body_text_0003", ids)
        self.assertIn("ch1_p02-02_body_text_0004", ids)
        self.assertNotIn("ch1_p03-03_body_text_0005", ids)
        self.assertNotIn("ch1_p01-01_body_text_0001", ids)
        context = next(h for h in hits if h["chunk_id"] == "ch1_p02-02_body_text_0003")
        self.assertTrue(context["is_context_expansion"])
        self.assertEqual(context["retrieval_method"], "adjacent_context")
        self.assertEqual(context["context_source_chunk_ids"], ["ch1_p01-02_body_text_0002"])

    def test_window_one_adds_only_nearest_neighbor(self):
        hits = expand_context_hits([self.seed("ch1_p01-02_body_text_0002")], window=1)
        ids = self.ids(hits)
        self.assertIn("ch1_p02-02_body_text_0003", ids)
        self.assertNotIn("ch1_p02-02_body_text_0004", ids)

    def test_never_expands_across_section_boundary(self):
        hits = expand_context_hits([self.seed("ch1_p07-07_body_text_0018")], window=2)
        ids = self.ids(hits)
        self.assertIn("ch1_p07-08_body_text_0019", ids)
        self.assertIn("ch1_p08-08_body_text_0020", ids)
        self.assertNotIn("ch1_p09-09_body_text_0022", ids)
        self.assertNotIn("ch1_p09-09_body_text_0023", ids)

    def test_visual_asset_is_not_expanded(self):
        hits = expand_context_hits([self.seed("ch2_p41-41_visual_asset_0107")], window=2)
        self.assertEqual(self.ids(hits), ["ch2_p41-41_visual_asset_0107"])

    def test_dense_seeds_are_not_duplicated_and_context_sources_merge(self):
        hits = expand_context_hits([
            self.seed("ch1_p01-02_body_text_0002"),
            self.seed("ch1_p02-02_body_text_0003"),
        ], window=2)
        ids = self.ids(hits)
        self.assertEqual(len(ids), len(set(ids)))
        seed3 = next(h for h in hits if h["chunk_id"] == "ch1_p02-02_body_text_0003")
        self.assertFalse(seed3["is_context_expansion"])
        context4 = next(h for h in hits if h["chunk_id"] == "ch1_p02-02_body_text_0004")
        self.assertEqual(set(context4["context_source_chunk_ids"]), {
            "ch1_p01-02_body_text_0002", "ch1_p02-02_body_text_0003"
        })

    def test_knowledge_base_search_expands_by_default_and_can_disable_it(self):
        record = self.by_id["ch1_p01-02_body_text_0002"]

        class OneHitCollection:
            def count(self):
                return len(self.records)

            def __init__(self, records):
                self.records = records

            def query(self, **kwargs):
                return {
                    "ids": [[record["chunk_id"]]],
                    "documents": [[record["text"]]],
                    "metadatas": [[metadata(record)]],
                    "distances": [[0.2]],
                }

        fake_embedding = types.ModuleType("app.embedding")
        fake_embedding.embed = lambda texts: [[0.0] * 1024 for _ in texts]
        collection = OneHitCollection(self.records)
        with patch("app.store.open_index", return_value=collection), patch.dict(sys.modules, {"app.embedding": fake_embedding}):
            expanded = knowledge_base_search("软件危机有哪些表现？", top_k=5)
            dense_only = knowledge_base_search("软件危机有哪些表现？", top_k=5, expand_context=False)

        self.assertIn("ch1_p02-02_body_text_0003", self.ids(expanded))
        self.assertIn("ch1_p02-02_body_text_0004", self.ids(expanded))
        self.assertEqual(self.ids(dense_only), ["ch1_p01-02_body_text_0002"])

    def test_zero_window_preserves_original_hits(self):
        seed = self.seed("ch1_p01-02_body_text_0002")
        hits = expand_context_hits([seed], window=0)
        self.assertEqual(hits, [seed])


if __name__ == "__main__":
    unittest.main()

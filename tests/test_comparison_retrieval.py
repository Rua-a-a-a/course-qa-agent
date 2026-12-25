import sys
import types
import unittest
from unittest.mock import patch

from app.corpus import load_corpus, metadata
from app.store import comparison_terms, expand_context_hits, legacy_knowledge_base_search as knowledge_base_search


class ComparisonFakeCollection:
    """Minimal Chroma-compatible fake; routes each side-query to known corpus chunks."""
    def __init__(self, records):
        self.records = records
        self.by_id = {r["chunk_id"]: r for r in records}

    def count(self):
        return len(self.records)

    def get(self, where=None, include=None):
        def matches(row, condition):
            if not condition:
                return True
            if "$and" in condition:
                return all(matches(row, item) for item in condition["$and"])
            key, expected = next(iter(condition.items()))
            if isinstance(expected, dict) and "$in" in expected:
                return row.get(key) in expected["$in"]
            return row.get(key) == expected

        rows = [r for r in self.records if matches(r, where)]
        return {"ids": [r["chunk_id"] for r in rows]}

    def query(self, **kwargs):
        vector = kwargs["query_embeddings"][0]
        marker = round(float(vector[0]))
        if marker == 0:       # Original full comparison query
            ids = ["ch1_p15-15_body_text_0037"]
        elif marker == 1:     # Waterfall-model side query
            ids = ["ch1_p15-15_body_text_0037"]
        elif marker == 2:     # Rapid-prototyping side query
            ids = ["ch1_p16-17_body_text_0042", "ch1_p17-17_body_text_0044"]
        else:
            ids = []
        ids = ids[:kwargs["n_results"]]
        rows = [self.by_id[cid] for cid in ids]
        return {
            "ids": [[r["chunk_id"] for r in rows]],
            "documents": [[r["text"] for r in rows]],
            "metadatas": [[metadata(r) for r in rows]],
            "distances": [[0.1 + i * 0.01 for i, _ in enumerate(rows)]],
        }


class ComparisonRetrievalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = load_corpus()

    def test_extracts_comparison_subjects(self):
        self.assertEqual(
            comparison_terms("瀑布模型与快速原型模型的主要区别是什么？"),
            ["瀑布模型", "快速原型模型"],
        )
        self.assertEqual(
            comparison_terms("比较瀑布模型和快速原型模型的区别"),
            ["瀑布模型", "快速原型模型"],
        )
        self.assertEqual(
            comparison_terms("结构化方法相比面向对象方法有什么差异？"),
            ["结构化方法", "面向对象方法"],
        )

    def test_ordinary_conjunction_does_not_trigger_comparison(self):
        self.assertIsNone(comparison_terms("软件开发与维护的方法有哪些？"))
        self.assertIsNone(comparison_terms("软件危机有哪些表现？"))

    def test_q06_side_retrieval_recovers_both_model_sections(self):
        collection = ComparisonFakeCollection(self.records)
        embedding_module = types.ModuleType("app.embedding")

        def fake_embed(texts):
            vectors = []
            for text in texts:
                if text == "瀑布模型与快速原型模型的主要区别是什么？":
                    marker = 0
                elif text.startswith("瀑布模型"):
                    marker = 1
                elif text.startswith("快速原型模型"):
                    marker = 2
                else:
                    marker = 9
                vectors.append([float(marker)] * 1024)
            return vectors

        embedding_module.embed = fake_embed
        with patch("app.store.open_index", return_value=collection), patch.dict(
            sys.modules, {"app.embedding": embedding_module}
        ):
            hits = knowledge_base_search(
                "瀑布模型与快速原型模型的主要区别是什么？",
                top_k=5,
                expand_context=False,
                comparison_expansion=True,
                comparison_top_k=3,
            )

        by_id = {hit["chunk_id"]: hit for hit in hits}
        required = {
            "ch1_p15-15_body_text_0037",
            "ch1_p16-17_body_text_0042",
            "ch1_p17-17_body_text_0044",
        }
        self.assertTrue(required.issubset(by_id))
        self.assertEqual(by_id["ch1_p15-15_body_text_0037"]["retrieval_method"], "dense")
        self.assertEqual(by_id["ch1_p16-17_body_text_0042"]["retrieval_method"], "comparison_side")
        self.assertEqual(by_id["ch1_p17-17_body_text_0044"]["retrieval_method"], "comparison_side")
        self.assertEqual(by_id["ch1_p16-17_body_text_0042"]["comparison_term"], "快速原型模型")
        self.assertIsNone(by_id["ch1_p16-17_body_text_0042"]["dense_rank"])

    def test_comparison_seed_metadata_survives_adjacent_context_expansion(self):
        record = next(r for r in self.records if r["chunk_id"] == "ch1_p16-17_body_text_0042")
        seed = dict(record)
        seed.update(
            retrieval_method="comparison_side",
            comparison_term="快速原型模型",
            comparison_rank=1,
            dense_rank=None,
            is_context_expansion=False,
        )
        expanded = expand_context_hits([seed], window=2)
        retained = next(h for h in expanded if h["chunk_id"] == seed["chunk_id"])
        self.assertEqual(retained["retrieval_method"], "comparison_side")
        self.assertEqual(retained["comparison_term"], "快速原型模型")
        self.assertEqual(retained["comparison_rank"], 1)
        self.assertIsNone(retained["dense_rank"])
        self.assertTrue(all(h.get("retrieval_method") == "adjacent_context"
                            for h in expanded[1:]))

    def test_disabling_comparison_expansion_keeps_original_dense_only(self):
        collection = ComparisonFakeCollection(self.records)
        embedding_module = types.ModuleType("app.embedding")
        embedded_texts = []

        def fake_embed(texts):
            embedded_texts.extend(texts)
            return [[0.0] * 1024 for _ in texts]

        embedding_module.embed = fake_embed
        with patch("app.store.open_index", return_value=collection), patch.dict(
            sys.modules, {"app.embedding": embedding_module}
        ):
            hits = knowledge_base_search(
                "瀑布模型与快速原型模型的主要区别是什么？",
                top_k=5,
                expand_context=False,
                comparison_expansion=False,
            )

        self.assertEqual([h["chunk_id"] for h in hits], ["ch1_p15-15_body_text_0037"])
        self.assertEqual(embedded_texts, ["瀑布模型与快速原型模型的主要区别是什么？"])


if __name__ == "__main__":
    unittest.main()

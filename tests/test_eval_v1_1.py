import json
import unittest
from pathlib import Path
from app.corpus import load_corpus
from scripts.evaluation.evaluate_retrieval import calculate_metrics, evaluate_answer_evidence

ROOT = Path(__file__).resolve().parents[1]


class EvalV11Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus_ids = {r["chunk_id"] for r in load_corpus()}
        cls.cases = [json.loads(line) for line in (ROOT / "evaluation" / "datasets" / "first_round_eval_v1_1.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_v1_1_has_twenty_cases_and_three_roles(self):
        self.assertEqual(len(self.cases), 20)
        self.assertEqual(sum(c["evaluation_role"] == "retrieval" for c in self.cases), 17)
        self.assertEqual(sum(c["evaluation_role"] == "tool_only" for c in self.cases), 2)
        self.assertEqual(sum(c["evaluation_role"] == "negative_control" for c in self.cases), 1)

    def test_all_evidence_paths_reference_existing_chunks(self):
        for case in self.cases:
            for evidence_set in case.get("answer_evidence_sets", []):
                self.assertTrue(evidence_set, case["case_id"])
                for chunk_id in evidence_set:
                    self.assertIn(chunk_id, self.corpus_ids, f"{case['case_id']} missing {chunk_id}")

    def test_q07_uses_only_essential_evidence(self):
        q = next(c for c in self.cases if c["case_id"] == "Q07")
        self.assertEqual(set(q["required_chunk_ids"]), {
            "ch1_p19-20_body_text_0051", "ch1_p20-21_body_text_0053"
        })
        self.assertIn("ch1_p19-19_body_text_0050", q["supporting_chunk_ids"])

    def test_q14_has_summary_as_valid_alternative_evidence(self):
        q = next(c for c in self.cases if c["case_id"] == "Q14")
        self.assertIn(["ch3_p72-73_body_text_0205"], q["answer_evidence_sets"])

    def test_q16_has_table_based_alternative_evidence(self):
        q = next(c for c in self.cases if c["case_id"] == "Q16")
        self.assertIn([
            "ch2_p40-41_body_text_0104", "ch2_p43-43_visual_asset_0112"
        ], q["answer_evidence_sets"])

    def test_answer_evidence_accepts_any_complete_path(self):
        ok, index = evaluate_answer_evidence([["a", "b"], ["c"]], ["x", "c"])
        self.assertTrue(ok)
        self.assertEqual(index, 2)

    def test_dense_metrics_remain_rank_based(self):
        m = calculate_metrics(["a", "b"], ["a", "x", "b"], 3)
        self.assertEqual(m["hit@3"], 1)
        self.assertEqual(m["recall@3"], 1.0)
        self.assertAlmostEqual(m["precision@3"], 2 / 3)


if __name__ == "__main__":
    unittest.main()

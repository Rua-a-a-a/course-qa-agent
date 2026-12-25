import json, unittest
from pathlib import Path
from app.corpus import load_corpus

ROOT = Path(__file__).resolve().parents[1]

class EvalDatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = {r['chunk_id']: r for r in load_corpus()}
        cls.cases = [json.loads(x) for x in (ROOT/'evaluation'/"datasets" / 'first_round_eval.jsonl').read_text(encoding='utf-8').splitlines() if x.strip()]
        cls.assets = [json.loads(x) for x in (ROOT/'evaluation'/"datasets" / 'asset_number_regression.jsonl').read_text(encoding='utf-8').splitlines() if x.strip()]

    def test_twenty_questions_and_grouping(self):
        self.assertEqual(len(self.cases), 20)
        self.assertEqual(sum(x['evaluation_role']=='retrieval' for x in self.cases), 17)
        self.assertEqual(sum(x['evaluation_role']=='tool_only' for x in self.cases), 2)
        self.assertEqual(sum(x['evaluation_role']=='negative_control' for x in self.cases), 1)

    def test_all_gold_chunk_ids_exist(self):
        for case in self.cases:
            for cid in case['required_chunk_ids'] + case['supporting_chunk_ids']:
                self.assertIn(cid, self.corpus, f"{case['case_id']} missing {cid}")

    def test_required_gold_sets_are_bounded_for_top5(self):
        for case in self.cases:
            if case['evaluation_role'] == 'retrieval':
                self.assertGreater(len(case['required_chunk_ids']), 0, case['case_id'])
                self.assertLessEqual(len(case['required_chunk_ids']), 5, case['case_id'])

    def test_q14_includes_jad_evidence(self):
        q14 = next(x for x in self.cases if x['case_id']=='Q14')
        self.assertIn('ch3_p59-60_body_text_0163', q14['required_chunk_ids'])

    def test_q16_includes_source_endpoint_example(self):
        q16 = next(x for x in self.cases if x['case_id']=='Q16')
        self.assertIn('ch2_p42-42_body_text_0108', q16['required_chunk_ids'])

    def test_q17_uses_textbook_availability_definition(self):
        q17 = next(x for x in self.cases if x['case_id']=='Q17')
        joined = ' '.join(q17['verified_answer_points'])
        self.assertIn('量化用户可以使用系统的程度', joined)
        self.assertNotIn('易于学习', joined)

    def test_asset_regression_references_exist(self):
        self.assertEqual(len(self.assets), 4)
        for case in self.assets:
            if case['expected_chunk_id']:
                self.assertIn(case['expected_chunk_id'], self.corpus)
                self.assertEqual(self.corpus[case['expected_chunk_id']]['asset_no'], case['expected_asset_no'])

if __name__ == '__main__': unittest.main()

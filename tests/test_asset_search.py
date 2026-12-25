import sys
import types
import unittest
from unittest.mock import patch
from app.corpus import load_corpus, metadata
from app.store import asset_numbers, legacy_knowledge_base_search as knowledge_base_search

class FakeCollection:
    """Use actual corpus records to emulate the get/query contract, not a live Chroma server."""
    def __init__(self, records):
        self.records = records
    def count(self):
        return len(self.records)
    def get(self, where=None, include=None):
        def matches(row, cond):
            if not cond: return True
            if '$and' in cond: return all(matches(row, c) for c in cond['$and'])
            k, v = next(iter(cond.items()))
            return row.get(k) in v['$in'] if isinstance(v, dict) else row.get(k) == v
        rows = [r for r in self.records if matches(r, where)]
        return {'ids': [r['chunk_id'] for r in rows], 'documents': [r['text'] for r in rows], 'metadatas': [metadata(r) for r in rows]}
    def query(self, **kwargs):
        r = self.records[0]
        return {'ids': [[r['chunk_id']]], 'documents': [[r['text']]], 'metadatas': [[metadata(r)]], 'distances': [[0.25]]}

class AssetSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = load_corpus()
    def setUp(self):
        self.col = FakeCollection(self.rows)
        p = patch('app.store.open_index', return_value=self.col)
        p.start(); self.addCleanup(p.stop)
    def test_figure_exact(self):
        hits = knowledge_base_search('图1.1', 3, 1, 'visual_asset')
        self.assertEqual([h['chunk_id'] for h in hits], ['ch1_p04-04_visual_asset_0011'])
        self.assertIsNone(hits[0]['similarity'])
        self.assertEqual(hits[0]['retrieval_method'], 'exact_asset_no')
        self.assertEqual(hits[0]['printed_pages'], [4])
    def test_no_prefix_collision(self):
        self.assertEqual([h['asset_no'] for h in knowledge_base_search('图1.10')], ['图1.10'])
    def test_table_and_normalization(self):
        self.assertEqual([h['asset_no'] for h in knowledge_base_search('请解释表 ２．１')], ['表2.1'])
    def test_missing(self):
        self.assertEqual(knowledge_base_search('图1.99'), [])
    def test_chapter_filter(self):
        self.assertEqual(knowledge_base_search('图1.1', chapter=2), [])
    def test_multiple_order(self):
        self.assertEqual([h['asset_no'] for h in knowledge_base_search('比较图1.10和图1.1')], ['图1.10','图1.1'])
    def test_dense_path(self):
        fake = types.ModuleType('app.embedding')
        fake.embed = lambda texts: [[0.0]*1024]
        with patch.dict(sys.modules, {'app.embedding': fake}):
            hits = knowledge_base_search('什么是软件危机？')
            self.assertEqual(hits[0]['retrieval_method'], 'dense')
            self.assertEqual(hits[0]['similarity'], .75)
    def test_nonnumber(self):
        self.assertEqual(asset_numbers('图表有哪些？'), [])
        self.assertEqual(asset_numbers('图1.1.2'), [])

if __name__ == '__main__': unittest.main()

import unittest
from app.corpus import load_corpus, statistics, metadata, restore_metadata
from app.store import format_hits

class CorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = load_corpus()

    def test_counts(self):
        self.assertEqual(statistics(self.rows)["total"], 208)
        self.assertEqual(statistics(self.rows)["by_type"], {"body_text": 163, "visual_asset": 45})

    def test_metadata_roundtrip(self):
        for row in self.rows:
            self.assertEqual(restore_metadata(metadata(row)), {k:v for k,v in row.items() if k != "text"})

    def test_nonconsecutive_pages(self):
        row = next(r for r in self.rows if r["chunk_id"] == "ch2_p38-40_body_text_0099")
        self.assertEqual(row["printed_pages"], [38,40])
        self.assertEqual(row["pdf_file_page_indices"], [54,56])

    def test_hit_format(self):
        r = self.rows[0]
        raw = {"ids": [[r["chunk_id"]]], "documents": [[r["text"]]],
               "metadatas": [[metadata(r)]], "distances": [[0.2]]}
        hit = format_hits(raw)[0]
        self.assertAlmostEqual(hit["similarity"], .8)
        self.assertEqual(hit["printed_pages"], r["printed_pages"])
        self.assertEqual(hit["text"], r["text"])

if __name__ == "__main__":
    unittest.main()

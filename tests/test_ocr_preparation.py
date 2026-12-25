import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import subprocess

from scripts.knowledge.prepare_ocr import page_map, check_tesseract, prepare


class OcrPreparationTests(unittest.TestCase):
    def test_page_ranges(self):
        rows = page_map()
        self.assertEqual(len(rows), 67)
        self.assertEqual([sum(r['chapter_no']==c for r in rows) for c in (4,5,6)], [15,25,27])
        self.assertEqual([(r['chapter_no'],r['printed_page']) for r in rows if r['printed_page'] in (75,91,117,143)], [(4,75),(5,91),(6,117),(6,143)])
        self.assertEqual(len({r['page_id'] for r in rows}),67)
        self.assertTrue(all(r['printed_page']==r['pdf_file_page_index']-15 for r in rows))
        self.assertFalse(set((106,132,160)) & {r['pdf_display_page'] for r in rows})

    def test_reject_wrong_source(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"wrong.pdf"
            p.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                prepare(p,Path(d)/"output",300)
            self.assertFalse((Path(d)/"output").exists())

    @patch("scripts.knowledge.prepare_ocr.shutil.which", return_value="tesseract")
    @patch("scripts.knowledge.prepare_ocr.subprocess.run")
    def test_language_check(self, run, which):
        run.return_value=subprocess.CompletedProcess([],0,"List of available languages (1):\neng\n","")
        with self.assertRaises(ValueError):
            check_tesseract("tesseract")
        run.return_value=subprocess.CompletedProcess([],0,"chi_sim\neng\n","")
        self.assertEqual(check_tesseract("tesseract"),"tesseract")


if __name__ == "__main__":
    unittest.main()

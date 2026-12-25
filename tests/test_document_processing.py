from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.document_processing import (
    DocumentParseError,
    SourcePage,
    build_chunks,
    parse_document_file,
)


class DocumentProcessingTests(unittest.TestCase):
    def _write(self, root: Path, name: str, text: str) -> Path:
        path = root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_txt_page_marker_and_numbered_headings_are_parsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                Path(tmp),
                "chapter.txt",
                "[印刷页码：12]\n第2章 可行性研究\n2.1 可行性研究的任务\n可行性研究的目的在于确定问题是否值得解决。",
            )
            result = parse_document_file(
                path, file_type="txt", document_id="doc1", source_title="软件工程导论",
                source_file="chapter.txt",
            )
        self.assertEqual(result["chunk_count"], 1)
        chunk = result["chunks"][0]
        self.assertEqual(chunk["chapter_no"], 2)
        self.assertEqual(chunk["chapter_title"], "可行性研究")
        self.assertEqual(chunk["section_id"], "2.1")
        self.assertEqual(chunk["section_title"], "可行性研究的任务")
        self.assertEqual(chunk["printed_page_start"], 12)
        self.assertEqual(chunk["printed_pages_json"], "[12]")
        self.assertEqual(chunk["pdf_file_page_indices_json"], "[]")
        self.assertEqual(chunk["rag_ready"], 1)

    def test_markdown_html_page_marker_is_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                Path(tmp),
                "chapter.md",
                "<!-- 印刷页码：8 -->\n# 第1章 软件工程学概述\n## 1.2 软件工程过程\n软件工程过程包括一组活动。",
            )
            result = parse_document_file(
                path, file_type="md", document_id="doc2", source_title="软件工程导论",
                source_file="chapter.md",
            )
        self.assertEqual(result["rag_ready_count"], 1)
        self.assertEqual(result["chunks"][0]["printed_pages_json"], "[8]")

    def test_missing_printed_page_is_not_guessed_from_source_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                Path(tmp),
                "chapter.txt",
                "第1章 软件工程学概述\n1.1 软件危机\n正文没有页码标记。",
            )
            result = parse_document_file(
                path, file_type="txt", document_id="doc3", source_title="软件工程导论",
                source_file="chapter.txt",
            )
        chunk = result["chunks"][0]
        self.assertEqual(chunk["printed_pages_json"], "[]")
        self.assertEqual(chunk["pdf_file_page_indices_json"], "[]")
        self.assertEqual(chunk["rag_ready"], 0)
        self.assertTrue(any("印刷页码" in warning for warning in result["warnings"]))

    def test_long_paragraph_is_split_without_exceeding_limit(self):
        page = SourcePage(
            "第1章 软件工程学概述\n1.1 软件危机\n" + ("软件危机需要通过工程化方法解决。" * 150),
            1,
            None,
        )
        chunks, _ = build_chunks(
            [page], document_id="doc4", source_title="教材", source_file="chapter.txt", max_chars=300,
        )
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk["content"]) <= 300 for chunk in chunks))
        self.assertTrue(all(chunk["printed_page_start"] == 1 for chunk in chunks))

    def test_pdf_text_layer_extracts_printed_page_and_internal_index(self):
        try:
            import fitz
        except ImportError:
            self.skipTest("PyMuPDF is not installed in this test environment")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chapter.pdf"
            pdf = fitz.open()
            page = pdf.new_page(width=595, height=842)
            page.insert_text((72, 70), "第1章 软件工程学概述", fontname="china-s", fontsize=12)
            page.insert_text((72, 100), "1.1 软件危机", fontname="china-s", fontsize=12)
            page.insert_text((72, 130), "软件危机是软件开发和维护过程中遇到的一系列严重问题。", fontname="china-s", fontsize=11)
            page.insert_text((72, 790), "1", fontsize=9)
            pdf.save(str(path))
            pdf.close()
            result = parse_document_file(
                path, file_type="pdf", document_id="doc5", source_title="软件工程导论",
                source_file="chapter.pdf", source_pdf_sha256="a" * 64,
            )
        self.assertEqual(result["source_page_count"], 1)
        chunk = result["chunks"][0]
        self.assertEqual(chunk["printed_pages_json"], "[1]")
        self.assertEqual(chunk["pdf_file_page_indices_json"], "[0]")
        self.assertEqual(chunk["rag_ready"], 1)

    def test_blank_or_scanned_pdf_without_text_layer_is_rejected(self):
        try:
            import fitz
        except ImportError:
            self.skipTest("PyMuPDF is not installed in this test environment")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "blank.pdf"
            pdf = fitz.open()
            pdf.new_page()
            pdf.save(str(path))
            pdf.close()
            with self.assertRaisesRegex(DocumentParseError, "离线 OCR"):
                parse_document_file(
                    path, file_type="pdf", document_id="doc6", source_title="教材",
                    source_file="blank.pdf",
                )


if __name__ == "__main__":
    unittest.main()

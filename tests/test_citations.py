import unittest

from app.agent.citations import EvidenceCatalog


def body_hit(chunk_id="chunk-1", pages=None):
    return {
        "chunk_id": chunk_id,
        "chunk_type": "body_text",
        "source_title": "软件工程导论（第6版）",
        "source_author": "张海藩、牟永敏",
        "chapter_no": 1,
        "chapter_title": "软件工程学概述",
        "section_id": "1.1.1",
        "section_title": "软件危机的介绍",
        "printed_pages": pages or [1, 2],
        "printed_page_start": 1,
        "printed_page_end": 2,
        "text": "软件危机是指……",
        "retrieval_method": "dense",
    }


def tool_result(*hits):
    return {"ok": True, "tool_name": "knowledge_base_search",
            "data": {"query": "软件危机", "hits": list(hits)}, "error": None}


class CitationTests(unittest.TestCase):
    def test_assigns_evidence_ids_and_adds_instruction(self):
        catalog = EvidenceCatalog()
        result = catalog.annotate_tool_result(tool_result(body_hit()))
        hit = result["data"]["hits"][0]
        self.assertEqual(hit["evidence_id"], "E1")
        self.assertIn("evidence_id", result["data"]["citation_instruction"])
        self.assertEqual(catalog.evidence_count, 1)

    def test_duplicate_chunk_reuses_evidence_id(self):
        catalog = EvidenceCatalog()
        result = catalog.annotate_tool_result(tool_result(body_hit(), body_hit()))
        ids = [x["evidence_id"] for x in result["data"]["hits"]]
        self.assertEqual(ids, ["E1", "E1"])
        self.assertEqual(catalog.evidence_count, 1)

    def test_valid_marker_becomes_numbered_citation_from_metadata(self):
        catalog = EvidenceCatalog()
        catalog.annotate_tool_result(tool_result(body_hit()))
        final = catalog.finalize("软件危机是开发和维护中的严重问题。【E1】")
        self.assertEqual(final.status, "verified")
        self.assertEqual(final.answer, "软件危机是开发和维护中的严重问题。【1】")
        self.assertIn("印刷页1—2", final.citations[0]["label"])
        self.assertIn("第1章", final.citations[0]["label"])
        self.assertEqual(final.citations[0]["chunk_id"], "chunk-1")

    def test_unknown_marker_fails_closed(self):
        catalog = EvidenceCatalog()
        catalog.annotate_tool_result(tool_result(body_hit()))
        final = catalog.finalize("结论。【E99】")
        self.assertEqual(final.status, "invalid")
        self.assertIn("暂不输出答案正文", final.answer)
        self.assertEqual(final.citations, [])

    def test_missing_marker_fails_closed(self):
        catalog = EvidenceCatalog()
        catalog.annotate_tool_result(tool_result(body_hit()))
        final = catalog.finalize("没有引用标记的教材答案。")
        self.assertEqual(final.status, "missing")
        self.assertIn("暂不输出答案正文", final.answer)

    def test_no_hits_does_not_require_citation(self):
        catalog = EvidenceCatalog()
        catalog.annotate_tool_result(tool_result())
        final = catalog.finalize("当前知识库没有找到相关教材内容。")
        self.assertEqual(final.status, "no_evidence")
        self.assertEqual(final.answer, "当前知识库没有找到相关教材内容。")

    def test_visual_asset_citation_contains_asset_number_and_path(self):
        hit = body_hit("fig-1", [4])
        hit.update({"chunk_type": "visual_asset", "asset_no": "图1.1",
                    "asset_type": "figure", "image_path": "visual_assets/figures/ch1_fig_1_1.png"})
        catalog = EvidenceCatalog()
        catalog.annotate_tool_result(tool_result(hit))
        final = catalog.finalize("见图示。【E1】")
        self.assertEqual(final.status, "verified")
        self.assertIn("图1.1", final.citations[0]["label"])
        self.assertIn("印刷页4", final.citations[0]["label"])
        self.assertEqual(final.citations[0]["image_path"], "visual_assets/figures/ch1_fig_1_1.png")

    def test_nonconsecutive_pages_are_not_merged(self):
        hit = body_hit(pages=[1, 3])
        catalog = EvidenceCatalog()
        catalog.annotate_tool_result(tool_result(hit))
        final = catalog.finalize("事实。【E1】")
        self.assertIn("印刷页1、3", final.citations[0]["label"])

    def test_duplicate_and_invalid_markers_are_reported(self):
        catalog = EvidenceCatalog()
        catalog.annotate_tool_result(tool_result(body_hit()))
        final = catalog.finalize("第一句。【E1】第二句。【E1】第三句。【E2】")
        self.assertEqual(final.status, "partial")
        self.assertEqual(final.answer, "第一句。【1】第二句。【1】第三句。")
        self.assertEqual(len(final.citations), 1)
        self.assertTrue(final.warnings)

    def test_untraceable_hit_does_not_receive_evidence_id(self):
        hit = body_hit()
        hit.pop("printed_pages")
        hit.pop("printed_page_start")
        hit.pop("printed_page_end")
        catalog = EvidenceCatalog()
        result = catalog.annotate_tool_result(tool_result(hit))
        self.assertFalse("evidence_id" in result["data"]["hits"][0])
        self.assertEqual(catalog.evidence_count, 0)


    def test_hits_without_page_metadata_fail_closed(self):
        hit = {"chunk_id": "untraceable", "source_title": "软件工程导论（第6版）",
               "chapter_no": 1, "chapter_title": "软件工程学概述", "text": "无页码片段"}
        catalog = EvidenceCatalog()
        catalog.annotate_tool_result(tool_result(hit))
        final = catalog.finalize("这是一个教材结论。")
        self.assertEqual(final.status, "untraceable")
        self.assertIn("暂不输出答案正文", final.answer)

    def test_valid_citation_warns_when_other_hits_are_untraceable(self):
        valid = body_hit("valid")
        invalid = body_hit("no-pages")
        invalid.pop("printed_pages")
        invalid.pop("printed_page_start")
        invalid.pop("printed_page_end")
        catalog = EvidenceCatalog()
        catalog.annotate_tool_result(tool_result(valid, invalid))
        final = catalog.finalize("有依据的结论。【E1】")
        self.assertEqual(final.status, "partial")
        self.assertTrue(any("缺少完整来源元数据" in warning for warning in final.warnings))


    def test_unmatched_named_technology_blocks_nearest_neighbor_citations(self):
        catalog = EvidenceCatalog()
        result = tool_result(body_hit())
        result["data"]["query_support_check"] = {
            "applied": True,
            "available": True,
            "blocked": True,
            "technical_anchors": ["LangGraph", "ReAct"],
            "matched_anchors": [],
            "missing_anchors": ["LangGraph", "ReAct"],
        }
        annotated = catalog.annotate_tool_result(result)
        hit = annotated["data"]["hits"][0]
        self.assertFalse(hit["citation_eligible"])
        self.assertNotIn("evidence_id", hit)
        self.assertIn("不得引用", annotated["data"]["citation_instruction"])

        final = catalog.finalize("教材没有提供相关代码步骤。【E1】")
        self.assertEqual(final.status, "no_evidence")
        self.assertEqual(final.citations, [])
        self.assertIn("当前已发布的知识库", final.answer)
        self.assertIn("LangGraph、ReAct", final.answer)


if __name__ == "__main__":
    unittest.main()

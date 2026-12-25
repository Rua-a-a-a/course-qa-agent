"""Offline output-schema tests. No live model, embedding or vector index required."""
import copy
import json
import unittest
from unittest.mock import patch

from app.tools import execute_tool, tool_specs, tool_output_specs
from app.tools import registry
from app.tools.output_models import ToolErrorEnvelope, ToolSuccessEnvelope


def hit():
    return {
        "chunk_id": "test-chunk", "text": "教材原文", "chunk_type": "visual_asset",
        "chapter_no": 1, "chapter_title": "软件工程学概述", "section_id": "1.4.4",
        "section_title": "螺旋模型", "source_title": "软件工程导论",
        "source_file": "test.pdf", "content_hash": "test-hash",
        "printed_pages": [21], "printed_page_start": 21, "printed_page_end": 21,
        "pdf_file_page_indices": [37], "source_page_ids": ["p21"],
        "contains_formula": False, "rag_ready": True, "review_status": "accepted",
        "doc_id": "test-doc", "chunk_idx": 0, "asset_no": "图1.8",
        "asset_id": "test-asset", "asset_type": "figure", "image_path": "figures/test.png",
        "retrieval_method": "exact_asset_no", "similarity": None,
        "is_context_expansion": False, "future_retrieval_metadata": {"corrected": True},
    }


def search_result():
    return {
        "query": "图1.8", "result_count": 1, "hits": [hit()],
        "requested_asset_numbers": ["图1.8"], "missing_asset_numbers": [],
        "query_support_check": {
            "applied": False, "blocked": False, "technical_anchors": [],
            "matched_anchors": [], "missing_anchors": [],
        },
        "note": "候选教材证据",
    }


class ToolOutputTests(unittest.TestCase):
    def dispatch_fake(self, name, args, data):
        model, _, description = registry.TOOLS[name]
        with patch.dict(registry.TOOLS, {name: (model, lambda _: data, description)}):
            return execute_tool(name, args)

    def assert_rejected(self, name, args, data):
        result = self.dispatch_fake(name, args, data)
        self.assertEqual(result, {
            "ok": False, "tool_name": name, "data": None,
            "error": {"code": "invalid_tool_result", "message": "工具返回结果不符合输出规范。"},
        })
        ToolErrorEnvelope.model_validate(result)

    def test_input_and_output_specs_are_separate(self):
        inputs = tool_specs()
        outputs = tool_output_specs()
        self.assertEqual(set(outputs["tools"]), {s["function"]["name"] for s in inputs})
        for spec in inputs:
            self.assertNotIn("returns", spec["function"])
        for schema in outputs["tools"].values():
            self.assertEqual(schema["type"], "object")
        json.dumps(outputs, allow_nan=False)

    def test_search_preserves_extensions_and_original_fields(self):
        supplied = search_result()
        original = copy.deepcopy(supplied)
        out = self.dispatch_fake("knowledge_base_search", {"query": "图1.8"}, supplied)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["data"], original)
        self.assertEqual(supplied, original)
        with patch("app.store.knowledge_base_search", return_value=[hit()]):
            out = execute_tool("knowledge_base_search", {"query": "图1.8"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["data"]["hits"], [hit()])

    def test_search_rejects_invalid_output(self):
        for key, value in [
            ("result_count", 2), ("result_count", True), ("hits", "private-data"),
            ("missing_asset_numbers", ["图1.8"]), ("query", "other"),
        ]:
            with self.subTest(key=key, value=value):
                invalid = search_result()
                invalid[key] = value
                self.assert_rejected("knowledge_base_search", {"query": "图1.8"}, invalid)
        for key, value in [
            ("printed_pages", ["21"]), ("printed_page_end", 22),
            ("asset_no", None), ("text", None), ("similarity", float("nan")),
            ("future_retrieval_metadata", {"invalid": float("inf")}),
        ]:
            with self.subTest(key=key):
                invalid = search_result()
                invalid["hits"][0][key] = value
                self.assert_rejected("knowledge_base_search", {"query": "图1.8"}, invalid)
        invalid = search_result()
        del invalid["hits"][0]["section_title"]
        self.assert_rejected("knowledge_base_search", {"query": "图1.8"}, invalid)
        self.assert_rejected("knowledge_base_search", {"query": "图1.8"}, None)

    def test_empty_search_and_all_course_variants(self):
        with patch("app.store.knowledge_base_search", return_value=[]):
            out = execute_tool("knowledge_base_search", {"query": "图1.8"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["data"]["missing_asset_numbers"], ["图1.8"])
        for kind in ("overview", "textbook", "coverage", "chapters"):
            with self.subTest(kind=kind), patch("app.tools.course.active_records", return_value=[]):
                out = execute_tool("course_info", {"query_type": kind})
                self.assertTrue(out["ok"], out)
                ToolSuccessEnvelope.model_validate(out)
        with patch("app.tools.course.active_records", return_value=[]):
            out = execute_tool("course_info", {})["data"]
        del out["coverage"]
        self.assert_rejected("course_info", {}, out)

    def test_calculator_valid_and_invalid_numbers(self):
        args = {"expression": "2+2"}
        out = execute_tool("calculator", args)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["data"]["result"], 4)
        for bad in (True, "4", float("inf"), float("nan"), 10**101):
            with self.subTest(bad=bad):
                self.assert_rejected("calculator", args, dict(out["data"], result=bad))
        self.assert_rejected("calculator", args, dict(out["data"], expression="secret"))

    def test_time_contract_and_timezone(self):
        for zone in ("Asia/Shanghai", "Asia/Tokyo", "UTC"):
            out = execute_tool("current_time", {"timezone": zone})
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["data"]["timezone"], zone)
        base = {"timezone": "Asia/Shanghai", "datetime": "2026-12-21T16:00:00+08:00",
                "weekday": "星期一"}
        self.assertTrue(self.dispatch_fake("current_time", {}, base)["ok"])
        for changes in ({"weekday": "星期二"}, {"datetime": "2026-12-21T16:00:00"},
                        {"timezone": "Asia/Tokyo"}, {"datetime": "private-data"}):
            self.assert_rejected("current_time", {}, dict(base, **changes))

    def test_input_and_handler_errors_keep_protocol(self):
        for result, code in [
            (execute_tool("unknown", {}), "unknown_tool"),
            (execute_tool("calculator", {}), "invalid_arguments"),
            (execute_tool("calculator", {"expression": "1/0"}), "calculation_error"),
        ]:
            self.assertEqual(result["error"]["code"], code)
            ToolErrorEnvelope.model_validate(result)
        with patch("app.store.knowledge_base_search", side_effect=RuntimeError("private-data")):
            result = execute_tool("knowledge_base_search", {"query": "软件危机"})
        self.assertEqual(result["error"]["code"], "tool_execution_error")
        self.assertNotIn("private-data", str(result))


if __name__ == "__main__":
    unittest.main()

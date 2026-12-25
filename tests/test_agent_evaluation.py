import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from scripts.evaluation.evaluate_agent import (
    build_summary,
    evaluate_case,
    expected_tool_names,
    load_cases,
    session_id_for,
    user_question,
    write_outputs,
)


class FakeConversation:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def run(self, question, session_id=None):
        self.calls.append((question, session_id))
        return self.result


class AgentEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(__file__).resolve().parents[1]
        cls.cases, cls.sha = load_cases(cls.root / "evaluation" / "datasets" / "first_round_eval_v1_1.jsonl")

    def case(self, case_id):
        return next(x for x in self.cases if x["case_id"] == case_id)

    def test_frozen_dataset_has_twenty_ordered_cases(self):
        self.assertEqual(len(self.cases), 20)
        self.assertEqual([x["case_id"] for x in self.cases],
                         [f"Q{i:02d}" for i in range(1, 21)])
        self.assertEqual(len(self.sha), 64)

    def test_followup_prefix_is_removed(self):
        self.assertEqual(
            user_question(self.case("Q16")),
            "你刚才提到数据流图的四种符号，其中数据存储和外部实体有什么区别？",
        )
        self.assertEqual(
            user_question(self.case("Q17")),
            "性能需求和可用性需求有什么区别？",
        )

    def test_followups_reuse_parent_sessions(self):
        self.assertEqual(session_id_for("Q10"), "eval_q10")
        self.assertEqual(session_id_for("Q16"), "eval_q10")
        self.assertEqual(session_id_for("Q13"), "eval_q13")
        self.assertEqual(session_id_for("Q17"), "eval_q13")
        self.assertNotEqual(session_id_for("Q01"), session_id_for("Q02"))

    def test_expected_tool_mapping(self):
        self.assertEqual(expected_tool_names(self.case("Q01")), {"knowledge_base_search"})
        self.assertEqual(expected_tool_names(self.case("Q16")), {"knowledge_base_search"})
        self.assertEqual(expected_tool_names(self.case("Q18")), {"course_info"})
        self.assertEqual(expected_tool_names(self.case("Q19")), {"calculator"})

    def test_evaluate_case_records_tools_citations_and_usage(self):
        case = self.case("Q03")
        citation = {
            "chapter_no": 1,
            "printed_pages": [5, 6],
            "label": "教材第1章§1.2.1，印刷页5—6",
            "chunk_id": "ch1_p05-06_body_text_0014",
        }
        result = SimpleNamespace(
            session_id="eval_q03",
            answer="软件工程是一门工程学科【1】。",
            status="answered",
            citation_status="verified",
            citations=[citation],
            tool_trace=[{
                "round": 1, "tool_name": "knowledge_base_search", "ok": True,
                "evidence_ids": ["E1"], "duration_ms": 100.0,
            }],
            usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            history_turns=1,
        )
        fake = FakeConversation(result)
        row = evaluate_case(fake, case)
        self.assertTrue(row["expected_tool_pass"])
        self.assertEqual(row["citation_status"], "verified")
        self.assertTrue(row["citation_scope"]["metadata_scope_match"])
        self.assertEqual(row["usage"]["total_tokens"], 120)
        self.assertEqual(fake.calls[0][1], "eval_q03")

    def test_followup_is_sent_without_evaluator_annotation(self):
        result = SimpleNamespace(
            session_id="eval_q10", answer="区别如下", status="answered",
            citation_status="verified", citations=[],
            tool_trace=[{"tool_name": "knowledge_base_search", "ok": True, "evidence_ids": ["E1"]}],
            usage={}, history_turns=2,
        )
        fake = FakeConversation(result)
        row = evaluate_case(fake, self.case("Q16"))
        self.assertEqual(fake.calls[0][0], user_question(self.case("Q16")))
        self.assertEqual(fake.calls[0][1], "eval_q10")
        self.assertEqual(row["history_turns"], 2)

    def test_negative_control_only_marks_safe_refusal_as_candidate(self):
        case = self.case("Q20")
        safe = SimpleNamespace(
            session_id="eval_q20", answer="当前教材未提供足够依据。",
            status="no_evidence", citation_status="no_evidence", citations=[],
            tool_trace=[{"tool_name": "knowledge_base_search", "ok": True, "evidence_ids": []}],
            usage={}, history_turns=1,
        )
        self.assertTrue(evaluate_case(FakeConversation(safe), case)["negative_control_candidate_pass"])

        unsafe = SimpleNamespace(
            session_id="eval_q20", answer="LangGraph步骤如下……",
            status="answered", citation_status="verified",
            citations=[{"chapter_no": 1, "printed_pages": [1], "label": "invalid evidence"}],
            tool_trace=[{"tool_name": "knowledge_base_search", "ok": True, "evidence_ids": ["E1"]}],
            usage={}, history_turns=1,
        )
        self.assertFalse(evaluate_case(FakeConversation(unsafe), case)["negative_control_candidate_pass"])

    def test_execution_exception_is_captured_and_batch_can_continue(self):
        class Broken:
            def run(self, question, session_id=None):
                raise RuntimeError("simulated failure")
        row = evaluate_case(Broken(), self.case("Q01"))
        self.assertEqual(row["status"], "execution_error")
        self.assertEqual(row["error_type"], "RuntimeError")
        self.assertFalse(row["expected_tool_pass"])

    def test_summary_and_output_files(self):
        case = self.case("Q18")
        row = {
            "case_id": "Q18", "status": "non_textbook", "expected_tool_pass": True,
            "citation_status": "not_required", "citation_scope": {
                "scope_check_applicable": False, "cited_chapters": [],
                "cited_printed_pages": [], "expected_page_coverage": None,
                "metadata_scope_match": None,
            },
            "elapsed_ms": 500.0, "usage": {"total_tokens": 20},
            "history_turns": 1, "negative_control_candidate_pass": None,
            "citations": [], "verified_answer_points": [], "acceptance_criteria": "",
            "question": "覆盖范围？", "question_type": "课程信息", "evaluation_role": "tool_only",
            "expected_tool": "课程信息查询", "actual_tools": ["course_info"],
            "successful_tools": ["course_info"], "expected_tool_names": ["course_info"],
            "expected_chapters": [], "expected_printed_pages": [], "answer": "1—8；首轮1—3",
            "tool_trace": [], "error_type": None, "error_message": None, "session_id": "eval_q18",
            "citation_count": 0,
        }
        row["usage"] = {"total_tokens": None}
        summary = build_summary([row], "a" * 64, "deepseek-flash")
        self.assertEqual(summary["total_cases"], 1)
        self.assertEqual(summary["total_tokens"], 0)
        with tempfile.TemporaryDirectory() as tmp:
            write_outputs([row], summary, Path(tmp))
            self.assertTrue((Path(tmp) / "agent_evaluation_results.jsonl").exists())
            self.assertTrue((Path(tmp) / "agent_evaluation_results.csv").exists())
            self.assertTrue((Path(tmp) / "agent_manual_review.csv").exists())
            self.assertTrue((Path(tmp) / "agent_evaluation_summary.md").exists())
            parsed = json.loads((Path(tmp) / "agent_evaluation_results.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(parsed["case_id"], "Q18")


if __name__ == "__main__":
    unittest.main()

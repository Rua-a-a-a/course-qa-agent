"""Offline tests for privacy-conscious JSONL trace records."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.agent.trace import TraceLogger
from app.agent.runner import ReActAgent


class TraceLoggerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "nested" / "trace.jsonl"
        self.logger = TraceLogger(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_record_turn_writes_trace_metadata_and_creates_parent(self):
        result = SimpleNamespace(
            answer="答案正文不应写入日志",
            status="answered",
            citation_status="verified",
            citations=[{
                "index": 1, "evidence_id": "E1", "source_title": "教材",
                "chapter_no": 1, "printed_pages": [1, 2], "label": "【1】教材，第1页。",
            }],
            tool_trace=[{
                "timestamp_utc": "2026-12-16T12:00:00+00:00",
                "round": 1, "tool_call_id": "call-1", "tool_name": "knowledge_base_search",
                "ok": True, "duration_ms": 12.5,
                "arguments_summary": {"query_chars": 7, "query_sha256": "abc123"},
                "result_summary": {"result_count": 2, "hits": [{"chunk_id": "c1"}]},
                "evidence_ids": ["E1"],
            }],
            usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            history_turns=1,
        )
        record = self.logger.record_turn(
            question="什么是软件危机？", result=result,
            session_id="session-1", elapsed_ms=45.6789,
        )

        self.assertTrue(self.path.exists())
        self.assertEqual(record["event"], "conversation_turn")
        self.assertEqual(record["session_id"], "session-1")
        self.assertEqual(record["question_chars"], 8)
        self.assertEqual(record["answer_chars"], len("答案正文不应写入日志"))
        self.assertEqual(record["citation_status"], "verified")
        self.assertEqual(record["usage"]["total_tokens"], 120)
        self.assertEqual(record["tools"][0]["evidence_ids"], ["E1"])
        self.assertEqual(record["elapsed_ms"], 45.679)

        saved = self.path.read_text(encoding="utf-8")
        self.assertNotIn("什么是软件危机", saved)
        self.assertNotIn("答案正文不应写入日志", saved)

    def test_record_error_does_not_store_exception_message(self):
        secret = "sk-test-secret-should-not-be-written"
        record = self.logger.record_error(
            question="检查密钥", error=RuntimeError(secret),
            session_id="s1", elapsed_ms=2,
        )
        saved = self.path.read_text(encoding="utf-8")
        self.assertEqual(record["event"], "conversation_error")
        self.assertEqual(record["error_type"], "RuntimeError")
        self.assertNotIn(secret, saved)
        self.assertNotIn("检查密钥", saved)

    def test_read_recent_returns_latest_records_and_skips_bad_lines(self):
        self.logger.record_error(question="q1", error=ValueError("x"))
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write("{broken json\n")
        self.logger.record_error(question="q2", error=RuntimeError("y"))
        records = self.logger.read_recent(1)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["question_chars"], 2)


    def test_react_trace_contains_safe_tool_summaries_and_timing(self):
        class FakeLLM:
            def __init__(self):
                self.calls = 0

            def complete(self, messages, *, tools=None, tool_choice=None):
                self.calls += 1
                if self.calls == 1:
                    return {
                        "message": {"role": "assistant", "content": None, "tool_calls": [{
                            "id": "call-1", "type": "function",
                            "function": {"name": "knowledge_base_search", "arguments":
                                          '{"query":"隐私测试问题","top_k":5,"chapter_filter":1}'},
                        }]},
                        "finish_reason": "tool_calls", "usage": {"total_tokens": 3},
                    }
                return {
                    "message": {"role": "assistant", "content": "根据教材证据回答。【E1】"},
                    "finish_reason": "stop", "usage": {"total_tokens": 4},
                }

        def execute(_name, _arguments):
            return {
                "ok": True, "tool_name": "knowledge_base_search", "error": None,
                "data": {"result_count": 1, "hits": [{
                    "chunk_id": "chunk-1", "evidence_id": "E1", "printed_pages": [1, 2],
                    "retrieval_method": "dense", "text": "不应写入 Trace 的原文",
                }]},
            }

        agent = ReActAgent(
            llm_client=FakeLLM(),
            specs_provider=lambda: [{"type": "function"}],
            tool_executor=execute,
        )
        result = agent.run("隐私测试问题")
        event = result.tool_trace[0]
        self.assertEqual(event["tool_name"], "knowledge_base_search")
        self.assertGreaterEqual(event["duration_ms"], 0)
        self.assertEqual(event["arguments_summary"]["query_chars"], len("隐私测试问题"))
        self.assertEqual(event["result_summary"]["hits"][0]["evidence_id"], "E1")
        self.assertNotIn("隐私测试问题", json.dumps(event, ensure_ascii=False))
        self.assertNotIn("不应写入 Trace 的原文", json.dumps(event, ensure_ascii=False))
        self.assertGreaterEqual(result.duration_ms, 0)

    def test_limit_must_be_bounded_integer(self):
        for invalid in (0, 101, True, 1.5):
            with self.subTest(limit=invalid):
                with self.assertRaises(ValueError):
                    self.logger.read_recent(invalid)

    def test_legacy_tool_trace_is_safely_normalized(self):
        result = SimpleNamespace(
            answer="ok", status="non_textbook", citations=[], usage={}, history_turns=1,
            tool_trace=[{"tool": "course_info", "ok": True, "evidence_ids": []}],
        )
        record = self.logger.record_turn(question="课程信息", result=result)
        self.assertEqual(record["tools"][0]["tool_name"], "course_info")
        self.assertEqual(record["tools"][0]["evidence_ids"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)

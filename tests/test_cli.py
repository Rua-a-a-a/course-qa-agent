"""Offline tests for scripts.chat; no DeepSeek API is called."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.agent.trace import TraceLogger
from scripts.chat import run_chat


class FakeConversation:
    def __init__(self):
        self.sessions = {}
        self.calls = []
        self.closed = False
        self.next_id = 0

    def run(self, question, session_id=None):
        self.calls.append((question, session_id))
        if session_id is None:
            self.next_id += 1
            session_id = f"session-{self.next_id}"
        history = self.sessions.setdefault(session_id, [])
        history.extend([{"role": "user", "content": question},
                        {"role": "assistant", "content": f"回答：{question}"}])
        return SimpleNamespace(
            session_id=session_id,
            answer=f"回答：{question}",
            status="answered",
            citation_status="verified",
            citations=[{"label": "【1】教材，第1页。"}],
            tool_trace=[{"round": 1, "tool_name": "knowledge_base_search", "ok": True,
                          "duration_ms": 4.0, "evidence_ids": ["E1"]}],
            usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            history_turns=len(history) // 2,
        )

    def get_history(self, session_id):
        return list(self.sessions.get(session_id, []))

    def clear_session(self, session_id):
        if session_id not in self.sessions:
            return False
        self.sessions[session_id] = []
        return True

    def close(self):
        self.closed = True


class ChatCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.trace_path = Path(self.temp.name) / "trace.jsonl"
        self.logger = TraceLogger(self.trace_path)
        self.conversation = FakeConversation()
        self.outputs = []

    def tearDown(self):
        self.temp.cleanup()

    def input_from(self, items):
        iterator = iter(items)
        def _input(_prompt):
            try:
                return next(iterator)
            except StopIteration:
                raise EOFError
        return _input

    def test_question_then_exit_prints_answer_and_writes_trace(self):
        code = run_chat(
            self.conversation, self.logger,
            input_fn=self.input_from(["什么是软件危机？", "/exit"]),
            output=self.outputs.append,
        )
        self.assertEqual(code, 0)
        self.assertTrue(any("回答：什么是软件危机" in item for item in self.outputs))
        self.assertTrue(any("教材出处" in item for item in self.outputs))
        self.assertEqual(len(self.logger.read_recent(10)), 1)
        self.assertEqual(self.logger.read_recent(1)[0]["session_id"], "session-1")

    def test_commands_history_clear_and_new_session(self):
        run_chat(
            self.conversation, self.logger,
            input_fn=self.input_from([
                "第一个问题", "/history", "/clear", "/history", "/new",
                "第二个问题", "/exit",
            ]),
            output=self.outputs.append,
        )
        self.assertEqual(self.conversation.calls[0], ("第一个问题", None))
        self.assertEqual(self.conversation.calls[1], ("第二个问题", None))
        self.assertTrue(any("当前会话历史已清空" in item for item in self.outputs))
        self.assertTrue(any("当前会话没有历史记录" in item for item in self.outputs))
        self.assertEqual([x["session_id"] for x in self.logger.read_recent(10)], ["session-1", "session-2"])

    def test_trace_command_displays_latest_record(self):
        run_chat(
            self.conversation, self.logger,
            input_fn=self.input_from(["问题", "/trace", "/exit"]),
            output=self.outputs.append,
        )
        self.assertTrue(any("conversation_turn" in item for item in self.outputs))
        self.assertTrue(any("knowledge_base_search" in item for item in self.outputs))

    def test_help_and_unknown_command(self):
        run_chat(
            self.conversation, self.logger,
            input_fn=self.input_from(["/help", "/unknown", "/exit"]),
            output=self.outputs.append,
        )
        self.assertTrue(any("/history" in item for item in self.outputs))
        self.assertTrue(any("未知命令" in item for item in self.outputs))
        self.assertEqual(self.conversation.calls, [])

    def test_no_trace_logger_is_supported(self):
        run_chat(
            self.conversation, None,
            input_fn=self.input_from(["/trace", "/exit"]),
            output=self.outputs.append,
        )
        self.assertTrue(any("Trace 日志已关闭" in item for item in self.outputs))


if __name__ == "__main__":
    unittest.main(verbosity=2)

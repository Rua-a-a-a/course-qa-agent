"""Unit tests for the in-memory multi-turn conversation layer.

Run from the course-qa-agent project root:
    python -m unittest discover -s tests -p "test_conversation.py" -v

These tests mock ReActAgent. They do not call DeepSeek or the local vector index.
"""

import re
import unittest
from types import SimpleNamespace

from app.agent.conversation import (
    ConversationAgent,
    SessionStore,
    _has_availability_reliability_subtype_overclaim,
)


class FakeAgent:
    """Small deterministic stand-in for ReActAgent."""

    def __init__(self, results=None):
        self.results = list(results or [])
        self.questions = []
        self.closed = False

    def run(self, question):
        self.questions.append(question)
        if not self.results:
            raise AssertionError("FakeAgent has no queued result")
        return self.results.pop(0)

    def close(self):
        self.closed = True


def make_result(
    answer="测试回答",
    *,
    tool_trace=None,
    citations=None,
    citation_status=None,
    usage=None,
):
    """Build an object compatible with the fields read by ConversationAgent."""
    return SimpleNamespace(
        answer=answer,
        tool_trace=list(tool_trace or []),
        citations=list(citations or []),
        citation_status=citation_status,
        usage=dict(usage or {}),
    )


def successful_kb_trace(*evidence_ids):
    return [
        {
            "tool": "knowledge_base_search",
            "ok": True,
            "evidence_ids": list(evidence_ids),
        }
    ]


class SessionStoreTests(unittest.TestCase):
    def test_creates_unique_session_id(self):
        store = SessionStore()
        first = store.get_or_create()
        second = store.get_or_create()

        self.assertRegex(first, r"^[0-9a-f]{32}$")
        self.assertRegex(second, r"^[0-9a-f]{32}$")
        self.assertNotEqual(first, second)

    def test_reuses_existing_session_id(self):
        store = SessionStore()
        session_id = store.get_or_create("student_001")

        self.assertEqual(store.get_or_create(session_id), session_id)
        self.assertIn(session_id, store.sessions)

    def test_sessions_are_isolated(self):
        store = SessionStore()
        first = store.get_or_create("student_A")
        second = store.get_or_create("student_B")
        store.append_turn(first, "问题A", "回答A")
        store.append_turn(second, "问题B", "回答B")

        self.assertEqual(
            [m["content"] for m in store.get_history(first)],
            ["问题A", "回答A"],
        )
        self.assertEqual(
            [m["content"] for m in store.get_history(second)],
            ["问题B", "回答B"],
        )

    def test_history_is_trimmed_to_max_turns(self):
        store = SessionStore(max_turns=2)
        session_id = store.get_or_create("turn_limit")
        for number in range(1, 4):
            store.append_turn(session_id, f"问题{number}", f"回答{number}")

        history = store.get_history(session_id)
        self.assertEqual(len(history), 4)
        self.assertEqual(
            [m["content"] for m in history],
            ["问题2", "回答2", "问题3", "回答3"],
        )

    def test_history_is_trimmed_to_max_total_characters(self):
        store = SessionStore(max_turns=6, max_history_chars=20)
        session_id = store.get_or_create("char_limit")
        store.append_turn(session_id, "Q" * 8, "A" * 8)
        store.append_turn(session_id, "R" * 8, "B" * 8)

        history = store.get_history(session_id)
        self.assertEqual([m["content"] for m in history], ["R" * 8, "B" * 8])
        self.assertLessEqual(sum(len(m["content"]) for m in history), 20)

    def test_individual_messages_are_truncated(self):
        store = SessionStore(max_message_chars=5)
        session_id = store.get_or_create("message_limit")
        store.append_turn(session_id, "question-too-long", "answer-too-long")

        history = store.get_history(session_id)
        self.assertEqual(len(history), 2)
        self.assertTrue(history[0]["content"].startswith("quest"))
        self.assertTrue(history[1]["content"].startswith("answe"))
        self.assertIn("[内容已截断]", history[0]["content"])
        self.assertIn("[内容已截断]", history[1]["content"])

    def test_clear_preserves_session_but_removes_history(self):
        store = SessionStore()
        session_id = store.get_or_create("clear_me")
        store.append_turn(session_id, "问题", "回答")

        self.assertTrue(store.clear(session_id))
        self.assertIn(session_id, store.sessions)
        self.assertEqual(store.get_history(session_id), [])

    def test_delete_removes_session(self):
        store = SessionStore()
        session_id = store.get_or_create("delete_me")
        store.append_turn(session_id, "问题", "回答")

        self.assertTrue(store.delete(session_id))
        self.assertFalse(store.delete(session_id))
        self.assertNotIn(session_id, store.sessions)
        self.assertEqual(store.get_history(session_id), [])

    def test_get_history_returns_a_copy(self):
        store = SessionStore()
        session_id = store.get_or_create("copy_test")
        store.append_turn(session_id, "问题", "回答")

        external_history = store.get_history(session_id)
        external_history[0]["content"] = "被外部修改"

        self.assertEqual(store.get_history(session_id)[0]["content"], "问题")

    def test_invalid_session_id_is_rejected(self):
        store = SessionStore()
        for invalid_id in ("bad id", "../session", "a" * 129, ""):
            with self.subTest(session_id=invalid_id):
                with self.assertRaises(ValueError):
                    store.get_or_create(invalid_id)

    def test_oldest_least_recently_used_session_is_evicted(self):
        store = SessionStore(max_sessions=2)
        first = store.get_or_create("first")
        second = store.get_or_create("second")
        store.get_or_create(first)  # refresh first; second becomes least recent
        third = store.get_or_create("third")

        self.assertIn(first, store.sessions)
        self.assertNotIn(second, store.sessions)
        self.assertIn(third, store.sessions)


class ConversationAgentTests(unittest.TestCase):
    def make_agent(self, *results, session_store=None):
        fake = FakeAgent(results)
        return ConversationAgent(
            agent=fake,
            session_store=session_store or SessionStore(),
        ), fake

    def test_first_question_is_passed_without_history_wrapper(self):
        agent, fake = self.make_agent(make_result("普通回答"))

        result = agent.run("什么是软件工程？")

        self.assertEqual(fake.questions, ["什么是软件工程？"])
        self.assertEqual(result.status, "non_textbook")
        self.assertEqual(result.answer, "普通回答")
        self.assertEqual(result.history_turns, 1)

    def test_follow_up_includes_prior_turn_as_context(self):
        first_result = make_result(
            "第一轮答案",
            tool_trace=successful_kb_trace("E1"),
            citations=[{"evidence_id": "E1"}],
            citation_status="verified",
        )
        second_result = make_result(
            "第二轮答案",
            tool_trace=successful_kb_trace("E2"),
            citations=[{"evidence_id": "E2"}],
            citation_status="verified",
        )
        agent, fake = self.make_agent(first_result, second_result)

        first = agent.run("什么是软件危机？")
        second = agent.run("它有哪些典型表现？", session_id=first.session_id)

        self.assertEqual(first.session_id, second.session_id)
        self.assertIn("第一轮答案", fake.questions[1])
        self.assertIn("它有哪些典型表现？", fake.questions[1])
        self.assertIn("不能将历史回答视为教材证据", fake.questions[1])
        self.assertEqual(second.history_turns, 2)
        self.assertEqual(second.status, "answered")

    def test_conversation_agent_keeps_sessions_isolated(self):
        agent, fake = self.make_agent(
            make_result("A的回答"),
            make_result("B的回答"),
            make_result("A的第二轮回答"),
        )

        first_a = agent.run("A的问题", session_id="session_A")
        first_b = agent.run("B的问题", session_id="session_B")
        second_a = agent.run("A的追问", session_id="session_A")

        self.assertEqual(first_a.session_id, second_a.session_id)
        self.assertNotEqual(first_a.session_id, first_b.session_id)
        self.assertIn("A的回答", fake.questions[2])
        self.assertNotIn("B的回答", fake.questions[2])

    def test_empty_question_is_rejected_before_agent_call(self):
        agent, fake = self.make_agent(make_result())

        for question in ("", "   ", "\n\t"):
            with self.subTest(question=repr(question)):
                with self.assertRaises(ValueError):
                    agent.run(question)

        self.assertEqual(fake.questions, [])

    def test_question_over_2000_characters_is_rejected(self):
        agent, fake = self.make_agent(make_result())

        with self.assertRaises(ValueError):
            agent.run("x" * 2001)

        self.assertEqual(fake.questions, [])

    def test_retrieval_error_is_distinguished_from_no_evidence(self):
        agent, _ = self.make_agent(
            make_result(
                "模型生成的内容不应展示",
                tool_trace=[{
                    "tool": "knowledge_base_search",
                    "ok": False,
                    "error": "backend unavailable",
                }],
            )
        )

        result = agent.run("教材如何定义软件危机？")

        self.assertEqual(result.status, "retrieval_error")
        self.assertIn("检索执行失败", result.answer)
        self.assertNotIn("模型生成的内容不应展示", result.answer)

    def test_successful_search_without_hits_is_no_evidence(self):
        agent, _ = self.make_agent(
            make_result(
                "不应展示的无依据答案",
                tool_trace=successful_kb_trace(),
                citation_status="no_evidence",
            )
        )

        result = agent.run("教材是否提到图1.99？")

        self.assertEqual(result.status, "no_evidence")
        self.assertIn("没有找到", result.answer)
        self.assertIn("当前已发布的知识库", result.answer)
        self.assertIn("不代表尚未入库章节", result.answer)
        self.assertNotIn("不应展示的无依据答案", result.answer)

    def test_successful_search_with_empty_evidence_ids_is_no_evidence(self):
        agent, _ = self.make_agent(
            make_result(
                "不应展示",
                tool_trace=successful_kb_trace(),
                citations=[],
            )
        )

        result = agent.run("教材中有没有这个内容？")
        self.assertEqual(result.status, "no_evidence")

    def test_missing_citation_status_blocks_unverified_answer(self):
        agent, _ = self.make_agent(
            make_result(
                "没有引用的答案",
                tool_trace=successful_kb_trace("E1"),
                citation_status="missing",
            )
        )

        result = agent.run("解释教材概念")
        self.assertEqual(result.status, "insufficient_evidence")
        self.assertNotIn("没有引用的答案", result.answer)

    def test_invalid_citation_status_blocks_unverified_answer(self):
        agent, _ = self.make_agent(
            make_result(
                "带伪造引用的答案",
                tool_trace=successful_kb_trace("E1"),
                citation_status="invalid",
            )
        )

        result = agent.run("解释教材概念")
        self.assertEqual(result.status, "insufficient_evidence")
        self.assertNotIn("带伪造引用的答案", result.answer)

    def test_partial_citation_is_marked_as_partial_evidence(self):
        agent, _ = self.make_agent(
            make_result(
                "部分有依据的回答",
                tool_trace=successful_kb_trace("E1"),
                citations=[{"evidence_id": "E1"}],
                citation_status="partial",
            )
        )

        result = agent.run("解释教材概念")
        self.assertEqual(result.status, "partial_evidence")
        self.assertIn("部分有依据的回答", result.answer)
        self.assertIn("部分内容未能获得完整的教材证据支持", result.answer)

    def test_verified_citations_preserve_answer_and_citations(self):
        citations = [{"evidence_id": "E1", "printed_pages": [1, 2]}]
        usage = {"prompt_tokens": 100, "completion_tokens": 20}
        agent, _ = self.make_agent(
            make_result(
                "经过引用校验的回答",
                tool_trace=successful_kb_trace("E1"),
                citations=citations,
                citation_status="verified",
                usage=usage,
            )
        )

        result = agent.run("什么是软件危机？")
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.answer, "经过引用校验的回答")
        self.assertEqual(result.citation_status, "verified")
        self.assertEqual(result.citations, citations)
        self.assertEqual(result.usage, usage)

    def test_q17_overstrong_subtype_claim_is_corrected(self):
        bad_answer = (
            "性能需求关注定时约束。可用性与可靠性密切相关。"
            "教材在需求分析小结中提到，可用性始终是作为可靠性下的一个方面来讨论的。"
        )
        agent, _ = self.make_agent(
            make_result(
                bad_answer,
                tool_trace=successful_kb_trace("E1"),
                citations=[{"evidence_id": "E1"}],
                citation_status="verified",
            )
        )

        result = agent.run("性能需求和可用性需求有什么区别？")

        self.assertEqual(result.status, "answered")
        self.assertIn("可用性与可靠性密切相关", result.answer)
        self.assertNotIn("可靠性下的一个方面", result.answer)
        self.assertNotIn("可靠性的子属性", result.answer)

    def test_q17_negated_subtype_statement_is_preserved(self):
        correct_answer = "可用性不是可靠性的子属性，而是与可靠性密切相关。"
        agent, _ = self.make_agent(
            make_result(
                correct_answer,
                tool_trace=successful_kb_trace("E1"),
                citations=[{"evidence_id": "E1"}],
                citation_status="verified",
            )
        )

        result = agent.run("性能需求和可用性需求有什么区别？")

        self.assertEqual(result.answer, correct_answer)
        self.assertFalse(_has_availability_reliability_subtype_overclaim(result.answer))

    def test_q17_guard_does_not_modify_unrelated_questions(self):
        answer = "可用性始终是作为可靠性下的一个方面来讨论的。"
        agent, _ = self.make_agent(
            make_result(
                answer,
                tool_trace=successful_kb_trace("E1"),
                citations=[{"evidence_id": "E1"}],
                citation_status="verified",
            )
        )

        result = agent.run("什么是软件危机？")

        self.assertEqual(result.answer, answer)

    def test_course_info_without_knowledge_search_is_non_textbook(self):
        agent, _ = self.make_agent(
            make_result(
                "本课程计划覆盖第1—8章。",
                tool_trace=[{"tool": "course_info", "ok": True}],
            )
        )

        result = agent.run("课程计划覆盖哪些章节？")
        self.assertEqual(result.status, "non_textbook")
        self.assertEqual(result.answer, "本课程计划覆盖第1—8章。")

    def test_session_clear_and_delete_are_exposed(self):
        agent, _ = self.make_agent(make_result("回答"), make_result("新回答"))
        first = agent.run("第一个问题", session_id="manage_session")

        self.assertTrue(agent.clear_session(first.session_id))
        self.assertEqual(agent.get_history(first.session_id), [])

        second = agent.run("第二个问题", session_id=first.session_id)
        self.assertEqual(second.history_turns, 1)
        self.assertTrue(agent.delete_session(first.session_id))
        self.assertFalse(agent.delete_session(first.session_id))

    def test_usage_and_trace_are_returned(self):
        trace = successful_kb_trace("E1")
        usage = {"total_tokens": 123}
        agent, _ = self.make_agent(
            make_result(
                "答案",
                tool_trace=trace,
                citations=[{"evidence_id": "E1"}],
                citation_status="verified",
                usage=usage,
            )
        )

        result = agent.run("问题")
        self.assertEqual(result.tool_trace, trace)
        self.assertEqual(result.usage, usage)

    def test_close_delegates_to_underlying_agent(self):
        agent, fake = self.make_agent()
        agent.close()
        self.assertTrue(fake.closed)


if __name__ == "__main__":
    unittest.main(verbosity=2)

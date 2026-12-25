"""Live regression smoke test for the answer quality fixes.

Runs Q16 and Q17 as real follow-ups in separate sessions, then runs Q20.
This script calls the configured DeepSeek API and incurs a small API cost.
"""
from __future__ import annotations

from app.agent.conversation import (
    ConversationAgent,
    _has_availability_reliability_subtype_overclaim,
)


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _support_blocked(result) -> bool:
    for event in result.tool_trace or []:
        summary = event.get("result_summary") or {}
        check = summary.get("query_support_check") or {}
        if check.get("blocked") is True:
            return True
    return False


def main() -> int:
    agent = ConversationAgent()
    try:
        # Q16: preserve the textbook term "数据源点/终点".
        agent.run(
            "数据流图的四种基本符号分别表示什么？",
            session_id="answer_quality_q16",
        )
        q16 = agent.run(
            "你刚才提到数据流图的四种符号，其中数据存储和外部实体有什么区别？",
            session_id="answer_quality_q16",
        )
        _check(q16.status == "answered", f"Q16 status={q16.status}")
        _check(q16.citation_status == "verified", f"Q16 citation={q16.citation_status}")
        _check("数据源点/终点" in q16.answer, "Q16 did not preserve the textbook term")
        _check("教材明确“并没有把源点/终点称为" not in q16.answer,
               "Q16 repeated the unsupported meta-claim")
        print("Q16: PASS")

        # Q17: availability is closely related to reliability, not defined as its subtype.
        agent.run(
            "需求分析中需要考虑哪些主要类型的需求？",
            session_id="answer_quality_q17",
        )
        q17 = agent.run(
            "你刚才提到的性能需求和可用性需求有什么区别？",
            session_id="answer_quality_q17",
        )
        _check(q17.status == "answered", f"Q17 status={q17.status}")
        _check(q17.citation_status == "verified", f"Q17 citation={q17.citation_status}")
        _check("可用性" in q17.answer and "可靠性密切相关" in q17.answer,
               "Q17 omitted the textbook relationship between availability and reliability")
        # ConversationAgent applies a targeted post-generation guard to this
        # recurring affirmative subtype claim; a negated discussion is allowed.
        _check(not _has_availability_reliability_subtype_overclaim(q17.answer),
               "Q17 still contains an affirmative reliability-subtype claim")
        print("Q17: PASS")

        # Q20: irrelevant nearest neighbours must not become citations.
        q20 = agent.run(
            "教材第1—3章是否提供了使用 LangGraph 编写 ReAct Agent 的完整代码步骤？",
            session_id="answer_quality_q20",
        )
        _check(q20.status == "no_evidence", f"Q20 status={q20.status}")
        _check(q20.citation_status == "no_evidence", f"Q20 citation={q20.citation_status}")
        _check(not q20.citations, "Q20 must not emit irrelevant textbook citations")
        _check(_support_blocked(q20), "Q20 did not activate the named-technology support guard")
        _check("当前已验收的第1—3章知识库" in q20.answer,
               "Q20 answer did not scope the knowledge-boundary statement")
        print("Q20: PASS")

        print("Answer quality live regression: PASS")
        return 0
    finally:
        agent.close()


if __name__ == "__main__":
    raise SystemExit(main())

import unittest

from app.agent import AgentConfig, AgentError, ReActAgent


def assistant_stop(text="完成。"):
    return {"message": {"role": "assistant", "content": text},
            "finish_reason": "stop", "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}


def assistant_tool(*calls):
    return {"message": {"role": "assistant", "content": None,
                         "tool_calls": list(calls)},
            "finish_reason": "tool_calls", "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12}}


def call(call_id, name, arguments):
    return {"id": call_id, "type": "function",
            "function": {"name": name, "arguments": arguments}}


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def complete(self, messages, *, tools=None, tool_choice=None):
        self.requests.append({"messages": [dict(m) for m in messages],
                              "tools": tools, "tool_choice": tool_choice})
        if not self.responses:
            raise AssertionError("No fake response left")
        return self.responses.pop(0)


class ReActAgentTests(unittest.TestCase):
    def test_direct_answer_without_tool(self):
        llm = FakeLLM([assistant_stop("软件工程是一门工程学科。")])
        agent = ReActAgent(llm_client=llm, specs_provider=lambda: [{"type": "function"}],
                           tool_executor=lambda *_: self.fail("tool should not run"))
        result = agent.run("软件工程是什么？")
        self.assertEqual(result.answer, "软件工程是一门工程学科。")
        self.assertEqual(result.tool_trace, [])
        self.assertEqual(result.tool_rounds, 0)
        self.assertEqual(result.usage["total_tokens"], 15)
        self.assertEqual(len(llm.requests), 1)

    def test_one_tool_call_then_final_answer(self):
        llm = FakeLLM([
            assistant_tool(call("call-1", "calculator", '{"expression":"3*6"}')),
            assistant_stop("3×6=18。"),
        ])
        executed = []
        def execute(name, args):
            executed.append((name, args))
            return {"ok": True, "tool_name": name, "data": {"result": 18}, "error": None}
        agent = ReActAgent(llm_client=llm, specs_provider=lambda: [{"type": "function"}], tool_executor=execute)
        result = agent.run("计算3乘以6")
        self.assertEqual(result.answer, "3×6=18。")
        self.assertEqual(executed, [("calculator", '{"expression":"3*6"}')])
        self.assertTrue(result.tool_trace[0]["ok"])
        self.assertEqual(result.tool_rounds, 1)
        self.assertEqual(result.usage["total_tokens"], 27)
        self.assertEqual(llm.requests[1]["messages"][-1]["role"], "tool")

    def test_multiple_tool_calls_in_one_round(self):
        llm = FakeLLM([
            assistant_tool(call("call-1", "course_info", '{"query_type":"coverage"}'),
                           call("call-2", "calculator", '{"expression":"2+2"}')),
            assistant_stop("当前知识库覆盖第1—3章，2+2=4。"),
        ])
        executed = []
        def execute(name, args):
            executed.append(name)
            return {"ok": True, "tool_name": name, "data": {}, "error": None}
        agent = ReActAgent(llm_client=llm, specs_provider=lambda: [{"type": "function"}], tool_executor=execute)
        result = agent.run("查询覆盖范围并计算2+2")
        self.assertEqual(executed, ["course_info", "calculator"])
        self.assertEqual(len(result.tool_trace), 2)
        self.assertEqual(result.tool_rounds, 1)

    def test_iterative_tool_calls_across_rounds(self):
        llm = FakeLLM([
            assistant_tool(call("call-1", "course_info", '{"query_type":"coverage"}')),
            assistant_tool(call("call-2", "knowledge_base_search", '{"query":"软件危机"}')),
            assistant_stop("根据教材检索结果……"),
        ])
        agent = ReActAgent(llm_client=llm, specs_provider=lambda: [{"type": "function"}],
                           tool_executor=lambda name, args: {"ok": True, "tool_name": name, "data": {}, "error": None})
        result = agent.run("先确认覆盖范围，再检索软件危机")
        self.assertEqual(result.tool_rounds, 2)
        self.assertEqual([x["tool_name"] for x in result.tool_trace], ["course_info", "knowledge_base_search"])

    def test_tool_error_is_returned_to_model(self):
        llm = FakeLLM([
            assistant_tool(call("call-1", "knowledge_base_search", '{"query":"图1.99"}')),
            assistant_stop("当前知识库没有找到图1.99。"),
        ])
        def execute(name, args):
            return {"ok": False, "tool_name": name, "data": None,
                    "error": {"code": "not_found", "message": "未找到。"}}
        agent = ReActAgent(llm_client=llm, specs_provider=lambda: [{"type": "function"}], tool_executor=execute)
        result = agent.run("图1.99是什么？")
        self.assertEqual(result.answer, "当前知识库没有找到图1.99。")
        tool_msg = llm.requests[1]["messages"][-1]
        self.assertIn('"ok": false', tool_msg["content"])
        self.assertFalse(result.tool_trace[0]["ok"])

    def test_unknown_tool_is_handled_by_dispatcher(self):
        llm = FakeLLM([
            assistant_tool(call("call-1", "not_registered", "{}")),
            assistant_stop("该工具不可用。"),
        ])
        def execute(name, args):
            return {"ok": False, "tool_name": "unknown", "data": None,
                    "error": {"code": "unknown_tool", "message": "未注册的工具。"}}
        agent = ReActAgent(llm_client=llm, specs_provider=lambda: [{"type": "function"}], tool_executor=execute)
        result = agent.run("测试未知工具")
        self.assertFalse(result.tool_trace[0]["ok"])

    def test_max_rounds_forces_final_answer_without_tools(self):
        llm = FakeLLM([
            assistant_tool(call("call-1", "course_info", '{"query_type":"overview"}')),
            assistant_tool(call("call-2", "course_info", '{"query_type":"coverage"}')),
            assistant_stop("已根据当前工具结果作答。"),
        ])
        agent = ReActAgent(llm_client=llm, config=AgentConfig(max_tool_rounds=2, max_total_tool_calls=8),
                           specs_provider=lambda: [{"type": "function"}],
                           tool_executor=lambda n, a: {"ok": True, "tool_name": n, "data": {}, "error": None})
        result = agent.run("查询课程信息")
        self.assertEqual(result.stop_reason, "max_tool_rounds")
        self.assertEqual(result.answer, "已根据当前工具结果作答。")
        self.assertEqual(llm.requests[-1]["tool_choice"], "none")
        self.assertIsNone(llm.requests[-1]["tools"])

    def test_total_tool_call_limit_returns_error_to_model(self):
        llm = FakeLLM([
            assistant_tool(call("call-1", "calculator", '{"expression":"1+1"}'),
                           call("call-2", "calculator", '{"expression":"2+2"}')),
            assistant_stop("已达到工具调用次数上限，基于已有结果回答。"),
        ])
        executed = []
        def execute(name, args):
            executed.append(args)
            return {"ok": True, "tool_name": name, "data": {"result": 2}, "error": None}
        agent = ReActAgent(llm_client=llm, config=AgentConfig(max_tool_rounds=4, max_total_tool_calls=1),
                           specs_provider=lambda: [{"type": "function"}], tool_executor=execute)
        result = agent.run("做两次计算")
        self.assertEqual(len(executed), 1)
        self.assertEqual(result.stop_reason, "max_total_tool_calls")
        tool_messages = [m for m in llm.requests[-1]["messages"] if m["role"] == "tool"]
        self.assertEqual(len(tool_messages), 2)
        self.assertIn("tool_call_limit", tool_messages[-1]["content"])

    def test_default_tool_registry_and_calculator_dispatch(self):
        llm = FakeLLM([
            assistant_tool(call("call-real-dispatch", "calculator", '{"expression":"3*6"}')),
            assistant_stop("3×6=18。"),
        ])
        agent = ReActAgent(llm_client=llm)
        result = agent.run("计算3乘以6")
        self.assertEqual(result.answer, "3×6=18。")
        self.assertEqual(len(llm.requests[0]["tools"]), 4)
        self.assertEqual(result.tool_trace[0]["tool_name"], "calculator")
        self.assertTrue(result.tool_trace[0]["ok"])

    def test_empty_question_rejected(self):
        agent = ReActAgent(llm_client=FakeLLM([]), specs_provider=lambda: [{"type": "function"}])
        with self.assertRaises(ValueError):
            agent.run("   ")

    def test_invalid_tool_call_shape_rejected(self):
        llm = FakeLLM([assistant_tool({"id": "x", "type": "function", "function": {"name": "x"}})])
        agent = ReActAgent(llm_client=llm, specs_provider=lambda: [{"type": "function"}])
        with self.assertRaises(AgentError):
            agent.run("测试")

    def test_duplicate_tool_call_id_rejected(self):
        llm = FakeLLM([assistant_tool(call("same", "calculator", '{}'), call("same", "calculator", '{}'))])
        agent = ReActAgent(llm_client=llm, specs_provider=lambda: [{"type": "function"}])
        with self.assertRaises(AgentError):
            agent.run("测试")

    def test_config_bounds(self):
        with self.assertRaises(ValueError):
            AgentConfig(max_tool_rounds=0)
        with self.assertRaises(ValueError):
            AgentConfig(max_total_tool_calls=25)


    def test_knowledge_answer_receives_verified_citation(self):
        hit = {
            "chunk_id": "ch1_p01-02_body_text_0002", "chunk_type": "body_text",
            "source_title": "软件工程导论（第6版）", "source_author": "张海藩、牟永敏",
            "chapter_no": 1, "chapter_title": "软件工程学概述",
            "section_id": "1.1.1", "section_title": "软件危机的介绍",
            "printed_pages": [1, 2], "printed_page_start": 1, "printed_page_end": 2,
            "text": "软件危机是指在计算机软件的开发和维护过程中所遇到的一系列严重问题。",
            "retrieval_method": "dense",
        }
        llm = FakeLLM([
            assistant_tool(call("call-evidence", "knowledge_base_search", '{"query":"什么是软件危机"}')),
            assistant_stop("软件危机是软件开发和维护过程中遇到的一系列严重问题。【E1】"),
        ])
        agent = ReActAgent(
            llm_client=llm,
            specs_provider=lambda: [{"type": "function"}],
            tool_executor=lambda *_: {"ok": True, "tool_name": "knowledge_base_search",
                                      "data": {"hits": [hit]}, "error": None},
        )
        result = agent.run("什么是软件危机？")
        self.assertEqual(result.citation_status, "verified")
        self.assertEqual(result.answer, "软件危机是软件开发和维护过程中遇到的一系列严重问题。【1】")
        self.assertEqual(result.citations[0]["chunk_id"], hit["chunk_id"])
        self.assertIn("印刷页1—2", result.citations[0]["label"])
        self.assertEqual(result.tool_trace[0]["evidence_ids"], ["E1"])
        tool_message = llm.requests[1]["messages"][-1]
        self.assertIn('"evidence_id": "E1"', tool_message["content"])

    def test_knowledge_answer_without_citation_fails_closed(self):
        hit = {
            "chunk_id": "chunk-uncited", "chunk_type": "body_text",
            "source_title": "软件工程导论（第6版）", "chapter_no": 1,
            "chapter_title": "软件工程学概述", "printed_pages": [1],
            "text": "教材证据。",
        }
        llm = FakeLLM([
            assistant_tool(call("call-uncited", "knowledge_base_search", '{"query":"教材问题"}')),
            assistant_stop("这是没有引用标记的教材答案。"),
        ])
        agent = ReActAgent(llm_client=llm, specs_provider=lambda: [{"type": "function"}],
                           tool_executor=lambda *_: {"ok": True, "tool_name": "knowledge_base_search",
                                                     "data": {"hits": [hit]}, "error": None})
        result = agent.run("教材问题")
        self.assertEqual(result.citation_status, "missing")
        self.assertIn("暂不输出答案正文", result.answer)
        self.assertEqual(result.citations, [])

    def test_knowledge_answer_with_fabricated_evidence_id_fails_closed(self):
        hit = {
            "chunk_id": "chunk-real", "chunk_type": "body_text",
            "source_title": "软件工程导论（第6版）", "chapter_no": 1,
            "chapter_title": "软件工程学概述", "printed_pages": [1],
            "text": "教材证据。",
        }
        llm = FakeLLM([
            assistant_tool(call("call-invalid-cite", "knowledge_base_search", '{"query":"教材问题"}')),
            assistant_stop("结论。【E99】"),
        ])
        agent = ReActAgent(llm_client=llm, specs_provider=lambda: [{"type": "function"}],
                           tool_executor=lambda *_: {"ok": True, "tool_name": "knowledge_base_search",
                                                     "data": {"hits": [hit]}, "error": None})
        result = agent.run("教材问题")
        self.assertEqual(result.citation_status, "invalid")
        self.assertIn("暂不输出答案正文", result.answer)



    def test_unmatched_named_technology_rejects_nearest_neighbor_hits(self):
        hit = {
            "chunk_id": "irrelevant-neighbour", "chunk_type": "body_text",
            "source_title": "软件工程导论（第6版）", "source_author": "张海藩、牟永敏",
            "chapter_no": 2, "chapter_title": "可行性研究",
            "section_id": "2.6.1", "section_title": "成本估计",
            "printed_pages": [50], "printed_page_start": 50, "printed_page_end": 50,
            "text": "软件开发成本估计的表格与步骤。",
            "retrieval_method": "dense",
        }
        blocked_result = {
            "ok": True,
            "tool_name": "knowledge_base_search",
            "data": {
                "hits": [hit],
                "query_support_check": {
                    "applied": True, "available": True, "blocked": True,
                    "technical_anchors": ["LangGraph", "ReAct"],
                    "matched_anchors": [],
                    "missing_anchors": ["LangGraph", "ReAct"],
                },
            },
            "error": None,
        }
        llm = FakeLLM([
            assistant_tool(call(
                "call-negative-control", "knowledge_base_search",
                '{"query":"LangGraph ReAct Agent 完整代码步骤"}'
            )),
            assistant_stop("教材没有提供这些代码步骤。【E1】"),
        ])
        agent = ReActAgent(
            llm_client=llm,
            specs_provider=lambda: [{"type": "function"}],
            tool_executor=lambda *_: blocked_result,
        )
        result = agent.run("教材是否提供LangGraph编写ReAct Agent的完整代码步骤？")
        self.assertEqual(result.citation_status, "no_evidence")
        self.assertEqual(result.citations, [])
        self.assertEqual(result.evidence_count, 0)
        self.assertEqual(result.tool_trace[0]["evidence_ids"], [])
        self.assertIn("当前已发布的知识库", result.answer)


    def test_system_prompt_contains_evidence_and_textbook_term_guards(self):
        from app.agent.prompts import SYSTEM_PROMPT
        self.assertIn("query_support_check.blocked=true", SYSTEM_PROMPT)
        self.assertIn("数据源点/终点", SYSTEM_PROMPT)
        self.assertIn("不得把可用性进一步断言为可靠性的子属性", SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()

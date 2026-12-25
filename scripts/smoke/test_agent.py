"""Live end-to-end test: DeepSeek -> local tools -> evidence-backed answer."""
from app.agent import ReActAgent
from app.llm import LLMError


def main() -> None:
    agent = None
    try:
        agent = ReActAgent()
        question = "请根据《软件工程导论（第6版）》教材，简要解释什么是软件危机，并说明教材出处。"
        print("Question:", question)
        result = agent.run(question)
        print("\nAnswer:\n", result.answer)
        print("\nCitation status:", result.citation_status)
        print("Evidence count:", result.evidence_count)
        print("\nVerified textbook citations:")
        for citation in result.citations:
            print(f"- {citation['label']}")
            print(f"  chunk_id={citation['chunk_id']} evidence_id={citation['evidence_id']}")
            if citation.get("image_path"):
                print(f"  image_path={citation['image_path']}")
        for warning in result.citation_warnings:
            print("Citation warning:", warning)
        print("\nTool trace:")
        for item in result.tool_trace:
            print(f"- round={item['round']} tool={item['tool_name']} ok={item['ok']} "
                  f"error={item['error_code']} evidence_ids={item.get('evidence_ids', [])}")
        print("\nUsage:", result.usage)
        if not any(x["tool_name"] == "knowledge_base_search" and x["ok"] for x in result.tool_trace):
            raise RuntimeError("知识库检索工具没有成功执行。")
        if not result.answer:
            raise RuntimeError("Agent 未返回最终答案。")
        if result.citation_status != "verified" or not result.citations:
            raise RuntimeError(f"引用未通过验证：{result.citation_status}。")
        if any(not c.get("chunk_id") or not c.get("printed_pages") or not c.get("label")
               for c in result.citations):
            raise RuntimeError("引用缺少可回溯的教材元数据。")
        print("\nEvidence-backed Agent smoke test: PASS")
    except LLMError as exc:
        print("Evidence-backed Agent smoke test: FAIL")
        print(str(exc))
        raise SystemExit(1) from None
    finally:
        if agent is not None:
            agent.close()


if __name__ == "__main__":
    main()

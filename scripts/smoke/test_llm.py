"""Real official API smoke test; run from the project root with -m."""
from __future__ import annotations

import json

from app.llm import LLMClient, LLMError


def main() -> int:
    client = None
    try:
        client = LLMClient()
        print(f"Model: {client.config.model}; official API; thinking disabled")
        result = client.complete([{"role": "user", "content": "请用一句中文解释软件工程。"}])
        if result["finish_reason"] != "stop":
            raise LLMError("中文问答测试未正常结束。")
        print("Chat: PASS")
        print(result["message"]["content"])
        print("Usage:", result["usage"])

        # Protocol probe only. The real calculator is implemented in step 2.
        tool = {"type": "function", "function": {
            "name": "smoke_multiply", "description": "将两个整数相乘。仅供接口连通性测试。",
            "parameters": {"type": "object", "properties": {
                "a": {"type": "integer"}, "b": {"type": "integer"}},
                "required": ["a", "b"], "additionalProperties": False}}}
        messages = [{"role": "user", "content": "调用工具计算 3×6，再给出结果。"}]
        first = client.complete(messages, tools=[tool], tool_choice={"type": "function",
                                "function": {"name": "smoke_multiply"}})
        calls = first["message"].get("tool_calls", [])
        if len(calls) != 1 or calls[0]["function"]["name"] != "smoke_multiply":
            raise LLMError("工具调用测试未返回预期的唯一工具。")
        call = calls[0]
        try:
            args = json.loads(call["function"]["arguments"])
        except (TypeError, ValueError):
            raise LLMError("工具参数不是合法 JSON。") from None
        if not isinstance(args, dict) or set(args) != {"a", "b"} or any(
            type(args[k]) is not int for k in ("a", "b")
        ) or sorted(args.values()) != [3, 6]:
            raise LLMError("工具调用参数校验失败。")
        messages += [first["message"], {"role": "tool", "tool_call_id": call["id"],
                     "content": json.dumps({"result": args["a"] * args["b"]})}]
        second = client.complete(messages, tools=[tool], tool_choice="none")
        if second["finish_reason"] != "stop" or "18" not in (second["message"]["content"] or ""):
            raise LLMError("工具结果回传测试未得到预期答案18。")
        print("Function Calling: PASS")
        print("Tool result round trip: PASS")
        print(second["message"]["content"])
        print("DeepSeek smoke test: PASS")
        return 0
    except LLMError as exc:
        print(f"FAIL: {exc}")
        return 1
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())

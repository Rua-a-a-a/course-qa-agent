"""Interactive command-line client for the multi-turn course QA Agent.

Run from the project root with:
    python -m scripts.chat
"""
from __future__ import annotations

import argparse
from time import perf_counter
from typing import Callable

from app.agent.conversation import ConversationAgent
from app.agent.runner import AgentError
from app.agent.trace import TraceLogger
from app.llm import LLMError


HELP_TEXT = """可用命令：
  /help     显示帮助
  /history  查看当前会话的对话历史
  /clear    清空当前会话历史，但保留会话 ID
  /new      开始一个新会话
  /trace    查看最近一条本地执行 Trace
  /exit     退出（也可使用 /quit）
直接输入问题即可向课程知识库问答 Agent 提问。"""


def _safe_error_message(error: BaseException) -> str:
    if isinstance(error, (AgentError, LLMError)):
        return str(error)
    if isinstance(error, ValueError):
        return "输入或返回结果格式无效，请检查问题或本地配置。"
    return "发生未预期错误，请检查本地服务配置。为避免泄露底层请求信息，未展示异常详情。"


def _show_history(conversation: ConversationAgent, session_id: str | None, output: Callable[[str], None]) -> None:
    if not session_id:
        output("当前还没有创建会话。")
        return
    history = conversation.get_history(session_id)
    if not history:
        output("当前会话没有历史记录。")
        return
    for item in history:
        role = "学生" if item.get("role") == "user" else "Agent"
        output(f"{role}：{item.get('content', '')}")


def _show_trace(trace_logger: TraceLogger | None, output: Callable[[str], None]) -> None:
    if trace_logger is None:
        output("Trace 日志已关闭。")
        return
    records = trace_logger.read_recent(1)
    if not records:
        output("尚无 Trace 记录。")
        return
    record = records[-1]
    output(f"事件：{record.get('event')} | 时间：{record.get('timestamp_utc')}")
    if record.get("event") == "conversation_error":
        output(f"异常类型：{record.get('error_type')}")
        return
    output(
        "状态：{status} | 引用：{citation_status} | 耗时：{elapsed} ms | Token：{tokens}".format(
            status=record.get("status"),
            citation_status=record.get("citation_status"),
            elapsed=record.get("elapsed_ms"),
            tokens=record.get("usage", {}).get("total_tokens", "未记录"),
        )
    )
    for tool in record.get("tools", []):
        state = "成功" if tool.get("ok") else "失败"
        output(
            f"  第{tool.get('round') or '-'}轮 {tool.get('tool_name')}：{state}，"
            f"耗时 {tool.get('duration_ms')} ms，证据 {','.join(tool.get('evidence_ids', [])) or '无'}"
        )


def _show_result(result, output: Callable[[str], None]) -> None:
    output("\nAgent：")
    output(result.answer)
    citations = result.citations or []
    if citations:
        output("\n教材出处：")
        for citation in citations:
            label = citation.get("label") if isinstance(citation, dict) else None
            if label:
                output(f"  {label}")
    usage = result.usage or {}
    tools = result.tool_trace or []
    output(
        "\n状态：{status} | 引用校验：{citation} | 历史轮数：{turns} | 工具调用：{tools}".format(
            status=result.status,
            citation=result.citation_status or "不需要",
            turns=result.history_turns,
            tools=len(tools),
        )
    )
    if usage:
        output(
            "Token：输入 {prompt} / 输出 {completion} / 合计 {total}".format(
                prompt=usage.get("prompt_tokens", "-"),
                completion=usage.get("completion_tokens", "-"),
                total=usage.get("total_tokens", "-"),
            )
        )
    for event in tools:
        if not isinstance(event, dict):
            continue
        state = "成功" if event.get("ok") else "失败"
        output(
            f"工具：{event.get('tool_name', event.get('tool', 'unknown'))} {state}"
            f" | 耗时 {event.get('duration_ms', '-')} ms"
            f" | 证据 {','.join(event.get('evidence_ids', [])) or '无'}"
        )


def run_chat(
    conversation: ConversationAgent,
    trace_logger: TraceLogger | None,
    *,
    input_fn: Callable[[str], str],
    output: Callable[[str], None] = print,
    initial_session_id: str | None = None,
) -> int:
    session_id = initial_session_id
    output("《软件工程导论（第6版）》课程知识库问答 Agent")
    output("输入 /help 查看命令；输入 /exit 退出。")

    while True:
        try:
            line = input_fn("\n你> ")
        except EOFError:
            output("\n收到输入结束信号，退出会话。")
            break
        except KeyboardInterrupt:
            output("\n已中断，退出会话。")
            break

        if not isinstance(line, str):
            output("请输入文本问题或命令。")
            continue
        question = line.strip()
        if not question:
            continue

        if question in ("/exit", "/quit"):
            output("已退出。")
            break
        if question == "/help":
            output(HELP_TEXT)
            continue
        if question == "/history":
            _show_history(conversation, session_id, output)
            continue
        if question == "/clear":
            if session_id and conversation.clear_session(session_id):
                output("当前会话历史已清空，会话 ID 保留。")
            else:
                output("当前没有可清空的会话历史。")
            continue
        if question == "/new":
            session_id = None
            output("已切换为新会话；下一条问题将创建新的 Session ID。")
            continue
        if question == "/trace":
            _show_trace(trace_logger, output)
            continue
        if question.startswith("/"):
            output("未知命令。输入 /help 查看可用命令。")
            continue

        started = perf_counter()
        try:
            result = conversation.run(question, session_id=session_id)
            elapsed_ms = (perf_counter() - started) * 1000
            session_id = result.session_id
            if trace_logger is not None:
                try:
                    trace_logger.record_turn(
                        question=question,
                        result=result,
                        session_id=session_id,
                        elapsed_ms=elapsed_ms,
                    )
                except OSError:
                    output("警告：答案已生成，但本地 Trace 文件写入失败。")
            output(f"\nSession ID：{session_id}")
            _show_result(result, output)
        except Exception as error:
            elapsed_ms = (perf_counter() - started) * 1000
            if trace_logger is not None:
                try:
                    trace_logger.record_error(
                        question=question,
                        error=error,
                        session_id=session_id,
                        elapsed_ms=elapsed_ms,
                    )
                except OSError:
                    output("警告：本地 Trace 文件写入失败。")
            output(f"本轮处理失败：{_safe_error_message(error)}")

    return 0


def main(
    argv: list[str] | None = None,
    *,
    conversation_factory=None,
    trace_factory=None,
    input_fn=None,
    output=None,
) -> int:
    parser = argparse.ArgumentParser(description="课程知识库问答 Agent 交互终端")
    parser.add_argument("--session-id", default=None, help="恢复指定的内存会话 ID（仅当前进程有效）")
    parser.add_argument("--trace-file", default=None, help="Trace JSONL 文件路径；默认 logs/agent_trace.jsonl")
    parser.add_argument("--no-trace", action="store_true", help="关闭本地 Trace 记录")
    args = parser.parse_args(argv)

    factory = conversation_factory or ConversationAgent
    logger_factory = trace_factory or TraceLogger
    output_fn = output or print
    input_callback = input_fn or input

    try:
        conversation = factory()
    except Exception as error:
        output_fn(f"Agent 启动失败：{_safe_error_message(error)}")
        return 2

    logger = None
    if not args.no_trace:
        try:
            logger = logger_factory(args.trace_file) if args.trace_file else logger_factory()
        except Exception as error:
            output_fn(f"警告：Trace 初始化失败，将在不记录 Trace 的情况下继续。({type(error).__name__})")

    try:
        return run_chat(
            conversation,
            logger,
            input_fn=input_callback,
            output=output_fn,
            initial_session_id=args.session_id,
        )
    finally:
        close = getattr(conversation, "close", None)
        if callable(close):
            close()


if __name__ == "__main__":
    raise SystemExit(main())

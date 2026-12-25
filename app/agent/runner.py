"""A small, bounded ReAct loop for DeepSeek Chat Completions Function Calling."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from time import perf_counter
from dataclasses import dataclass, field
from typing import Any, Callable

from app.llm import LLMClient
from app.tools import execute_tool, tool_specs
from .prompts import SYSTEM_PROMPT
from app.tools.current_time import TIME_TOOL_PROMPT, OFFSETS, CurrentTimeResult
from .citations import EvidenceCatalog


class AgentError(RuntimeError):
    """Safe orchestration error suitable for CLI display."""


@dataclass(frozen=True)
class AgentConfig:
    max_tool_rounds: int = 5
    max_total_tool_calls: int = 8

    def __post_init__(self) -> None:
        if not 1 <= self.max_tool_rounds <= 12:
            raise ValueError("max_tool_rounds 必须为1—12。")
        if not 1 <= self.max_total_tool_calls <= 24:
            raise ValueError("max_total_tool_calls 必须为1—24。")


@dataclass
class AgentResult:
    answer: str
    tool_trace: list[dict[str, Any]] = field(default_factory=list)
    tool_rounds: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    stop_reason: str = "completed"
    citations: list[dict[str, Any]] = field(default_factory=list)
    citation_status: str = "not_required"
    citation_warnings: list[str] = field(default_factory=list)
    evidence_count: int = 0
    duration_ms: float = 0.0


class ReActAgent:
    """One-question ReAct runner. Cross-turn memory is intentionally deferred."""

    def __init__(
        self,
        llm_client: Any | None = None,
        *,
        config: AgentConfig | None = None,
        specs_provider: Callable[[], list[dict]] | None = None,
        tool_executor: Callable[[str, str | dict], dict] | None = None,
    ) -> None:
        self.llm = llm_client or LLMClient()
        self.config = config or AgentConfig()
        self._specs_provider = specs_provider or tool_specs
        self._tool_executor = tool_executor or execute_tool

    @staticmethod
    def _add_usage(total: dict[str, int], usage: dict | None) -> None:
        if not isinstance(usage, dict):
            return
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = usage.get(key)
            if isinstance(value, int) and value >= 0:
                total[key] = total.get(key, 0) + value

    @staticmethod
    def _tool_message(tool_call_id: str, result: dict) -> dict:
        try:
            content = json.dumps(result, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            content = json.dumps({
                "ok": False,
                "tool_name": "unknown",
                "data": None,
                "error": {"code": "invalid_tool_result", "message": "工具返回了不可序列化的数据。"},
            }, ensure_ascii=False)
        return {"role": "tool", "tool_call_id": tool_call_id, "content": content}

    @staticmethod
    def _validate_tool_call(call: dict, seen_ids: set[str]) -> tuple[str, str, str]:
        if not isinstance(call, dict):
            raise AgentError("模型返回了格式无效的工具调用。")
        call_id = call.get("id")
        function = call.get("function")
        if not isinstance(call_id, str) or not call_id.strip() or call_id in seen_ids:
            raise AgentError("模型返回的工具调用编号缺失或重复。")
        if not isinstance(function, dict):
            raise AgentError("模型返回的工具调用缺少 function 信息。")
        name = function.get("name")
        arguments = function.get("arguments")
        if not isinstance(name, str) or not name.strip():
            raise AgentError("模型返回的工具名称无效。")
        if not isinstance(arguments, (str, dict)):
            raise AgentError("模型返回的工具参数格式无效。")
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments, ensure_ascii=False)
        seen_ids.add(call_id)
        return call_id, name, arguments

    @staticmethod
    def _parse_tool_arguments(arguments: str | dict) -> dict:
        if isinstance(arguments, dict):
            return arguments
        if isinstance(arguments, str) and len(arguments) <= 8192:
            try:
                value = json.loads(arguments)
                return value if isinstance(value, dict) else {}
            except (ValueError, TypeError, RecursionError):
                return {}
        return {}

    @classmethod
    def _arguments_summary(cls, name: str, arguments: str | dict) -> dict:
        """Return an allow-listed summary; never persist raw user/model arguments."""
        values = cls._parse_tool_arguments(arguments)
        if name == "knowledge_base_search":
            query = values.get("query")
            query = query if isinstance(query, str) else ""
            return {
                "query_chars": len(query),
                "query_sha256": hashlib.sha256(query.encode("utf-8")).hexdigest()[:16],
                "top_k": values.get("top_k") if type(values.get("top_k")) is int else None,
                "chapter_filter": values.get("chapter_filter") if type(values.get("chapter_filter")) is int else None,
                "chunk_type": values.get("chunk_type") if values.get("chunk_type") in ("body_text", "visual_asset") else None,
            }
        if name == "course_info":
            query_type = values.get("query_type")
            return {"query_type": query_type if query_type in ("overview", "textbook", "coverage", "chapters") else None}
        if name == "current_time":
            zone = values.get("timezone", "Asia/Shanghai")
            return {"timezone": zone if isinstance(zone,str) and zone in OFFSETS else None}
        if name == "calculator":
            expression = values.get("expression")
            expression = expression if isinstance(expression, str) else ""
            return {
                "expression_chars": len(expression),
                "expression_sha256": hashlib.sha256(expression.encode("utf-8")).hexdigest()[:16],
            }
        raw = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False, default=str)
        return {"argument_chars": len(raw), "argument_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]}

    @staticmethod
    def _result_summary(name: str, result: dict) -> dict:
        if not isinstance(result, dict) or not result.get("ok"):
            error = result.get("error") if isinstance(result, dict) else None
            return {"error_code": error.get("code") if isinstance(error, dict) else "invalid_tool_result"}

        data = result.get("data")
        if not isinstance(data, dict):
            return {}
        if name == "knowledge_base_search":
            hits = data.get("hits") if isinstance(data.get("hits"), list) else []
            hit_summaries = []
            for hit in hits[:20]:
                if not isinstance(hit, dict):
                    continue
                hit_summaries.append({
                    "chunk_id": hit.get("chunk_id"),
                    "evidence_id": hit.get("evidence_id"),
                    "printed_pages": hit.get("printed_pages") if isinstance(hit.get("printed_pages"), list) else [],
                    "retrieval_method": hit.get("retrieval_method"),
                    "asset_no": hit.get("asset_no"),
                })
            support_check = data.get("query_support_check")
            support_summary = None
            if isinstance(support_check, dict):
                support_summary = {
                    "applied": bool(support_check.get("applied")),
                    "blocked": bool(support_check.get("blocked")),
                    "missing_anchors": [
                        x for x in (support_check.get("missing_anchors") or [])
                        if isinstance(x, str)
                    ][:10],
                }
            return {
                "result_count": data.get("result_count", len(hits)),
                "hits": hit_summaries,
                "requested_asset_numbers": data.get("requested_asset_numbers", []),
                "missing_asset_numbers": data.get("missing_asset_numbers", []),
                "query_support_check": support_summary,
            }
        if name == "course_info":
            coverage = data.get("coverage") if isinstance(data.get("coverage"), dict) else {}
            return {
                "query_type": data.get("query_type"),
                "course_name": data.get("course_name"),
                "planned_chapters": coverage.get("planned_chapters", []),
                "accepted_corpus_chapters": coverage.get("accepted_corpus_chapters", []),
            }
        if name == "current_time":
            try:
                return CurrentTimeResult.model_validate(data).model_dump()
            except ValueError:
                return {"result_type":"invalid_time_result"}
        if name == "calculator":
            value = data.get("result")
            if type(value) in (int, float) and abs(value) <= 10**100:
                return {"result": value}
            return {"result_type": type(value).__name__}
        return {"returned_fields": sorted(str(key) for key in data.keys())[:30]}

    @classmethod
    def _trace_entry(cls, round_no: int, call_id: str, name: str,
                     arguments: str | dict, result: dict, duration_ms: float) -> dict:
        error = result.get("error") if isinstance(result, dict) else None
        data = result.get("data") if isinstance(result, dict) else None
        hits = data.get("hits") if isinstance(data, dict) else None
        evidence_ids = [h.get("evidence_id") for h in hits if isinstance(h, dict) and h.get("evidence_id")] if isinstance(hits, list) else []
        return {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "round": round_no,
            "tool_call_id": call_id,
            "tool_name": name,
            "ok": bool(isinstance(result, dict) and result.get("ok")),
            "duration_ms": round(max(0.0, duration_ms), 3),
            "arguments_summary": cls._arguments_summary(name, arguments),
            "result_summary": cls._result_summary(name, result),
            "error_code": error.get("code") if isinstance(error, dict) else None,
            "evidence_ids": evidence_ids,
        }

    def run(self, question: str) -> AgentResult:
        """Run a bounded tool loop for one user question and return the final answer."""
        if not isinstance(question, str) or not question.strip():
            raise ValueError("问题不能为空。")
        question = question.strip()
        run_started = perf_counter()
        messages: list[dict] = [
            {"role": "system", "content": SYSTEM_PROMPT + "\n" + TIME_TOOL_PROMPT},
            {"role": "user", "content": question},
        ]
        specs = self._specs_provider()
        if not isinstance(specs, list) or not specs:
            raise AgentError("工具列表为空或格式无效。")

        usage: dict[str, int] = {}
        trace: list[dict[str, Any]] = []
        evidence_catalog = EvidenceCatalog()
        seen_ids: set[str] = set()
        total_calls = 0
        tool_rounds = 0
        stop_reason = "completed"

        for round_no in range(1, self.config.max_tool_rounds + 1):
            completion = self.llm.complete(messages, tools=specs)
            if not isinstance(completion, dict) or not isinstance(completion.get("message"), dict):
                raise AgentError("LLM 返回结构无效。")
            self._add_usage(usage, completion.get("usage"))
            assistant_message = completion["message"]
            finish_reason = completion.get("finish_reason")
            calls = assistant_message.get("tool_calls") or []

            if finish_reason == "stop":
                answer = assistant_message.get("content")
                if not isinstance(answer, str) or not answer.strip():
                    raise AgentError("模型结束了回答，但没有返回文本内容。")
                citation_result = evidence_catalog.finalize(answer)
                return AgentResult(
                    answer=citation_result.answer, tool_trace=trace,
                    tool_rounds=tool_rounds, usage=usage,
                    stop_reason=stop_reason, citations=citation_result.citations,
                    citation_status=citation_result.status,
                    citation_warnings=citation_result.warnings,
                    evidence_count=citation_result.evidence_count,
                    duration_ms=round((perf_counter() - run_started) * 1000, 3),
                )
            if finish_reason != "tool_calls" or not calls:
                raise AgentError("模型返回了不支持的结束状态。")

            # Preserve the exact assistant tool-call message required by the API protocol.
            messages.append(assistant_message)
            tool_rounds += 1
            for call in calls:
                call_id, name, arguments = self._validate_tool_call(call, seen_ids)
                total_calls += 1
                tool_started = perf_counter()
                if total_calls > self.config.max_total_tool_calls:
                    result = {
                        "ok": False, "tool_name": name, "data": None,
                        "error": {"code": "tool_call_limit", "message": "本轮问题的工具调用次数已达到上限。"},
                    }
                    stop_reason = "max_total_tool_calls"
                else:
                    result = self._tool_executor(name, arguments)
                if not isinstance(result, dict):
                    result = {
                        "ok": False, "tool_name": name, "data": None,
                        "error": {"code": "invalid_tool_result", "message": "工具返回格式无效。"},
                    }
                if name == "knowledge_base_search":
                    result = evidence_catalog.annotate_tool_result(result)
                messages.append(self._tool_message(call_id, result))
                trace.append(self._trace_entry(
                    tool_rounds, call_id, name, arguments, result,
                    (perf_counter() - tool_started) * 1000,
                ))

            if stop_reason == "max_total_tool_calls":
                break
        else:
            stop_reason = "max_tool_rounds"

        # Stop tool use and request a final user-facing answer from the evidence collected so far.
        final_completion = self.llm.complete(messages, tool_choice="none")
        if not isinstance(final_completion, dict) or not isinstance(final_completion.get("message"), dict):
            raise AgentError("达到工具调用上限后，LLM 未返回有效的最终回答。")
        self._add_usage(usage, final_completion.get("usage"))
        final_message = final_completion["message"]
        answer = final_message.get("content")
        if not isinstance(answer, str) or not answer.strip() or final_completion.get("finish_reason") != "stop":
            raise AgentError("达到工具调用上限后，模型仍未生成最终文本回答。")
        citation_result = evidence_catalog.finalize(answer)
        return AgentResult(
            answer=citation_result.answer, tool_trace=trace,
            tool_rounds=tool_rounds, usage=usage,
            stop_reason=stop_reason, citations=citation_result.citations,
            citation_status=citation_result.status,
            citation_warnings=citation_result.warnings,
            evidence_count=citation_result.evidence_count,
            duration_ms=round((perf_counter() - run_started) * 1000, 3),
        )

    def close(self) -> None:
        close = getattr(self.llm, "close", None)
        if callable(close):
            close()

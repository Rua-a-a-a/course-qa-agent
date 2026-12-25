"""Local, privacy-conscious JSONL tracing for course QA conversations.

Trace records deliberately omit raw questions, answers, prompts, tool arguments,
API credentials and SDK payloads. Tool parameters are summarized in ReActAgent.
"""
from __future__ import annotations

import hashlib
import json
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from app.tools.current_time import OFFSETS, CurrentTimeResult

ROOT = Path(__file__).resolve().parents[2]


def _value(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _nonnegative_ints(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    return {
        key: item
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        if type(item := value.get(key)) is int and item >= 0
    }


def _safe_session_id(value: Any) -> str | None:
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        return None
    return value if all(char.isalnum() or char in "_-" for char in value) else None


class TraceLogger:
    """Append one compact, JSON-safe audit record per conversation turn."""

    _lock = threading.RLock()

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else ROOT / "logs" / "agent_trace.jsonl"

    @staticmethod
    def _safe_arguments_summary(value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {}
        safe: dict[str, Any] = {}
        for key in ("query_chars", "expression_chars", "argument_chars", "top_k", "chapter_filter"):
            item = value.get(key)
            if type(item) is int and 0 <= item <= 100000:
                safe[key] = item
        for key in ("query_sha256", "expression_sha256", "argument_sha256"):
            item = value.get(key)
            if isinstance(item, str) and len(item) <= 64 and all(c in "0123456789abcdef" for c in item.lower()):
                safe[key] = item
        zone = value.get("timezone")
        if isinstance(zone,str) and zone in OFFSETS:
            safe["timezone"] = zone
        for key in ("chunk_type", "query_type"):
            item = value.get(key)
            if item in ("body_text", "visual_asset", "overview", "textbook", "coverage", "chapters"):
                safe[key] = item
        return safe

    @staticmethod
    def _safe_result_summary(value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {}
        safe: dict[str, Any] = {}
        if "datetime" in value:
            try:
                time_fields = {k:value[k] for k in ("timezone","datetime","weekday")}
                safe.update(CurrentTimeResult.model_validate(time_fields).model_dump())
            except (KeyError,ValueError):
                pass
        for key in ("result_count",):
            item = value.get(key)
            if type(item) is int and 0 <= item <= 100000:
                safe[key] = item
        for key in ("query_type",):
            item = value.get(key)
            if item in ("overview", "textbook", "coverage", "chapters"):
                safe[key] = item
        for key in ("course_name", "result_type", "error_code"):
            item = value.get(key)
            if isinstance(item, str) and len(item) <= 100:
                safe[key] = item
        result = value.get("result")
        if type(result) in (int, float) and abs(result) <= 10**100:
            safe["result"] = result
        for key in ("planned_chapters", "accepted_corpus_chapters", "requested_asset_numbers", "missing_asset_numbers", "returned_fields"):
            items = value.get(key)
            if isinstance(items, list):
                safe[key] = [x for x in items[:30] if type(x) is int or (isinstance(x, str) and len(x) <= 100)]
        hits = value.get("hits")
        if isinstance(hits, list):
            safe_hits = []
            for hit in hits[:20]:
                if not isinstance(hit, dict):
                    continue
                item: dict[str, Any] = {}
                for key in ("chunk_id", "evidence_id", "retrieval_method", "asset_no"):
                    value_item = hit.get(key)
                    if isinstance(value_item, str) and len(value_item) <= 160:
                        item[key] = value_item
                pages = hit.get("printed_pages")
                if isinstance(pages, list):
                    item["printed_pages"] = [x for x in pages[:20] if type(x) is int and 0 < x < 100000]
                safe_hits.append(item)
            safe["hits"] = safe_hits
        return safe

    @classmethod
    def _safe_tool_event(cls, event: Any) -> dict[str, Any]:
        if not isinstance(event, dict):
            return {"tool_name": "unknown", "ok": False}
        tool_name = event.get("tool_name", event.get("tool", "unknown"))
        safe = {
            "timestamp_utc": event.get("timestamp_utc")[:40] if isinstance(event.get("timestamp_utc"), str) else None,
            "round": event.get("round") if type(event.get("round")) is int and event.get("round") >= 0 else None,
            "tool_call_id": event.get("tool_call_id")[:128] if isinstance(event.get("tool_call_id"), str) else None,
            "tool_name": tool_name[:80] if isinstance(tool_name, str) else "unknown",
            "ok": bool(event.get("ok")),
            "duration_ms": round(max(0.0, event.get("duration_ms")), 3) if type(event.get("duration_ms")) in (int, float) else None,
            "arguments_summary": cls._safe_arguments_summary(event.get("arguments_summary")),
            "result_summary": cls._safe_result_summary(event.get("result_summary")),
            "error_code": event.get("error_code")[:80] if isinstance(event.get("error_code"), str) else None,
            "evidence_ids": [x[:32] for x in event.get("evidence_ids", []) if isinstance(x, str)][:50]
            if isinstance(event.get("evidence_ids", []), list) else [],
        }
        return safe

    @staticmethod
    def _safe_citation(citation: Any) -> dict[str, Any]:
        if not isinstance(citation, dict):
            return {}
        safe: dict[str, Any] = {}
        for key in ("index", "chapter_no"):
            item = citation.get(key)
            if type(item) is int and 0 <= item <= 100000:
                safe[key] = item
        for key, max_len in (("evidence_id", 32), ("source_title", 200), ("chapter_title", 200),
                             ("section_id", 80), ("section_title", 200), ("asset_no", 80), ("label", 500)):
            item = citation.get(key)
            if isinstance(item, str) and len(item) <= max_len:
                safe[key] = item
        pages = citation.get("printed_pages")
        if isinstance(pages, list):
            safe["printed_pages"] = [x for x in pages[:50] if type(x) is int and 0 < x < 100000]
        return safe

    def _append(self, record: dict[str, Any]) -> dict[str, Any]:
        # Validate serialization before touching the log file.
        line = json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            with self.path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(line + "\n")
                stream.flush()
        return record

    def record_turn(
        self,
        *,
        question: str,
        result: Any,
        session_id: str | None = None,
        elapsed_ms: float | None = None,
    ) -> dict[str, Any]:
        question = question if isinstance(question, str) else str(question)
        answer = _value(result, "answer", "")
        answer = answer if isinstance(answer, str) else ""
        raw_tools = _value(result, "tool_trace", []) or []
        raw_citations = _value(result, "citations", []) or []
        tools = [self._safe_tool_event(item) for item in raw_tools] if isinstance(raw_tools, list) else []
        citations = [self._safe_citation(item) for item in raw_citations] if isinstance(raw_citations, list) else []
        citations = [item for item in citations if item]
        usage = _nonnegative_ints(_value(result, "usage", {}))
        rounds = _value(result, "tool_rounds", None)
        if type(rounds) is not int:
            rounds = max((item.get("round") or 0 for item in tools), default=0)

        record = {
            "schema_version": 1,
            "event": "conversation_turn",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "session_id": _safe_session_id(session_id or _value(result, "session_id")),
            "question_sha256": hashlib.sha256(question.encode("utf-8")).hexdigest(),
            "question_chars": len(question),
            "answer_chars": len(answer),
            "status": str(_value(result, "status", "completed"))[:80],
            "citation_status": str(_value(result, "citation_status"))[:80]
            if _value(result, "citation_status") is not None else None,
            "citation_count": len(citations),
            "citations": citations,
            "history_turns": _value(result, "history_turns"),
            "tool_rounds": rounds,
            "stop_reason": _value(result, "stop_reason"),
            "elapsed_ms": round(max(0.0, float(elapsed_ms)), 3) if elapsed_ms is not None else None,
            "usage": usage,
            "tools": tools,
        }
        return self._append(record)

    def record_error(
        self,
        *,
        question: str,
        error: BaseException,
        session_id: str | None = None,
        elapsed_ms: float | None = None,
    ) -> dict[str, Any]:
        question = question if isinstance(question, str) else str(question)
        record = {
            "schema_version": 1,
            "event": "conversation_error",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "session_id": _safe_session_id(session_id),
            "question_sha256": hashlib.sha256(question.encode("utf-8")).hexdigest(),
            "question_chars": len(question),
            "elapsed_ms": round(max(0.0, float(elapsed_ms)), 3) if elapsed_ms is not None else None,
            # Exception messages can contain paths or upstream details; keep only the type.
            "error_type": type(error).__name__,
        }
        return self._append(record)

    def read_recent(self, limit: int = 10) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit 必须为1—100的整数。")
        if not self.path.exists():
            return []
        recent: deque[dict[str, Any]] = deque(maxlen=limit)
        with self._lock:
            with self.path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    try:
                        item = json.loads(line)
                    except (json.JSONDecodeError, TypeError):
                        continue
                    if isinstance(item, dict):
                        recent.append(item)
        return list(recent)

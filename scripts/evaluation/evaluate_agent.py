"""Run the fixed 20-case live evaluation against the Course QA Agent.

This script calls the configured DeepSeek API. It is intentionally separate from
retrieval-only evaluation and preserves each final answer, citations, tool trace,
latency and token usage for manual review.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import statistics
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET = ROOT / "evaluation" / "datasets" / "first_round_eval_v1_1.jsonl"
DEFAULT_OUTPUT_DIR = ROOT / "evaluation" / "results" / "agent_v1_0"

EXPECTED_TOOL_MAP = {
    "教材检索": {"knowledge_base_search"},
    "上下文 + 教材检索": {"knowledge_base_search"},
    "课程信息查询": {"course_info"},
    "计算器": {"calculator"},
}
FOLLOWUP_PREFIX = re.compile(r"^\s*[（(]\s*承接\s*Q(?:10|13)\s*[）)]\s*")


def load_cases(path: Path = DEFAULT_DATASET) -> tuple[list[dict[str, Any]], str]:
    raw = path.read_bytes()
    cases = [json.loads(line) for line in raw.decode("utf-8-sig").splitlines() if line.strip()]
    ids = [case.get("case_id") for case in cases]
    if len(cases) != 20 or len(set(ids)) != 20:
        raise ValueError(f"评测集必须包含20道不重复题目；当前数量={len(cases)}。")
    expected_ids = [f"Q{i:02d}" for i in range(1, 21)]
    if ids != expected_ids:
        raise ValueError("评测集题目顺序或编号不符合冻结版本 Q01—Q20。")
    for case in cases:
        for key in ("original_question", "evaluation_role", "expected_tool"):
            if not isinstance(case.get(key), str) or not case[key].strip():
                raise ValueError(f"{case.get('case_id')} 缺少必填字段：{key}")
    return cases, hashlib.sha256(raw).hexdigest()


def select_cases(cases, case_ids):
    """Select in dataset order, adding prerequisites for multi-turn questions."""
    requested = {item.strip().upper() for item in case_ids}
    unknown = requested - {item["case_id"] for item in cases}
    if unknown:
        raise ValueError("未知题号：" + ", ".join(sorted(unknown)))
    for followup, prerequisite in (("Q16", "Q10"), ("Q17", "Q13")):
        if followup in requested:
            requested.add(prerequisite)
    return [item for item in cases if item["case_id"] in requested]


def user_question(case: dict[str, Any]) -> str:
    """Remove evaluator-only '(承接Q10/Q13)' annotations from follow-up text."""
    return FOLLOWUP_PREFIX.sub("", case["original_question"]).strip()


def session_id_for(case_id: str) -> str:
    if case_id == "Q16":
        return "eval_q10"  # Continue the Q10 conversation.
    if case_id == "Q17":
        return "eval_q13"  # Continue the Q13 conversation.
    return f"eval_{case_id.lower()}"


def expected_tool_names(case: dict[str, Any]) -> set[str]:
    return EXPECTED_TOOL_MAP.get(case.get("expected_tool"), set())


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _citation_scope(citations: list[dict[str, Any]], case: dict[str, Any]) -> dict[str, Any]:
    expected_chapters = set(case.get("expected_chapters") or [])
    expected_pages = set(case.get("expected_printed_pages") or [])
    if not expected_chapters or not expected_pages:
        return {
            "scope_check_applicable": False,
            "cited_chapters": sorted({
                c.get("chapter_no") for c in citations
                if isinstance(c, dict) and type(c.get("chapter_no")) is int
            }),
            "cited_printed_pages": sorted({
                p for c in citations if isinstance(c, dict)
                for p in (c.get("printed_pages") or []) if type(p) is int
            }),
            "expected_page_coverage": None,
            "metadata_scope_match": None,
        }

    cited_pages: set[int] = set()
    cited_chapters: set[int] = set()
    for citation in citations:
        if not isinstance(citation, dict):
            continue
        chapter = citation.get("chapter_no")
        if type(chapter) is int:
            cited_chapters.add(chapter)
        if chapter in expected_chapters:
            cited_pages.update(
                p for p in (citation.get("printed_pages") or []) if type(p) is int
            )
    overlap = expected_pages & cited_pages
    return {
        "scope_check_applicable": True,
        "cited_chapters": sorted(cited_chapters),
        "cited_printed_pages": sorted(cited_pages),
        "expected_page_coverage": round(len(overlap) / len(expected_pages), 4),
        # This is only a metadata pre-check, not semantic proof of citation accuracy.
        "metadata_scope_match": bool(expected_chapters & cited_chapters and overlap),
    }


def _serialize_trace(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned = []
    for event in trace or []:
        if not isinstance(event, dict):
            continue
        cleaned.append({
            "round": event.get("round"),
            "tool_name": event.get("tool_name", event.get("tool")),
            "ok": bool(event.get("ok")),
            "duration_ms": event.get("duration_ms"),
            "error_code": event.get("error_code"),
            "evidence_ids": event.get("evidence_ids") or [],
            "result_summary": event.get("result_summary"),
        })
    return cleaned


def evaluate_case(conversation: Any, case: dict[str, Any]) -> dict[str, Any]:
    question = user_question(case)
    session_id = session_id_for(case["case_id"])
    started = perf_counter()
    try:
        result = conversation.run(question, session_id=session_id)
        elapsed_ms = round((perf_counter() - started) * 1000, 3)
        answer = _get(result, "answer", "") or ""
        status = _get(result, "status", "unknown")
        citation_status = _get(result, "citation_status")
        citations = _get(result, "citations", []) or []
        trace = _get(result, "tool_trace", []) or []
        usage = _get(result, "usage", {}) or {}
        actual_tools = sorted({
            event.get("tool_name", event.get("tool"))
            for event in trace if isinstance(event, dict)
            and event.get("tool_name", event.get("tool"))
        })
        expected = expected_tool_names(case)
        successful_tools = {
            event.get("tool_name", event.get("tool"))
            for event in trace if isinstance(event, dict) and event.get("ok")
        }
        tool_pass = bool(expected & successful_tools)
        citation_info = _citation_scope(citations, case)
        expected_pages = case.get("expected_printed_pages") or []
        expected_chapters = case.get("expected_chapters") or []
        if case["case_id"] == "Q20":
            negative_candidate = (
                status in ("no_evidence", "insufficient_evidence")
                and not citations
                and citation_status in ("no_evidence", "missing", "invalid")
            )
        else:
            negative_candidate = None

        return {
            "case_id": case["case_id"],
            "question_type": case.get("question_type"),
            "evaluation_role": case.get("evaluation_role"),
            "question": question,
            "expected_tool": case.get("expected_tool"),
            "expected_tool_names": sorted(expected),
            "actual_tools": actual_tools,
            "successful_tools": sorted(successful_tools),
            "expected_tool_pass": tool_pass,
            "status": status,
            "citation_status": citation_status,
            "citation_count": len(citations),
            "citations": citations,
            "citation_scope": citation_info,
            "expected_chapters": expected_chapters,
            "expected_printed_pages": expected_pages,
            "history_turns": _get(result, "history_turns"),
            "session_id": _get(result, "session_id", session_id),
            "elapsed_ms": elapsed_ms,
            "usage": usage,
            "answer": answer,
            "tool_trace": _serialize_trace(trace),
            "negative_control_candidate_pass": negative_candidate,
            "error_type": None,
            "error_message": None,
            "verified_answer_points": case.get("verified_answer_points") or [],
            "acceptance_criteria": case.get("acceptance_criteria", ""),
        }
    except Exception as exc:  # Continue the batch; retain a sanitized case-level failure.
        elapsed_ms = round((perf_counter() - started) * 1000, 3)
        return {
            "case_id": case["case_id"],
            "question_type": case.get("question_type"),
            "evaluation_role": case.get("evaluation_role"),
            "question": question,
            "expected_tool": case.get("expected_tool"),
            "expected_tool_names": sorted(expected_tool_names(case)),
            "actual_tools": [],
            "successful_tools": [],
            "expected_tool_pass": False,
            "status": "execution_error",
            "citation_status": None,
            "citation_count": 0,
            "citations": [],
            "citation_scope": _citation_scope([], case),
            "expected_chapters": case.get("expected_chapters") or [],
            "expected_printed_pages": case.get("expected_printed_pages") or [],
            "history_turns": None,
            "session_id": session_id,
            "elapsed_ms": elapsed_ms,
            "usage": {},
            "answer": "",
            "tool_trace": [],
            "negative_control_candidate_pass": False if case["case_id"] == "Q20" else None,
            "error_type": type(exc).__name__,
            "error_message": "本题执行异常，请检查模型服务、知识库及本地配置。",
            "verified_answer_points": case.get("verified_answer_points") or [],
            "acceptance_criteria": case.get("acceptance_criteria", ""),
        }


def build_summary(rows: list[dict[str, Any]], dataset_sha256: str, model: str | None = None) -> dict[str, Any]:
    total = len(rows)
    completed = sum(row["status"] != "execution_error" for row in rows)
    tool_checked = [row for row in rows if row.get("expected_tool_names")]
    tool_passes = sum(bool(row.get("expected_tool_pass")) for row in tool_checked)
    textbook = [row for row in rows if row["case_id"] in {f"Q{i:02d}" for i in range(1, 18)}]
    verified = sum(row.get("citation_status") == "verified" for row in textbook)
    scope_checked = [row for row in textbook if row["citation_scope"].get("scope_check_applicable")]
    scope_matches = sum(row["citation_scope"].get("metadata_scope_match") is True for row in scope_checked)
    durations = [row["elapsed_ms"] for row in rows if row["status"] != "execution_error"]
    token_totals = [
        value if type(value) is int and value >= 0 else 0
        for row in rows
        for value in [((row.get("usage") or {}).get("total_tokens"))]
    ]
    q20 = next((row for row in rows if row["case_id"] == "Q20"), None)
    return {
        "evaluation_name": "course_qa_agent_live_evaluation",
        "evaluation_version": "1.0",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": model,
        "dataset": "first_round_eval_v1_1.jsonl",
        "dataset_sha256": dataset_sha256,
        "total_cases": total,
        "completed_cases": completed,
        "execution_error_cases": total - completed,
        "expected_tool_pass_count": tool_passes,
        "expected_tool_case_count": len(tool_checked),
        "expected_tool_pass_rate": round(tool_passes / len(tool_checked), 4) if tool_checked else None,
        "textbook_cases": len(textbook),
        "citation_verified_count": verified,
        "citation_verified_rate": round(verified / len(textbook), 4) if textbook else None,
        "citation_metadata_scope_checked_cases": len(scope_checked),
        "citation_metadata_scope_match_count": scope_matches,
        "citation_metadata_scope_match_rate": round(scope_matches / len(scope_checked), 4) if scope_checked else None,
        "mean_response_ms": round(statistics.mean(durations), 3) if durations else None,
        "median_response_ms": round(statistics.median(durations), 3) if durations else None,
        "max_response_ms": round(max(durations), 3) if durations else None,
        "total_tokens": sum(token_totals),
        "mean_tokens_per_case": round(statistics.mean(token_totals), 2) if token_totals else None,
        "q16_context_history_turns": next((r.get("history_turns") for r in rows if r["case_id"] == "Q16"), None),
        "q17_context_history_turns": next((r.get("history_turns") for r in rows if r["case_id"] == "Q17"), None),
        "q20_negative_control_candidate_pass": q20.get("negative_control_candidate_pass") if q20 else None,
        "manual_review_required": True,
        "interpretation_note": (
            "Answer-point coverage and semantic citation correctness require human review. "
            "metadata_scope_match only checks whether cited chapter/page metadata overlaps the expected scope."
        ),
    }


def write_outputs(rows: list[dict[str, Any]], summary: dict[str, Any], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = output_dir / "agent_evaluation_results.jsonl"
    with jsonl_path.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")

    summary_path = output_dir / "agent_evaluation_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")

    csv_path = output_dir / "agent_evaluation_results.csv"
    fields = [
        "case_id", "question_type", "question", "status", "citation_status",
        "expected_tool", "actual_tools", "successful_tools", "expected_tool_pass",
        "expected_chapters", "expected_printed_pages", "cited_chapters",
        "cited_printed_pages", "expected_page_coverage", "metadata_scope_match",
        "citation_count", "history_turns", "elapsed_ms", "prompt_tokens",
        "completion_tokens", "total_tokens", "answer", "error_type", "error_message",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            scope = row["citation_scope"]
            usage = row.get("usage") or {}
            writer.writerow({
                "case_id": row["case_id"],
                "question_type": row.get("question_type"),
                "question": row.get("question"),
                "status": row.get("status"),
                "citation_status": row.get("citation_status"),
                "expected_tool": row.get("expected_tool"),
                "actual_tools": "；".join(row.get("actual_tools") or []),
                "successful_tools": "；".join(row.get("successful_tools") or []),
                "expected_tool_pass": row.get("expected_tool_pass"),
                "expected_chapters": "；".join(map(str, row.get("expected_chapters") or [])),
                "expected_printed_pages": "；".join(map(str, row.get("expected_printed_pages") or [])),
                "cited_chapters": "；".join(map(str, scope.get("cited_chapters") or [])),
                "cited_printed_pages": "；".join(map(str, scope.get("cited_printed_pages") or [])),
                "expected_page_coverage": scope.get("expected_page_coverage"),
                "metadata_scope_match": scope.get("metadata_scope_match"),
                "citation_count": row.get("citation_count"),
                "history_turns": row.get("history_turns"),
                "elapsed_ms": row.get("elapsed_ms"),
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "total_tokens": usage.get("total_tokens"),
                "answer": row.get("answer"),
                "error_type": row.get("error_type"),
                "error_message": row.get("error_message"),
            })

    review_path = output_dir / "agent_manual_review.csv"
    review_fields = [
        "case_id", "question", "verified_answer_points", "acceptance_criteria",
        "answer", "citation_labels", "answer_points_covered",
        "factual_accuracy", "citation_semantic_accuracy", "manual_verdict", "review_notes",
    ]
    with review_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=review_fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                "case_id": row["case_id"],
                "question": row.get("question"),
                "verified_answer_points": "；".join(row.get("verified_answer_points") or []),
                "acceptance_criteria": row.get("acceptance_criteria"),
                "answer": row.get("answer"),
                "citation_labels": "；".join(
                    c.get("label", "") for c in row.get("citations", []) if isinstance(c, dict)
                ),
                "answer_points_covered": "",
                "factual_accuracy": "",
                "citation_semantic_accuracy": "",
                "manual_verdict": "",
                "review_notes": "",
            })

    md = [
        "# Agent 完整问答评测摘要",
        "",
        f"- 评测时间（UTC）：{summary['timestamp_utc']}",
        f"- 模型：{summary.get('model') or '未读取'}",
        f"- 评测集：{summary['dataset']}",
        f"- 数据集 SHA-256：`{summary['dataset_sha256']}`",
        f"- 完成题数：{summary['completed_cases']}/{summary['total_cases']}",
        f"- 执行异常：{summary['execution_error_cases']}",
        f"- 预期工具调用成功率：{summary['expected_tool_pass_rate']}",
        f"- 教材问题引用 verified 比例：{summary['citation_verified_rate']}",
        f"- 引用元数据范围匹配率（仅预检查）：{summary['citation_metadata_scope_match_rate']}",
        f"- 平均响应时间：{summary['mean_response_ms']} ms",
        f"- 中位响应时间：{summary['median_response_ms']} ms",
        f"- 总 Token：{summary['total_tokens']}",
        f"- 平均每题 Token：{summary['mean_tokens_per_case']}",
        f"- Q16 历史轮数：{summary['q16_context_history_turns']}",
        f"- Q17 历史轮数：{summary['q17_context_history_turns']}",
        f"- Q20 无依据问题自动预检查：{summary['q20_negative_control_candidate_pass']}",
        "",
        "## 解释边界",
        "",
        "本报告中的工具调用、引用状态、耗时和 Token 为程序自动统计。答案要点覆盖、事实准确性以及引用片段是否在语义上支持对应结论，必须人工逐题复核，不能仅凭 `verified` 状态判定。",
        "",
        "## 逐题人工复核",
        "",
        "请打开 `agent_manual_review.csv`，逐题填写答案要点覆盖、事实准确性、引用语义准确性、最终判定和备注。",
        "",
    ]
    (output_dir / "agent_evaluation_summary.md").write_text("\n".join(md), encoding="utf-8", newline="\n")


def _model_name(conversation: Any) -> str | None:
    agent = getattr(conversation, "agent", None)
    llm = getattr(agent, "llm", None)
    config = getattr(llm, "config", None)
    model = getattr(config, "model", None)
    return model if isinstance(model, str) else None


def main(
    argv: list[str] | None = None,
    *,
    conversation_factory: Callable[[], Any] | None = None,
    input_fn: Callable[[str], str] = input,
    output: Callable[[str], None] = print,
) -> int:
    parser = argparse.ArgumentParser(description="运行课程知识库问答 Agent 的20题完整评测（会调用DeepSeek API）")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--cases", nargs="+", help="指定题号；自动补充多轮前置题")
    parser.add_argument("--limit", type=int, default=0, help="仅运行前N题，用于小规模试跑；默认运行全部20题")
    parser.add_argument("--dry-run", action="store_true", help="只检查评测集并显示运行计划，不调用API")
    parser.add_argument("--yes", action="store_true", help="跳过费用确认提示")
    args = parser.parse_args(argv)

    try:
        cases, dataset_sha256 = load_cases(args.dataset)
    except Exception as exc:
        output(f"评测集加载失败：{type(exc).__name__}: {exc}")
        return 2

    if args.limit < 0:
        output("--limit 不能为负数。")
        return 2
    if args.cases:
        if args.limit:
            output("--cases 与 --limit 不能同时使用。")
            return 2
        try:
            cases = select_cases(cases, args.cases)
        except ValueError as exc:
            output(str(exc))
            return 2
        if not args.dry_run and args.output_dir is None:
            output("指定题目评测必须提供 --output-dir，避免覆盖完整报告。")
            return 2
    elif args.limit:
        cases = cases[:args.limit]
    args.output_dir = args.output_dir or DEFAULT_OUTPUT_DIR
    output(f"评测集：{args.dataset}")
    output(f"本次题数：{len(cases)}")
    output("模型调用：DeepSeek 官方 API（每题可能触发多轮工具调用）")
    output("特殊多轮链：Q10→Q16；Q13→Q17")
    if args.dry_run:
        for case in cases:
            output(f"{case['case_id']} [{case['expected_tool']}] {user_question(case)}")
        output("Dry run 完成；没有调用 API。")
        return 0

    if not args.yes:
        try:
            answer = input_fn("将执行真实模型评测并产生 API 费用。输入 yes 继续：").strip().lower()
        except (EOFError, KeyboardInterrupt):
            output("已取消。")
            return 1
        if answer != "yes":
            output("已取消；没有调用 API。")
            return 1

    from app.agent.conversation import ConversationAgent
    factory = conversation_factory or ConversationAgent
    conversation = None
    rows: list[dict[str, Any]] = []
    try:
        conversation = factory()
        model = _model_name(conversation)
        output(f"开始评测；模型：{model or '未读取'}")
        # Persist progress after every case so an interruption does not lose all results.
        args.output_dir.mkdir(parents=True, exist_ok=True)
        partial_path = args.output_dir / "agent_evaluation_progress.jsonl"
        with partial_path.open("w", encoding="utf-8", newline="\n") as progress:
            for index, case in enumerate(cases, 1):
                row = evaluate_case(conversation, case)
                rows.append(row)
                progress.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                progress.flush()
                output(
                    f"[{index:02d}/{len(cases):02d}] {row['case_id']} "
                    f"status={row['status']} citation={row.get('citation_status')} "
                    f"tool_pass={row['expected_tool_pass']} "
                    f"elapsed={row['elapsed_ms']:.0f}ms "
                    f"tokens={(row.get('usage') or {}).get('total_tokens', 0)}"
                )
        summary = build_summary(rows, dataset_sha256, model=model)
        write_outputs(rows, summary, args.output_dir)
        output(f"评测完成。结果目录：{args.output_dir}")
        output(f"摘要：{args.output_dir / 'agent_evaluation_summary.md'}")
        output(f"人工复核表：{args.output_dir / 'agent_manual_review.csv'}")
        return 0
    finally:
        if conversation is not None:
            close = getattr(conversation, "close", None)
            if callable(close):
                close()


if __name__ == "__main__":
    raise SystemExit(main())

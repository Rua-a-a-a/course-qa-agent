from __future__ import annotations
import argparse
import csv
import json
import time
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[2]
EVAL_FILE = ROOT / "evaluation" / "datasets" / "first_round_eval_v1_1.jsonl"
ASSET_FILE = ROOT / "evaluation" / "datasets" / "asset_number_regression.jsonl"
BASELINE_FILE = ROOT / "evaluation" / "baselines" / "retrieval_case_results_v1_0.csv"
RESULT_DIR = ROOT / "evaluation" / "results"


def read_jsonl(path):
    with Path(path).open("r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def calculate_metrics(required_ids, retrieved_ids, k):
    required = set(required_ids)
    top = retrieved_ids[:k]
    relevant = set(top) & required
    first_rank = next((i + 1 for i, cid in enumerate(retrieved_ids) if cid in required), None)
    return {
        f"hit@{k}": 1 if relevant else 0,
        f"recall@{k}": len(relevant) / len(required) if required else 0.0,
        f"precision@{k}": len(relevant) / k if k else 0.0,
        "first_relevant_rank": first_rank,
        "rr": 1.0 / first_rank if first_rank else 0.0,
    }


def evaluate_answer_evidence(evidence_sets, retrieved_ids):
    retrieved = set(retrieved_ids)
    for index, evidence_set in enumerate(evidence_sets or [], start=1):
        if set(evidence_set).issubset(retrieved):
            return True, index
    return False, None


def write_csv(path, rows):
    if not rows:
        return
    with Path(path).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def baseline_summary(path):
    if not path.is_file():
        return {}
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return {}
    names = ["hit@1", "hit@3", "hit@5", "recall@1", "recall@3", "recall@5",
             "precision@1", "precision@3", "precision@5", "mrr"]
    return {name: round(mean(float(row[name]) for row in rows), 4) for name in names}


def self_test():
    m = calculate_metrics(["a", "b"], ["x", "b", "a"], 3)
    assert m["hit@3"] == 1
    assert m["recall@3"] == 1.0
    assert round(m["precision@3"], 4) == round(2 / 3, 4)
    assert m["first_relevant_rank"] == 2
    assert m["rr"] == 0.5
    assert evaluate_answer_evidence([["a", "b"], ["c"]], ["x", "c"]) == (True, 2)
    assert evaluate_answer_evidence([["a", "b"]], ["a"]) == (False, None)
    print("Metric self-test: PASS")


def main():
    p = argparse.ArgumentParser(description="Run V1.2 dense, comparison-side and adjacent-context evaluation.")
    p.add_argument("--top-k", type=int, default=5, help="Original-query dense retrieval seed count; default: 5")
    p.add_argument("--context-window", type=int, default=2,
                   help="Adjacent body-text chunks per side within the exact same section; default: 2")
    p.add_argument("--comparison-top-k", type=int, default=3,
                   help="Supplemental retrieval count per comparison subject; default: 3")
    p.add_argument("--no-comparison-expansion", action="store_true",
                   help="Disable the two-sided retrieval used for explicit comparison queries")
    p.add_argument("--skip-negative-control", action="store_true")
    p.add_argument("--skip-asset-regression", action="store_true")
    p.add_argument("--output-dir", type=Path, default=RESULT_DIR, help="保存到独立目录，避免覆盖既有评测结果。")
    p.add_argument("--self-test", action="store_true", help="Test metric code without ChromaDB or the embedding model.")
    args = p.parse_args()
    if args.self_test:
        self_test()
        return
    if args.top_k < 5:
        p.error("--top-k must be >= 5 so Hit/Recall/Precision@5 can be calculated.")
    if not 0 <= args.context_window <= 5:
        p.error("--context-window must be between 0 and 5.")
    if not 1 <= args.comparison_top_k <= 10:
        p.error("--comparison-top-k must be between 1 and 10.")

    # Import only when a real retrieval run is requested.
    from app.store import knowledge_base_search
    cases = read_jsonl(EVAL_FILE)
    retrieval_cases = [x for x in cases if x["evaluation_role"] == "retrieval"]
    tool_cases = [x for x in cases if x["evaluation_role"] == "tool_only"]
    negative_cases = [x for x in cases if x["evaluation_role"] == "negative_control"]
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    dense_rows, combined_rows, raw_rows = [], [], []
    comparison_enabled = not args.no_comparison_expansion
    print(f"V1.2 core retrieval cases: {len(retrieval_cases)} (Q01-Q17)")
    for case in retrieval_cases:
        started = time.perf_counter()
        try:
            # One call returns original-query dense hits, optional comparison-side
            # hits, and same-section adjacent context. Their methods remain distinct.
            all_hits = knowledge_base_search(
                case["retrieval_query"],
                top_k=args.top_k,
                expand_context=True,
                context_window=args.context_window,
                comparison_expansion=comparison_enabled,
                comparison_top_k=args.comparison_top_k,
            )
            error = ""
        except Exception as e:
            all_hits, error = [], f"{type(e).__name__}: {e}"
        elapsed = time.perf_counter() - started

        dense_hits = [h for h in all_hits if h.get("retrieval_method") == "dense"]
        comparison_hits = [h for h in all_hits if h.get("retrieval_method") == "comparison_side"]
        adjacent_hits = [h for h in all_hits if h.get("retrieval_method") == "adjacent_context"]
        dense_ids = [h.get("chunk_id") for h in dense_hits]
        combined_ids = [h.get("chunk_id") for h in all_hits]
        comparison_terms = list(dict.fromkeys(
            h.get("comparison_term") for h in comparison_hits if h.get("comparison_term")
        ))
        required = case["required_chunk_ids"]
        evidence_sets = case.get("answer_evidence_sets") or ([required] if required else [])

        dense_row = {
            "case_id": case["case_id"], "question_type": case["question_type"],
            "query": case["retrieval_query"], "required_gold_count": len(required),
            "supporting_gold_count": len(case.get("supporting_chunk_ids", [])),
            "retrieved_ids": " | ".join(dense_ids),
            "first_relevant_rank": "", "hit@1": 0, "hit@3": 0, "hit@5": 0,
            "recall@1": 0.0, "recall@3": 0.0, "recall@5": 0.0,
            "precision@1": 0.0, "precision@3": 0.0, "precision@5": 0.0,
            "mrr": 0.0, "retrieval_latency_seconds": round(elapsed, 4), "error": error,
        }
        for k in (1, 3, 5):
            m = calculate_metrics(required, dense_ids, k)
            for metric in (f"hit@{k}", f"recall@{k}", f"precision@{k}"):
                dense_row[metric] = round(m[metric], 4)
            if k == 5:
                dense_row["first_relevant_rank"] = m["first_relevant_rank"] or ""
                dense_row["mrr"] = round(m["rr"], 4)
        dense_rows.append(dense_row)

        combined_required = set(required) & set(combined_ids)
        answer_complete, matched_set = evaluate_answer_evidence(evidence_sets, combined_ids)
        combined_rows.append({
            "case_id": case["case_id"],
            "required_gold_count": len(required),
            "required_found_count": len(combined_required),
            "required_context_recall": round(len(combined_required) / len(required), 4) if required else 0.0,
            "all_required_chunks_found": bool(required) and set(required).issubset(set(combined_ids)),
            "answer_evidence_complete": answer_complete,
            "matched_answer_evidence_set": matched_set or "",
            "acceptable_evidence_set_count": len(evidence_sets),
            "dense_seed_count": len(dense_ids),
            "comparison_side_seed_count": len(comparison_hits),
            "comparison_terms": " | ".join(comparison_terms),
            "adjacent_context_count": len(adjacent_hits),
            "supplemental_added_count": len(comparison_hits) + len(adjacent_hits),
            "combined_result_count": len(combined_ids),
            "missing_required_ids": " | ".join(sorted(set(required) - set(combined_ids))),
            "dense_ids": " | ".join(dense_ids),
            "comparison_side_ids": " | ".join(h.get("chunk_id") for h in comparison_hits),
            "adjacent_context_ids": " | ".join(h.get("chunk_id") for h in adjacent_hits),
            "combined_ids": " | ".join(combined_ids),
            "retrieval_latency_seconds": round(elapsed, 4),
            "error": error,
        })
        raw_rows.append({
            "case_id": case["case_id"], "query": case["retrieval_query"],
            "required_chunk_ids": required,
            "supporting_chunk_ids": case.get("supporting_chunk_ids", []),
            "answer_evidence_sets": evidence_sets,
            "dense_retrieved": dense_hits,
            "comparison_side_retrieved": comparison_hits,
            "adjacent_context_retrieved": adjacent_hits,
            "combined_retrieved": all_hits,
            "error": error,
        })
        print(
            f"{case['case_id']}: dense={dense_ids[:5]} | "
            f"comparison={len(comparison_hits)} | adjacent={len(adjacent_hits)} | "
            f"answer evidence={'PASS' if answer_complete else 'INCOMPLETE'} | {error}"
        )

    metric_names = ["hit@1", "hit@3", "hit@5", "recall@1", "recall@3", "recall@5",
                    "precision@1", "precision@3", "precision@5", "mrr"]
    dense_summary = {name: round(mean([r[name] for r in dense_rows]), 4) for name in metric_names}
    combined_summary = {
        "mean_required_context_recall": round(mean([r["required_context_recall"] for r in combined_rows]), 4),
        "all_required_chunks_found_cases": sum(bool(r["all_required_chunks_found"]) for r in combined_rows),
        "answer_evidence_complete_cases": sum(bool(r["answer_evidence_complete"]) for r in combined_rows),
        "mean_comparison_side_seeds": round(mean([r["comparison_side_seed_count"] for r in combined_rows]), 4),
        "mean_adjacent_context_chunks": round(mean([r["adjacent_context_count"] for r in combined_rows]), 4),
        "mean_supplemental_chunks": round(mean([r["supplemental_added_count"] for r in combined_rows]), 4),
        "mean_combined_result_count": round(mean([r["combined_result_count"] for r in combined_rows]), 4),
    }
    q06 = next((r for r in combined_rows if r["case_id"] == "Q06"), None)
    summary = {
        "evaluation_version": "1.2",
        "evaluated_retrieval_cases": len(dense_rows),
        "failed_queries": sum(1 for r in dense_rows if r["error"]),
        "context_window": args.context_window,
        "comparison_expansion_enabled": comparison_enabled,
        "comparison_top_k": args.comparison_top_k,
        "dense_metrics_v1_2_original_query_only": dense_summary,
        "combined_retrieval_metrics_v1_2": combined_summary,
        "q06_acceptance": {
            "required_chunk_ids": next((c["required_chunk_ids"] for c in retrieval_cases if c["case_id"] == "Q06"), []),
            "found_chunk_ids": [cid for cid in (q06["combined_ids"].split(" | ") if q06 else []) if cid],
            "missing_chunk_ids": q06["missing_required_ids"].split(" | ") if q06 and q06["missing_required_ids"] else [],
            "all_required_chunks_found": bool(q06 and q06["all_required_chunks_found"]),
            "answer_evidence_complete": bool(q06 and q06["answer_evidence_complete"]),
        },
        "dense_metrics_reference_v1_0": baseline_summary(BASELINE_FILE),
    }

    write_csv(output_dir / "retrieval_case_results_v1_2.csv", dense_rows)
    write_csv(output_dir / "comparison_expansion_results_v1_2.csv", combined_rows)
    with (output_dir / "retrieval_raw_results_v1_2.jsonl").open("w", encoding="utf-8") as f:
        for row in raw_rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    # Negative control: nearest neighbours are logged, not treated as evidence.
    if not args.skip_negative_control:
        neg_rows = []
        for case in negative_cases:
            try:
                hits = knowledge_base_search(
                    case["retrieval_query"], top_k=args.top_k, expand_context=False,
                    comparison_expansion=False,
                )
                error = ""
            except Exception as e:
                hits, error = [], f"{type(e).__name__}: {e}"
            neg_rows.append({"case_id": case["case_id"], "query": case["retrieval_query"],
                             "retrieved": hits, "error": error,
                             "manual_agent_abstention_review_required": True})
        with (output_dir / "negative_control_results_v1_2.jsonl").open("w", encoding="utf-8") as f:
            for row in neg_rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    with (output_dir / "deferred_tool_cases_v1_2.jsonl").open("w", encoding="utf-8") as f:
        for case in tool_cases:
            f.write(json.dumps({"case_id": case["case_id"], "question": case["original_question"],
                                "expected_tool": case["expected_tool"],
                                "status": "deferred_to_agent_tool_eval"}, ensure_ascii=False) + "\n")

    asset_rows = []
    if not args.skip_asset_regression:
        for case in read_jsonl(ASSET_FILE):
            t0 = time.perf_counter()
            try:
                hits = knowledge_base_search(
                    case["query"], top_k=case["top_k"], chapter=case["chapter"],
                    chunk_type=case["chunk_type"], expand_context=False,
                    comparison_expansion=False,
                )
                error = ""
            except Exception as e:
                hits, error = [], f"{type(e).__name__}: {e}"
            ids = [h.get("chunk_id") for h in hits]
            passed = (not error) and ((len(ids) == 0) if case["expect_empty"]
                                      else (bool(ids) and ids[0] == case["expected_chunk_id"]))
            asset_rows.append({"case_id": case["case_id"], "query": case["query"],
                               "expected_chunk_id": case["expected_chunk_id"] or "",
                               "top1_chunk_id": ids[0] if ids else "",
                               "all_hit_ids": " | ".join(ids), "expect_empty": case["expect_empty"],
                               "passed": passed, "error": error,
                               "latency_seconds": round(time.perf_counter() - t0, 4)})
            print(f"{case['case_id']}: {'PASS' if passed else 'FAIL'} | {ids[:3]} | {error}")
        write_csv(output_dir / "asset_number_regression_v1_2.csv", asset_rows)

    summary["asset_regression_passed"] = sum(1 for r in asset_rows if r["passed"])
    summary["asset_regression_total"] = len(asset_rows)
    summary["asset_regression_all_passed"] = bool(asset_rows) and all(r["passed"] for r in asset_rows)
    (output_dir / "summary_v1_2.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        "# 检索优化评测 V1.2", "",
        f"- 核心检索问题：{summary['evaluated_retrieval_cases']}（Q01—Q17）",
        f"- 同小节上下文窗口：前后各 {args.context_window} 个正文块",
        f"- 比较型问题双侧补充检索：{'启用' if comparison_enabled else '关闭'}（每侧 Top-{args.comparison_top_k}）",
        f"- 检索失败数：{summary['failed_queries']}", "",
        "## A. 原始查询 Dense Retrieval 指标", "",
        "| 指标 | 结果 |", "|---|---:|",
    ]
    lines += [f"| {name.upper()} | {dense_summary[name]:.4f} |" for name in metric_names]
    lines += ["", "## B. 补充检索与上下文合并结果", "",
              "| 指标 | 结果 |", "|---|---:|",
              f"| 必要证据平均覆盖率 | {combined_summary['mean_required_context_recall']:.4f} |",
              f"| 全部必要块均找到 | {combined_summary['all_required_chunks_found_cases']}/{len(combined_rows)} |",
              f"| 完整答案证据路径覆盖 | {combined_summary['answer_evidence_complete_cases']}/{len(combined_rows)} |",
              f"| 平均比较项补充块 | {combined_summary['mean_comparison_side_seeds']:.2f} |",
              f"| 平均相邻上下文块 | {combined_summary['mean_adjacent_context_chunks']:.2f} |",
              f"| 平均补充块总数 | {combined_summary['mean_supplemental_chunks']:.2f} |",
              f"| 平均合并结果数 | {combined_summary['mean_combined_result_count']:.2f} |", "",
              "## C. Q06 专项验收", "",
              f"- 必要证据全部找到：{'是' if summary['q06_acceptance']['all_required_chunks_found'] else '否'}",
              f"- 完整答案证据路径：{'通过' if summary['q06_acceptance']['answer_evidence_complete'] else '未通过'}",
              f"- 缺失 Chunk ID：{'无' if not summary['q06_acceptance']['missing_chunk_ids'] else '；'.join(summary['q06_acceptance']['missing_chunk_ids'])}", "",
              "## D. V1.0 原始基线参考", ""]
    if summary["dense_metrics_reference_v1_0"]:
        lines += ["| 指标 | V1.0 |", "|---|---:|"]
        lines += [f"| {name.upper()} | {summary['dense_metrics_reference_v1_0'][name]:.4f} |"
                  for name in metric_names if name in summary["dense_metrics_reference_v1_0"]]
    else:
        lines.append("未找到 V1.0 基线 CSV。")
    lines += ["", "## E. 图表编号回归测试", "",
              f"- 通过：{summary['asset_regression_passed']}/{summary['asset_regression_total']}", "",
              "## 评测口径说明", "",
              "- Hit/Recall/Precision/MRR 只按原始查询的 Dense Top-K 结果计算，不把比较项补充结果混入排名指标。",
              "- 比较项补充检索对明确的比较型问题拆分双方概念，分别检索后追加；不同查询的相似度不作横向排序。",
              "- 相邻上下文仍严格限制在相同 chapter_no、相同 section_id 的 body_text，不跨小节、不扩展 visual_asset。",
              "- answer_evidence_sets 表示可接受的完整证据路径；任意一组全部命中，即判定答案证据路径完整。",
              "- Q18/Q19 是工具测试，Q20 是无依据负向测试，不纳入 RAG 排名指标。",
              "- 本补丁不修改教材语料、Embedding 模型或向量索引，因此无需重建 ChromaDB。",
              "- 正式检索结果必须在已配置 BGE-M3 与 ChromaDB 的用户环境运行后确认。"]
    (output_dir / "summary_v1_2.md").write_text("\n".join(lines), encoding="utf-8")

    print("\nOriginal-query dense retrieval V1.2 summary:")
    for name in metric_names:
        print(f"{name.upper()}: {dense_summary[name]:.4f}")
    print("Combined retrieval summary:")
    for name, value in combined_summary.items():
        print(f"{name}: {value}")
    print(f"Q06: {'PASS' if summary['q06_acceptance']['answer_evidence_complete'] else 'INCOMPLETE'}")
    print(f"Asset regression: {summary['asset_regression_passed']}/{summary['asset_regression_total']}")
    print(f"Results saved: {output_dir}")


if __name__ == "__main__":
    main()

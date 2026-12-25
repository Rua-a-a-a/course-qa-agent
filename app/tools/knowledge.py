"""Read-only adapter to the accepted retrieval pipeline."""
from __future__ import annotations

import re
from .models import SearchArgs
from app.managed_index import active_records


# High-precision named-technology anchors (e.g. LangGraph, ReAct).
# This deliberately does not try to judge ordinary Chinese semantic relevance.
_CAMEL_TECHNICAL_TERM_RE = re.compile(r"\b[A-Z][a-z0-9]*[A-Z][A-Za-z0-9]*\b")


def check_named_technical_anchors(query: str) -> dict:
    """Check distinctive CamelCase technology names against all accepted corpus text.

    If every distinctive anchor is absent from the complete accepted corpus,
    nearest-neighbour hits cannot be cited as evidence for that named technology.
    Failure to read the current corpus blocks named-anchor support.
    """
    anchors = list(dict.fromkeys(_CAMEL_TECHNICAL_TERM_RE.findall(query or "")))
    if not anchors:
        return {"applied": False, "blocked": False, "technical_anchors": [],
                "matched_anchors": [], "missing_anchors": []}
    try:
        records = active_records()
    except Exception:
        return {"applied": True, "available": False, "blocked": True,
                "technical_anchors": anchors, "matched_anchors": [],
                "missing_anchors": [], "reason": "accepted_corpus_scan_unavailable"}

    corpus_text = "\n".join(
        record.get("text", "") for record in records
        if isinstance(record, dict) and isinstance(record.get("text"), str)
    ).casefold()
    matched = [term for term in anchors if term.casefold() in corpus_text]
    missing = [term for term in anchors if term.casefold() not in corpus_text]
    return {
        "applied": True,
        "available": True,
        "blocked": bool(anchors) and not matched,
        "technical_anchors": anchors,
        "matched_anchors": matched,
        "missing_anchors": missing,
        "accepted_corpus_records": len(records),
    }


def search(args: SearchArgs) -> dict:
    from app.store import knowledge_base_search, asset_numbers

    hits = knowledge_base_search(
        query=args.query, top_k=args.top_k, chapter=args.chapter_filter,
        chunk_type=args.chunk_type, expand_context=True, context_window=2,
        comparison_expansion=True, comparison_top_k=3,
    )
    # Preserve all provenance, rankings and original text, including visual asset paths.
    # A named technology absent from the complete accepted corpus cannot be supported
    # by unrelated vector neighbours, even when Chroma returns candidate hits.
    support_check = check_named_technical_anchors(args.query)
    requested = asset_numbers(args.query) if args.chunk_type != "body_text" else []
    found = {h.get("asset_no") for h in hits}
    missing = [n for n in requested if n not in found]
    return {
        "query": args.query,
        "result_count": len(hits),
        "hits": hits,
        "requested_asset_numbers": requested,
        "missing_asset_numbers": missing,
        "query_support_check": support_check,
        "note": (
            "查询中的技术名称在当前全部已验收语料中均未出现；本次向量命中只是相似候选，"
            "不得将其作为这些技术名称或其实现步骤的教材证据。应明确说明当前已验收语料无法核验。"
            if support_check.get("blocked") else
            "部分或全部请求的图表编号未在本次返回结果中找到（受检索范围、数量限制影响）。不得编造缺失图表。" if missing else
            "未检索到文本片段。" if not hits else
            "返回的是候选教材证据；非空结果或相似度分数不代表答案有充分依据。"
        ),
    }

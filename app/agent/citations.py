"""Evidence IDs and deterministic textbook citation validation.

The LLM may refer only to evidence IDs injected into successful knowledge-search
results. Human-readable source labels are assembled from corpus metadata, never
from model-generated chapter/page strings.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any

_MARKER_RE = re.compile(r"【(E\d+)】|\[(E\d+)\]")


@dataclass
class CitationResult:
    answer: str
    citations: list[dict[str, Any]] = field(default_factory=list)
    status: str = "not_required"
    warnings: list[str] = field(default_factory=list)
    evidence_count: int = 0


class EvidenceCatalog:
    """Collect successful knowledge-search hits and validate answer markers."""

    def __init__(self) -> None:
        self.knowledge_search_attempted = False
        self.knowledge_hit_count = 0
        self.untraceable_hit_count = 0
        self.query_support_blocked = False
        self.unsupported_query_anchors: list[str] = []
        self._by_chunk_id: dict[str, dict[str, Any]] = {}
        self._ordered: list[dict[str, Any]] = []

    @property
    def evidence_count(self) -> int:
        return len(self._ordered)

    @staticmethod
    def _positive_int(value: Any) -> int | None:
        return value if type(value) is int and value > 0 else None

    @classmethod
    def _pages(cls, hit: dict[str, Any]) -> list[int]:
        raw = hit.get("printed_pages")
        pages: list[int] = []
        if isinstance(raw, list):
            pages = [p for p in raw if cls._positive_int(p) is not None]
        if not pages:
            start = cls._positive_int(hit.get("printed_page_start"))
            end = cls._positive_int(hit.get("printed_page_end"))
            if start is not None and end is not None and end >= start and end - start <= 50:
                pages = list(range(start, end + 1))
            elif start is not None:
                pages = [start]
        return list(dict.fromkeys(pages))

    @staticmethod
    def _text(value: Any, limit: int = 300) -> str | None:
        if not isinstance(value, str):
            return None
        value = value.strip()
        return value[:limit] if value else None

    def _register_hit(self, hit: dict[str, Any]) -> dict[str, Any] | None:
        chunk_id = self._text(hit.get("chunk_id"), 200)
        source_title = self._text(hit.get("source_title"), 200)
        pages = self._pages(hit)
        chapter_no = self._positive_int(hit.get("chapter_no"))
        # A citation must be traceable to a concrete corpus record and printed page.
        if not chunk_id or not source_title or not pages:
            return None
        if chunk_id in self._by_chunk_id:
            return self._by_chunk_id[chunk_id]

        item = {
            "evidence_id": f"E{len(self._ordered) + 1}",
            "chunk_id": chunk_id,
            "chunk_type": self._text(hit.get("chunk_type"), 40),
            "source_title": source_title,
            "source_author": self._text(hit.get("source_author"), 200),
            "chapter_no": chapter_no,
            "chapter_title": self._text(hit.get("chapter_title"), 200),
            "section_id": self._text(hit.get("section_id"), 40),
            "section_title": self._text(hit.get("section_title"), 200),
            "printed_pages": pages,
            "asset_no": self._text(hit.get("asset_no"), 80),
            "asset_type": self._text(hit.get("asset_type"), 40),
            "image_path": self._text(hit.get("image_path"), 500),
            "retrieval_method": self._text(hit.get("retrieval_method"), 60),
        }
        self._by_chunk_id[chunk_id] = item
        self._ordered.append(item)
        return item

    def annotate_tool_result(self, result: dict[str, Any]) -> dict[str, Any]:
        """Copy a tool result and add evidence IDs to its hits for the LLM."""
        self.knowledge_search_attempted = True
        enriched = copy.deepcopy(result)
        if not isinstance(enriched, dict) or not enriched.get("ok"):
            return enriched
        data = enriched.get("data")
        if not isinstance(data, dict):
            return enriched
        hits = data.get("hits")
        if not isinstance(hits, list):
            return enriched

        support_check = data.get("query_support_check")
        if isinstance(support_check, dict) and support_check.get("blocked") is True:
            self.query_support_blocked = True
            for term in support_check.get("missing_anchors", []):
                if isinstance(term, str) and term and term not in self.unsupported_query_anchors:
                    self.unsupported_query_anchors.append(term)
            # These hits are nearest neighbours, not evidence for the missing named
            # technology. Clear earlier candidates too: the question's core named
            # technology is absent from the accepted corpus.
            self._by_chunk_id.clear()
            self._ordered.clear()

        if self.query_support_blocked:
            for hit in hits:
                if isinstance(hit, dict):
                    hit["citation_eligible"] = False
                    hit.pop("evidence_id", None)
            terms = "、".join(self.unsupported_query_anchors)
            data["citation_instruction"] = (
                f"本轮问题包含技术名称{terms}，但这些名称未出现在当前全部已验收语料中。"
                "本次检索命中只是相似候选，不是该技术或其实现步骤的教材证据。"
                "不得引用这些候选命中；应限定为当前已验收知识库未找到可核验依据。"
            )
            return enriched

        for hit in hits:
            if not isinstance(hit, dict):
                continue
            self.knowledge_hit_count += 1
            evidence = self._register_hit(hit)
            if evidence is not None:
                hit["evidence_id"] = evidence["evidence_id"]
            else:
                self.untraceable_hit_count += 1
                hit["citation_eligible"] = False
        data["citation_instruction"] = (
            "回答教材事实时，只能引用本次检索命中中提供的 evidence_id，"
            "并在相关句段末尾使用精确标记【E1】格式；不得自行编写章节或页码。"
        )
        return enriched

    @staticmethod
    def _page_label(pages: list[int]) -> str:
        if not pages:
            return "印刷页码未记录"
        if len(pages) == 1:
            return f"印刷页{pages[0]}"
        if pages == list(range(pages[0], pages[-1] + 1)):
            return f"印刷页{pages[0]}—{pages[-1]}"
        return "印刷页" + "、".join(str(p) for p in pages)

    @classmethod
    def _label(cls, evidence: dict[str, Any], index: int) -> str:
        parts = [f"《{evidence['source_title']}》"]
        chapter_no = evidence.get("chapter_no")
        chapter_title = evidence.get("chapter_title")
        if chapter_no is not None:
            chapter = f"第{chapter_no}章"
            if chapter_title:
                chapter += f"“{chapter_title}”"
            parts.append(chapter)
        section_id = evidence.get("section_id")
        section_title = evidence.get("section_title")
        if section_id or section_title:
            section = f"§{section_id}" if section_id else ""
            if section_title:
                section += f"“{section_title}”"
            parts.append(section)
        if evidence.get("asset_no"):
            parts.append(evidence["asset_no"])
        parts.append(cls._page_label(evidence["printed_pages"]))
        return f"【{index}】" + "，".join(parts) + "。"

    def finalize(self, answer: str) -> CitationResult:
        """Replace model markers with numbered citations backed by corpus metadata.

        If a textbook answer has evidence but no valid citation marker, fail closed
        rather than display an apparently sourced but unverifiable answer.
        """
        answer = answer.strip() if isinstance(answer, str) else ""
        if not self.knowledge_search_attempted:
            return CitationResult(answer=answer, status="not_required")

        used: list[str] = []
        invalid: list[str] = []
        for match in _MARKER_RE.finditer(answer):
            marker = match.group(1) or match.group(2)
            if marker not in self._ordered_ids():
                if marker not in invalid:
                    invalid.append(marker)
            elif marker not in used:
                used.append(marker)

        if not self._ordered:
            if self.query_support_blocked:
                terms = "、".join(self.unsupported_query_anchors)
                detail = f"（未在已验收语料中找到技术名称：{terms}）" if terms else ""
                return CitationResult(
                    answer=(
                        "当前已发布的知识库中未找到能够支持该问题的教材证据"
                        + detail
                        + "。因此无法根据现有语料确认教材是否提供相关内容；此判断仅限当前已验收语料，"
                        "不代表尚未入库章节的内容。"
                    ),
                    status="no_evidence",
                    warnings=["检索返回的相似候选与查询中的命名技术不匹配，已禁止将其作为引用证据。"],
                    evidence_count=0,
                )
            if invalid:
                return CitationResult(
                    answer="本次检索没有返回可核验的教材证据，因此不能展示带教材引用的结论。",
                    status="invalid", warnings=["模型输出了本次检索中不存在的证据编号，已拒绝该回答。"],
                    evidence_count=0,
                )
            if self.knowledge_hit_count:
                return CitationResult(
                    answer="检索返回了教材片段，但缺少可核验的教材名称或印刷页码元数据。为避免提供无法追溯的出处，本次暂不输出答案正文。",
                    status="untraceable",
                    warnings=["检索命中缺少生成正式教材引用所需的来源元数据。"],
                    evidence_count=0,
                )
            return CitationResult(answer=answer, status="no_evidence", evidence_count=0)

        if not used:
            reason = "模型未提供有效的教材证据标记。" if not invalid else "模型提供的教材证据编号均不存在。"
            return CitationResult(
                answer="已检索到相关教材内容，但未能建立有效的答案—证据引用关系。为避免展示无法核验的教材结论，本次暂不输出答案正文。请重试。",
                status="invalid" if invalid else "missing",
                warnings=[reason], evidence_count=len(self._ordered),
            )

        index_by_id = {evidence_id: i + 1 for i, evidence_id in enumerate(used)}

        def replace(match: re.Match[str]) -> str:
            marker = match.group(1) or match.group(2)
            index = index_by_id.get(marker)
            return f"【{index}】" if index is not None else ""

        cleaned = _MARKER_RE.sub(replace, answer)
        citations = []
        for evidence_id in used:
            evidence = next(item for item in self._ordered if item["evidence_id"] == evidence_id)
            index = index_by_id[evidence_id]
            citations.append({**evidence, "index": index, "label": self._label(evidence, index)})

        warnings = []
        status = "verified"
        if invalid or self.untraceable_hit_count:
            status = "partial"
        if invalid:
            warnings.append("模型还输出了无效证据编号，已删除这些标记；其余引用均可回溯到教材语料。")
        if self.untraceable_hit_count:
            warnings.append("部分检索命中缺少完整来源元数据，未被纳入可引用证据。")
        return CitationResult(answer=cleaned, citations=citations, status=status,
                              warnings=warnings, evidence_count=len(self._ordered))

    def _ordered_ids(self) -> set[str]:
        return {item["evidence_id"] for item in self._ordered}

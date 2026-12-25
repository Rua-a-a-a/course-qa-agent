"""Offline text extraction, page mapping, and conservative chunking.

The parser never performs OCR. PDF pages must already contain an extractable text
layer. Printed textbook page numbers are detected from explicit page markers or
page-footer text; PDF page indices are retained only as internal metadata.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_CHUNK_CHARS = 700

_PAGE_MARKER_PATTERNS = (
    re.compile(r"^\s*\[\s*(?:教材)?印刷页码\s*[:：]\s*(\d+)\s*\]\s*$", re.I),
    re.compile(r"^\s*\[\s*printed_page\s*:\s*(\d+)\s*\]\s*$", re.I),
    re.compile(r"^\s*<!--\s*(?:printed_page|印刷页码)\s*[:：]\s*(\d+)\s*-->\s*$", re.I),
    re.compile(r"^\s*【\s*(?:教材)?印刷页码\s*[:：]\s*(\d+)\s*】\s*$", re.I),
    re.compile(r"^\s*---\s*(?:教材)?印刷页码\s*[:：]\s*(\d+)\s*---\s*$", re.I),
    re.compile(r"^\s*\[\[\s*PAGE\s*:\s*(\d+)\s*\]\]\s*$", re.I),
)
_CHAPTER_RE = re.compile(r"^\s*(?:#{1,6}\s*)?第\s*(\d+)\s*章\s*(.*?)\s*$")
_SECTION_RE = re.compile(r"^\s*(?:#{1,6}\s*)?(\d{1,3}(?:\.\d{1,3}){1,3})\s*[、.．]?\s*(\S.*?)\s*$")
_MARKDOWN_HEADING_RE = re.compile(r"^\s*(#{1,6})\s+(.+?)\s*$")
_FOOTER_NUMBER_PATTERNS = (
    re.compile(r"^\s*(?:[—–−-]\s*)?(\d{1,4})(?:\s*[—–−-])?\s*$"),
    re.compile(r"^\s*第\s*(\d{1,4})\s*页\s*$", re.I),
    re.compile(r"^\s*page\s+(\d{1,4})\s*$", re.I),
)
_FORMULA_RE = re.compile(r"(?:\\\(|\\\[|\\begin\{|[=∑∫√≤≥≈≠±×÷∞→↔∂∆])")


class DocumentParseError(ValueError):
    """A source file cannot be parsed under the current no-OCR policy."""


@dataclass
class SourcePage:
    text: str
    printed_page: int | None
    pdf_file_page_index: int | None = None


def _positive_page_marker(line: str) -> int | None:
    normalized = unicodedata.normalize("NFKC", line)
    for pattern in _PAGE_MARKER_PATTERNS:
        match = pattern.match(normalized)
        if match:
            value = int(match.group(1))
            return value if value > 0 else None
    return None


def _footer_number(line: str) -> int | None:
    normalized = unicodedata.normalize("NFKC", line).strip()
    for pattern in _FOOTER_NUMBER_PATTERNS:
        match = pattern.match(normalized)
        if match:
            value = int(match.group(1))
            return value if value > 0 else None
    return None


def _detect_printed_page_from_text(text: str) -> int | None:
    """Conservative fallback for PDF extractors that do not expose coordinates."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    explicit = [page for line in lines for page in [_positive_page_marker(line)] if page]
    if explicit:
        return explicit[-1] if len(set(explicit)) == 1 else None
    candidates = [page for line in lines[-8:] for page in [_footer_number(line)] if page]
    unique = sorted(set(candidates))
    return unique[0] if len(unique) == 1 else None


def _detect_printed_page_fitz(page: Any, text: str) -> int | None:
    """Use bottom-page text blocks where possible; never substitute PDF page index."""
    explicit = [page_no for line in text.splitlines() for page_no in [_positive_page_marker(line)] if page_no]
    if explicit:
        return explicit[-1] if len(set(explicit)) == 1 else None

    candidates: set[int] = set()
    try:
        height = float(page.rect.height)
        for block in page.get_text("blocks"):
            if len(block) < 5 or float(block[1]) < height * 0.82:
                continue
            for line in str(block[4]).splitlines():
                number = _footer_number(line)
                if number is not None:
                    candidates.add(number)
    except Exception:
        candidates.clear()

    if len(candidates) == 1:
        return next(iter(candidates))
    if not candidates:
        return _detect_printed_page_from_text(text)
    return None


def _remove_page_marker_lines(text: str) -> str:
    kept = []
    for line in text.splitlines():
        if _positive_page_marker(line) is not None:
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _remove_one_footer_number(text: str, printed_page: int) -> str:
    """Remove only the last matching footer line, not numbered body paragraphs."""
    lines = text.splitlines()
    lower = max(0, len(lines) - 8)
    for index in range(len(lines) - 1, lower - 1, -1):
        if _footer_number(lines[index]) == printed_page:
            del lines[index]
            break
    return "\n".join(lines).strip()


def _extract_pdf_pages(path: Path) -> tuple[list[SourcePage], list[str]]:
    pages: list[SourcePage] = []
    warnings: list[str] = []
    total_chars = 0
    empty_pages = 0

    try:
        import fitz  # PyMuPDF
    except ImportError:
        fitz = None

    if fitz is not None:
        try:
            pdf = fitz.open(str(path))
            if getattr(pdf, "needs_pass", False):
                raise DocumentParseError("PDF 已加密，无法读取文本。请先解除文件密码后再上传。")
            for index, page in enumerate(pdf):
                text = page.get_text("text") or ""
                if not text.strip():
                    empty_pages += 1
                    continue
                printed_page = _detect_printed_page_fitz(page, text)
                cleaned = _remove_page_marker_lines(text)
                if printed_page is not None:
                    cleaned = _remove_one_footer_number(cleaned, printed_page)
                if cleaned:
                    pages.append(SourcePage(cleaned, printed_page, index))
                    total_chars += len(re.sub(r"\s+", "", cleaned))
            pdf.close()
        except DocumentParseError:
            raise
        except Exception as exc:
            raise DocumentParseError(f"PDF 无法读取或文本提取失败：{type(exc).__name__}。") from None
    else:
        try:
            from pypdf import PdfReader
        except ImportError:
            raise DocumentParseError(
                "当前环境缺少 PDF 文本解析库。请安装 PyMuPDF（推荐）或 pypdf；本功能不会执行 OCR。"
            ) from None
        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted:
                raise DocumentParseError("PDF 已加密，无法读取文本。请先解除文件密码后再上传。")
            for index, page in enumerate(reader.pages):
                text = page.extract_text() or ""
                if not text.strip():
                    empty_pages += 1
                    continue
                printed_page = _detect_printed_page_from_text(text)
                cleaned = _remove_page_marker_lines(text)
                if printed_page is not None:
                    cleaned = _remove_one_footer_number(cleaned, printed_page)
                if cleaned:
                    pages.append(SourcePage(cleaned, printed_page, index))
                    total_chars += len(re.sub(r"\s+", "", cleaned))
        except DocumentParseError:
            raise
        except Exception as exc:
            raise DocumentParseError(f"PDF 无法读取或文本提取失败：{type(exc).__name__}。") from None

    if not pages or total_chars < 20:
        raise DocumentParseError(
            "PDF 未检测到足够的可提取文本层。请先使用现有离线 OCR 流程生成含文本层的 PDF，再上传；系统不会在此处自动 OCR。"
        )
    if empty_pages:
        warnings.append(f"有 {empty_pages} 个 PDF 页面未提取到文本，已跳过。")
    missing_page_count = sum(1 for page in pages if page.printed_page is None)
    if missing_page_count:
        warnings.append(
            f"有 {missing_page_count} 个内容页未能可靠识别教材印刷页码；请在审核时人工补充，不能使用 PDF 页序代替。"
        )
    return pages, warnings


def _split_text_pages(text: str) -> list[SourcePage]:
    pages: list[SourcePage] = []
    current_page: int | None = None
    buffer: list[str] = []
    marker_seen = False

    for line in text.splitlines():
        marker = _positive_page_marker(line)
        if marker is not None:
            marker_seen = True
            if buffer:
                pages.append(SourcePage("\n".join(buffer).strip(), current_page, None))
            current_page = marker
            buffer = []
        else:
            buffer.append(line)

    if buffer or not pages:
        pages.append(SourcePage("\n".join(buffer).strip(), current_page, None))

    if not marker_seen:
        return [SourcePage(text.strip(), None, None)]
    return [page for page in pages if page.text.strip()]


def _is_heading_line(line: str) -> bool:
    candidate = line.strip()
    if _CHAPTER_RE.match(candidate) or _SECTION_RE.match(candidate):
        return True
    return bool(_MARKDOWN_HEADING_RE.match(candidate))


def _paragraphs(text: str) -> list[str]:
    """Split on blank lines and numbered/Markdown heading boundaries."""
    paragraphs: list[str] = []
    buffer: list[str] = []
    in_fence = False

    def flush() -> None:
        nonlocal buffer
        value = "\n".join(buffer).strip()
        if value:
            paragraphs.append(value)
        buffer = []

    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            buffer.append(line)
            continue
        if not stripped:
            flush()
            continue
        if not in_fence and _is_heading_line(line) and buffer:
            flush()
        buffer.append(line)
    flush()
    return paragraphs


def _update_heading_state(paragraph: str, state: dict[str, Any]) -> bool:
    first_line = next((line.strip() for line in paragraph.splitlines() if line.strip()), "")
    chapter = _CHAPTER_RE.match(first_line)
    if chapter:
        state["chapter_no"] = int(chapter.group(1))
        state["chapter_title"] = chapter.group(2).strip(" ：:、.") or None
        state["section_id"] = None
        state["section_title"] = None
        return True

    section = _SECTION_RE.match(first_line)
    if section:
        section_id = section.group(1)
        state["section_id"] = section_id
        state["section_title"] = section.group(2).strip(" ：:、.") or None
        if state.get("chapter_no") is None:
            state["chapter_no"] = int(section_id.split(".", 1)[0])
        return True

    markdown = _MARKDOWN_HEADING_RE.match(first_line)
    if markdown:
        title = markdown.group(2).strip()
        # Unnumbered headings are retained for review but are not considered
        # sufficient chapter/section metadata for publication.
        state["section_id"] = None
        state["section_title"] = title or None
        return True
    return False


def _split_long_paragraph(value: str, max_chars: int) -> list[str]:
    if len(value) <= max_chars:
        return [value]
    sentences = re.split(r"(?<=[。！？!?；;])", value)
    parts: list[str] = []
    current = ""
    for sentence in sentences:
        if not sentence:
            continue
        if len(sentence) > max_chars:
            if current:
                parts.append(current)
                current = ""
            for start in range(0, len(sentence), max_chars):
                parts.append(sentence[start:start + max_chars])
            continue
        if current and len(current) + len(sentence) > max_chars:
            parts.append(current)
            current = sentence
        else:
            current += sentence
    if current:
        parts.append(current)
    return parts or [value[:max_chars]]


def _make_chunk(
    *, document_id: str,
    chunk_idx: int,
    content: str,
    page: SourcePage,
    state: dict[str, Any],
    source_title: str,
    source_file: str,
    source_pdf_sha256: str | None,
) -> dict[str, Any]:
    printed_pages = [page.printed_page] if page.printed_page is not None else []
    pdf_indices = [page.pdf_file_page_index] if page.pdf_file_page_index is not None else []
    rag_ready = bool(
        content.strip()
        and printed_pages
        and state.get("chapter_no")
        and state.get("chapter_title")
        and state.get("section_id")
        and state.get("section_title")
    )
    chapter_no = state.get("chapter_no")
    chapter_title = state.get("chapter_title")
    return {
        "id": f"{document_id}_c{chunk_idx:04d}",
        "chunk_idx": chunk_idx,
        "content": content.strip(),
        "source_file": source_file,
        "course": "软件工程",
        "chapter": f"第{chapter_no}章 {chapter_title}" if chapter_no and chapter_title else "待人工校验",
        "chunk_type": "body_text",
        "chapter_no": chapter_no,
        "chapter_title": chapter_title,
        "section_id": state.get("section_id"),
        "section_title": state.get("section_title"),
        "printed_page_start": min(printed_pages) if printed_pages else None,
        "printed_page_end": max(printed_pages) if printed_pages else None,
        "printed_pages_json": json.dumps(printed_pages, ensure_ascii=False),
        "pdf_file_page_indices_json": json.dumps(pdf_indices),
        "source_page_ids_json": "[]",
        "source_title": source_title,
        "source_author": None,
        "source_pdf_sha256": source_pdf_sha256,
        "content_hash": hashlib.sha256(content.strip().encode("utf-8")).hexdigest(),
        "contains_formula": int(bool(_FORMULA_RE.search(content))),
        "rag_ready": int(rag_ready),
        "review_status": "pending_review",
        "asset_id": None,
        "asset_type": None,
        "asset_no": None,
        "image_path": None,
        "label": None,
        "metadata_json": json.dumps(
            {"parser": "text_parser_v1", "pdf_file_page_indices": pdf_indices},
            ensure_ascii=False,
        ),
        "vector_status": "pending",
        "vector_error": None,
        "indexed_at": None,
        "status": "active",
    }


def build_chunks(
    pages: list[SourcePage],
    *,
    document_id: str,
    source_title: str,
    source_file: str,
    source_pdf_sha256: str | None = None,
    max_chars: int = MAX_CHUNK_CHARS,
) -> tuple[list[dict[str, Any]], list[str]]:
    if not pages:
        raise DocumentParseError("文件中没有可处理的文本内容。")
    if type(max_chars) is not int or max_chars < 100:
        raise ValueError("max_chars must be an integer >= 100")

    state: dict[str, Any] = {
        "chapter_no": None,
        "chapter_title": None,
        "section_id": None,
        "section_title": None,
    }
    chunks: list[dict[str, Any]] = []

    for page in pages:
        if not page.text.strip():
            continue
        buffer: list[str] = []
        buffer_meta: dict[str, Any] | None = None
        buffer_len = 0
        pending_heading: list[str] = []

        def flush() -> None:
            nonlocal buffer, buffer_meta, buffer_len
            if not buffer or buffer_meta is None:
                return
            chunks.append(_make_chunk(
                document_id=document_id,
                chunk_idx=len(chunks) + 1,
                content="\n\n".join(buffer),
                page=page,
                state=buffer_meta,
                source_title=source_title,
                source_file=source_file,
                source_pdf_sha256=source_pdf_sha256,
            ))
            buffer = []
            buffer_meta = None
            buffer_len = 0

        for paragraph in _paragraphs(page.text):
            _update_heading_state(paragraph, state)
            first_line = next((line.strip() for line in paragraph.splitlines() if line.strip()), "")
            heading_only = len([line for line in paragraph.splitlines() if line.strip()]) == 1 and _is_heading_line(first_line)
            if heading_only:
                pending_heading.append(paragraph)
                continue

            content_paragraph = "\n\n".join([*pending_heading, paragraph]) if pending_heading else paragraph
            pending_heading.clear()
            meta = dict(state)
            for part in _split_long_paragraph(content_paragraph, max_chars):
                if buffer and (meta != buffer_meta or buffer_len + len(part) + 2 > max_chars):
                    flush()
                if buffer_meta is None:
                    buffer_meta = dict(meta)
                buffer.append(part)
                buffer_len += len(part) + 2
        # A dangling heading is metadata only; it is not useful as a standalone RAG chunk.
        flush()

    if not chunks:
        raise DocumentParseError("没有提取到可用的正文段落。")

    warnings: list[str] = []
    missing_pages = sum(1 for chunk in chunks if not chunk["printed_page_start"])
    missing_structure = sum(
        1 for chunk in chunks
        if not (chunk["chapter_no"] and chunk["chapter_title"] and chunk["section_id"] and chunk["section_title"])
    )
    if missing_pages:
        warnings.append(f"{missing_pages} 个 Chunk 缺少教材印刷页码，请人工补充。")
    if missing_structure:
        warnings.append(f"{missing_structure} 个 Chunk 缺少完整章节/小节信息，请人工补充。")
    return chunks, warnings


def parse_document_file(
    path: str | Path,
    *,
    file_type: str,
    document_id: str,
    source_title: str,
    source_file: str,
    source_pdf_sha256: str | None = None,
) -> dict[str, Any]:
    file_path = Path(path)
    if not file_path.is_file():
        raise DocumentParseError("上传的原始文件不存在，无法处理。")

    if file_type == "pdf":
        pages, extraction_warnings = _extract_pdf_pages(file_path)
    elif file_type in {"txt", "md"}:
        try:
            text = file_path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            raise DocumentParseError("TXT/Markdown 文件必须使用 UTF-8 编码。") from None
        except OSError:
            raise DocumentParseError("无法读取上传文件。") from None
        pages = _split_text_pages(text)
        extraction_warnings = []
    else:
        raise DocumentParseError("不支持的文件类型。")

    chunks, chunk_warnings = build_chunks(
        pages,
        document_id=document_id,
        source_title=source_title,
        source_file=source_file,
        source_pdf_sha256=source_pdf_sha256,
    )
    warnings = list(dict.fromkeys(extraction_warnings + chunk_warnings))
    return {
        "chunks": chunks,
        "chunk_count": len(chunks),
        "rag_ready_count": sum(chunk["rag_ready"] for chunk in chunks),
        "needs_review_count": sum(not chunk["rag_ready"] for chunk in chunks),
        "source_page_count": len(pages),
        "warnings": warnings,
    }

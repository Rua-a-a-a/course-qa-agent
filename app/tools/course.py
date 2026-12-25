"""Project configuration, not a live index health check or textbook evidence."""
from .models import CourseInfoArgs
from app.managed_index import active_records

# Planned course scope; actual coverage comes from published records.
COURSE_NAME = "软件工程"
TEXTBOOK_TITLE = "软件工程导论（第6版）"
TEXTBOOK_AUTHORS = ("张海藩", "牟永敏")
PLANNED_CHAPTERS = tuple(range(1, 9))
INITIAL_CHAPTERS = (1, 2, 3)
ACTIVE_CHAPTERS = ((1, "软件工程学概述"), (2, "可行性研究"), (3, "需求分析"))


def course_info(args: CourseInfoArgs) -> dict:
    textbook = {"title": TEXTBOOK_TITLE, "authors": list(TEXTBOOK_AUTHORS)}
    active = sorted({(r["chapter_no"],r["chapter_title"]) for r in active_records() if r.get("chapter_no") and r.get("chapter_title")})
    coverage = {"planned_chapters": list(PLANNED_CHAPTERS),
                "initial_validation_chapters": list(INITIAL_CHAPTERS),
                "accepted_corpus_chapters": [n for n, _ in active],
                "not_yet_in_corpus": [n for n in PLANNED_CHAPTERS if n not in dict(active)],
                "note": "计划覆盖第1—8章；当前范围来自 SQLite 已发布有效语料，不表示实时向量库健康状态。"}
    chapters = [{"chapter_no": n, "chapter_title": title} for n, title in active]
    data = {"source": "项目课程配置及已发布知识库范围（非教材正文引用）", "query_type": args.query_type,
            "course_name": COURSE_NAME}
    if args.query_type in ("overview", "textbook"):
        data["textbook"] = textbook
    if args.query_type in ("overview", "coverage", "chapters"):
        data["coverage"] = coverage
    if args.query_type in ("overview", "chapters"):
        data["chapters"] = chapters
    return data

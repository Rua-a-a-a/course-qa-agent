import argparse
import json
from .corpus import load_corpus, statistics
from .store import build_index, open_index, knowledge_base_search


def main():
    p = argparse.ArgumentParser(description="课程知识库检索")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("validate")
    b = sub.add_parser("build")
    b.add_argument("--rebuild", action="store_true", help="重新构建本地知识库索引")
    sub.add_parser("status")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--top-k", type=int, default=5, help="稠密检索候选块数量")
    s.add_argument("--chapter", type=int)
    s.add_argument("--chunk-type", choices=["body_text", "visual_asset"])
    s.add_argument("--context-window", type=int, choices=range(0, 6), default=2,
                   help="同一小节内向前/向后扩展的正文块数量（默认：2）")
    s.add_argument("--no-context-expansion", action="store_true",
                   help="关闭相邻正文块扩展")
    s.add_argument("--comparison-top-k", type=int, default=3,
                   help="比较型问题每个比较对象的补充检索数量（默认：3）")
    s.add_argument("--no-comparison-expansion", action="store_true",
                   help="关闭比较型问题的双侧补充检索")
    s.add_argument("--json", action="store_true")
    a = p.parse_args()
    if a.command == "validate":
        print(json.dumps(statistics(load_corpus()), ensure_ascii=False, indent=2))
    elif a.command == "build":
        print(f"Index ready: {build_index(a.rebuild)} records")
    elif a.command == "status":
        col = open_index()
        print(json.dumps({"count": col.count(), "metadata": col.metadata}, ensure_ascii=False, indent=2))
    else:
        hits = knowledge_base_search(
            a.query, a.top_k, a.chapter, a.chunk_type,
            expand_context=not a.no_context_expansion,
            context_window=a.context_window,
            comparison_expansion=not a.no_comparison_expansion,
            comparison_top_k=a.comparison_top_k,
        )
        if a.json:
            print(json.dumps(hits, ensure_ascii=False, indent=2))
        elif not hits:
            print("没有符合筛选条件的检索块。")
        else:
            for i, r in enumerate(hits, 1):
                pages = ", ".join(map(str, r["printed_pages"]))
                if r.get("retrieval_method") == "exact_asset_no":
                    rank = "编号精确匹配"
                elif r.get("retrieval_method") == "comparison_side":
                    rank = (f"比较项补充检索 | {r.get('comparison_term', '')} "
                            f"| 子查询排名 {r.get('comparison_rank', i)}")
                elif r.get("is_context_expansion"):
                    rank = f"相邻上下文 | 来源 {', '.join(r.get('context_source_chunk_ids', []))}"
                else:
                    rank = f"相似度 {r['similarity']:.4f} | Dense Rank {r.get('dense_rank', i)}"
                print(f"\n[{i}] {rank} | {r['source_title']} | 第{r['chapter_no']}章 {r['chapter_title']} | {r['section_id']} {r['section_title']} | 印刷页 {pages}")
                print(f"ID: {r['chunk_id']} | {r['chunk_type']}")
                print(r["text"])
                if r.get("image_path"):
                    print("图像: data/" + r["image_path"])


if __name__ == "__main__":
    main()

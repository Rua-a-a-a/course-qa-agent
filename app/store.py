import re
import unicodedata

from .config import DB_DIR, COLLECTION, MODEL, DIMENSION, MAX_LENGTH
from .corpus import load_corpus, corpus_hash, metadata, restore_metadata
from .metadata_errata import apply_metadata_errata


# Comparison expansion is deliberately conservative: it only activates when the
# query explicitly asks for a difference/comparison between two named concepts.
_COMPARISON_PATTERNS = (
    re.compile(
        r"(?P<left>.+?)\s*(?:与|和|、)\s*(?P<right>.+?)\s*"
        r"(?:之间)?\s*(?:的)?\s*(?:主要|核心|本质)?\s*"
        r"(?:有什么|有何|有哪些)?\s*(?:区别|差异|异同|不同|对比|比较)"
    ),
    re.compile(
        r"(?P<left>.+?)\s*(?:相比|相较于)\s*(?P<right>.+?)\s*"
        r"(?:有什么|有何|的)?\s*(?:区别|差异|不同)"
    ),
)


def client():
    import chromadb
    DB_DIR.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(DB_DIR))


def build_index(rebuild=False):
    from .database import get_db_path
    if get_db_path().is_file() and rebuild:
        raise RuntimeError("禁止重建基准索引；请使用资料发布流程。")
    from .embedding import embed
    records = load_corpus()
    fingerprint = corpus_hash()
    db = client()
    existing = any(c.name == COLLECTION for c in db.list_collections())
    if existing and not rebuild:
        col = db.get_collection(COLLECTION, embedding_function=None)
        m = col.metadata or {}
        if (m.get("ready") is True and m.get("corpus_sha256") == fingerprint
                and m.get("model") == MODEL and m.get("dimension") == DIMENSION
                and m.get("max_length") == MAX_LENGTH and col.count() == len(records)):
            return col.count()
        raise RuntimeError("Index incomplete/outdated; use build --rebuild")
    # Do not recreate the protected original collection when SQLite exists.
    if get_db_path().is_file():
        raise RuntimeError("禁止创建或重建基准索引；请检查已有索引。")
    # Compute before replacing existing collection; avoid deleting a usable index on model failure.
    vectors = embed([r["text"] for r in records])
    if existing:
        db.delete_collection(COLLECTION)
    info = {"model": MODEL, "dimension": DIMENSION, "max_length": MAX_LENGTH,
            "corpus_sha256": fingerprint, "ready": False, "expected_count": len(records)}
    col = db.create_collection(COLLECTION, embedding_function=None,
                               configuration={"hnsw": {"space": "cosine"}}, metadata=info)
    for i in range(0, len(records), 64):
        part = records[i:i+64]
        col.add(ids=[r["chunk_id"] for r in part], documents=[r["text"] for r in part],
                metadatas=[metadata(r) for r in part], embeddings=vectors[i:i+64])
    if col.count() != len(records):
        raise RuntimeError("Index record count mismatch")
    col.modify(metadata={**info, "ready": True})
    return col.count()


def open_index():
    col = client().get_collection(COLLECTION, embedding_function=None)
    m = col.metadata or {}
    if (m.get("ready") is not True or m.get("corpus_sha256") != corpus_hash()
        or m.get("model") != MODEL or m.get("dimension") != DIMENSION
        or m.get("max_length") != MAX_LENGTH or col.count() != m.get("expected_count")):
        raise RuntimeError("Index incomplete/outdated; use build --rebuild")
    return col


def format_hits(raw, row_index=0, retrieval_method="dense"):
    """Format one Chroma query row while preserving its own ranking semantics."""
    hits = []
    for rank, (cid, doc, meta, distance) in enumerate(zip(
        raw["ids"][row_index], raw["documents"][row_index],
        raw["metadatas"][row_index], raw["distances"][row_index]
    ), start=1):
        hit = restore_metadata(meta)
        hit.update(
            chunk_id=cid,
            text=doc,
            cosine_distance=float(distance),
            similarity=1-float(distance),
            retrieval_method=retrieval_method,
            dense_rank=rank if retrieval_method == "dense" else None,
            is_context_expansion=False,
            context_source_chunk_ids=[],
        )
        hits.append(hit)
    return hits


def comparison_terms(query):
    """Extract two comparison subjects from explicit Chinese comparison queries.

    Examples:
      - 瀑布模型与快速原型模型的主要区别是什么？
      - 比较瀑布模型和快速原型模型的区别
      - 结构化方法相比面向对象方法有什么差异？

    Ordinary conjunctions without a comparison marker do not trigger expansion.
    """
    normalized = unicodedata.normalize("NFKC", query).strip()
    for pattern in _COMPARISON_PATTERNS:
        match = pattern.search(normalized)
        if not match:
            continue
        terms = []
        for raw_term in (match.group("left"), match.group("right")):
            term = raw_term.strip()
            term = re.sub(
                r"^(?:(?:请问|请|试|简要|简单|比较|对比|分析|说明|谈谈)\s*)+", "", term
            )
            term = re.sub(
                r"(?:之间|有什么|有何|有哪些|是什么|如何|主要|核心|本质|两种方法|两种模型|两类方法)$",
                "", term,
            )
            term = term.strip(" \t，,：:；;？?。.")
            if term:
                terms.append(term)
        if len(terms) == 2 and terms[0] != terms[1]:
            return terms
    return None


def asset_numbers(query):
    # Full-width digits/dots and spaces are normalized; avoid prefix matches (1.1 vs 1.10).
    normalized = unicodedata.normalize("NFKC", query)
    matches = re.finditer(r"(图|表)\s*(\d+)\s*[.、-]\s*(\d+)(?!\d|\.\d)", normalized)
    return list(dict.fromkeys(f"{m[1]}{int(m[2])}.{int(m[3])}" for m in matches))


def combine_filters(filters):
    return {"$and": filters} if len(filters) > 1 else filters[0] if filters else None


def exact_asset_hits(col, numbers, filters, top_k):
    # Metadata lookup, not cosine ranking. Missing identifiers must not return another figure.
    where = combine_filters([*filters, {"asset_no": {"$in": numbers}}])
    raw = col.get(where=where, include=["documents", "metadatas"])
    hits = []
    for cid, doc, meta in zip(raw["ids"], raw["documents"], raw["metadatas"]):
        hit = restore_metadata(meta)
        hit.update(chunk_id=cid, text=doc, cosine_distance=None, similarity=None,
                   retrieval_method="exact_asset_no", dense_rank=None,
                   is_context_expansion=False, context_source_chunk_ids=[])
        hits.append(hit)
    hits.sort(key=lambda r: (numbers.index(r["asset_no"]), r["chunk_id"]))
    return hits[:top_k]


def _query_one(col, vector, top_k, where, retrieval_method="dense"):
    args = {
        "query_embeddings": [vector],
        "n_results": top_k,
        "include": ["documents", "metadatas", "distances"],
    }
    if where is not None:
        args["where"] = where
    return format_hits(col.query(**args), retrieval_method=retrieval_method)


def _merge_comparison_hits(dense_hits, comparison_groups):
    """Append per-subject retrieval hits without comparing scores across queries."""
    by_id = {hit["chunk_id"]: hit for hit in dense_hits}
    comparison_hits = []
    for term, side_query, hits in comparison_groups:
        for side_rank, hit in enumerate(hits, start=1):
            chunk_id = hit["chunk_id"]
            existing = by_id.get(chunk_id)
            if existing is not None:
                matched = existing.setdefault("comparison_terms_matched", [])
                if term not in matched:
                    matched.append(term)
                continue

            hit.update(
                retrieval_method="comparison_side",
                dense_rank=None,
                is_context_expansion=False,
                context_source_chunk_ids=[],
                comparison_term=term,
                comparison_query=side_query,
                comparison_rank=side_rank,
                comparison_terms_matched=[term],
            )
            by_id[chunk_id] = hit
            comparison_hits.append(hit)
    return dense_hits + comparison_hits


def expand_context_hits(hits, window=2, records=None):
    """Add nearby accepted body-text chunks from the exact same chapter/section.

    Original dense results remain first. Comparison-side retrieval results follow,
    then adjacent context chunks. Scores/ranks from different query strings are
    never mixed: only the original query hits receive a dense_rank.
    Expansion never crosses chapter/section boundaries and never expands visual assets.
    """
    if not hits or window == 0:
        return hits
    if type(window) is not int or not 0 <= window <= 5:
        raise ValueError("context_window must be an integer from 0 to 5")

    records = load_corpus() if records is None else records
    groups = {}
    for record in records:  # load_corpus preserves the curated source order
        if record.get("chunk_type") != "body_text":
            continue
        key = (record.get("doc_id"), record.get("chapter_no"), record.get("section_id"))
        groups.setdefault(key, []).append(record)

    base_ids = {hit.get("chunk_id") for hit in hits}
    retrieval_seeds = []
    context_by_id = {}
    context_order = []
    dense_counter = 0

    for original in hits:
        seed = dict(original)
        seed.setdefault("is_context_expansion", False)
        seed.setdefault("context_source_chunk_ids", [])
        if seed.get("retrieval_method", "dense") == "dense":
            dense_counter += 1
            seed.setdefault("dense_rank", dense_counter)
        else:
            seed.setdefault("dense_rank", None)
        retrieval_seeds.append(seed)

        if seed.get("chunk_type") != "body_text":
            continue
        key = (seed.get("doc_id"), seed.get("chapter_no"), seed.get("section_id"))
        group = groups.get(key, [])
        if not group:
            continue
        seed_id = seed.get("chunk_id")
        position = next((i for i, record in enumerate(group) if record["chunk_id"] == seed_id), None)
        if position is None:
            continue

        left = max(0, position - window)
        right = min(len(group), position + window + 1)
        for neighbor_position in range(left, right):
            if neighbor_position == position:
                continue
            record = group[neighbor_position]
            neighbor_id = record["chunk_id"]
            # Retrieval seeds are kept in their original order, not duplicated as context.
            if neighbor_id in base_ids:
                continue
            if neighbor_id in context_by_id:
                sources = context_by_id[neighbor_id]["context_source_chunk_ids"]
                if seed_id not in sources:
                    sources.append(seed_id)
                continue

            context_hit = dict(record)
            context_hit.update(
                chunk_id=neighbor_id,
                cosine_distance=None,
                similarity=None,
                retrieval_method="adjacent_context",
                is_context_expansion=True,
                dense_rank=None,
                context_source_chunk_ids=[seed_id],
                context_offset=neighbor_position - position,
            )
            context_by_id[neighbor_id] = context_hit
            context_order.append(neighbor_id)

    return retrieval_seeds + [context_by_id[cid] for cid in context_order]


def legacy_knowledge_base_search(
    query: str,
    top_k: int = 5,
    chapter: int | None = None,
    chunk_type: str | None = None,
    *,
    expand_context: bool = True,
    context_window: int = 2,
    comparison_expansion: bool = True,
    comparison_top_k: int = 3,
):
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Query must not be empty")
    if type(top_k) is not int or not 1 <= top_k <= 50:
        raise ValueError("top_k must be 1..50")
    if type(expand_context) is not bool:
        raise ValueError("expand_context must be bool")
    if type(context_window) is not int or not 0 <= context_window <= 5:
        raise ValueError("context_window must be an integer from 0 to 5")
    if type(comparison_expansion) is not bool:
        raise ValueError("comparison_expansion must be bool")
    if type(comparison_top_k) is not int or not 1 <= comparison_top_k <= 10:
        raise ValueError("comparison_top_k must be an integer from 1 to 10")

    filters = []
    if chapter is not None:
        if chapter not in (1, 2, 3):
            raise ValueError("chapter must be 1..3")
        filters.append({"chapter_no": chapter})
    if chunk_type is not None:
        if chunk_type not in ("body_text", "visual_asset"):
            raise ValueError("Unknown chunk_type")
        filters.append({"chunk_type": chunk_type})
    where = combine_filters(filters)
    col = open_index()
    numbers = asset_numbers(query)
    if numbers and chunk_type != "body_text":
        # Exact asset-number lookup is intentionally not query-expanded or context-expanded.
        return exact_asset_hits(col, numbers, filters, top_k)

    n = col.count() if where is None else len(col.get(where=where, include=[])["ids"])
    if not n:
        return []

    terms = comparison_terms(query) if comparison_expansion and chunk_type != "visual_asset" else None
    side_queries = [f"{term} 的主要特点" for term in terms] if terms else []
    from .embedding import embed
    vectors = embed([query.strip(), *side_queries])
    dense_hits = _query_one(col, vectors[0], min(top_k, n), where, "dense")

    retrieval_hits = dense_hits
    if side_queries:
        # Comparison-side retrieval is body-text oriented. If the caller did not
        # request a type, constrain only these supplemental searches to body text.
        side_filters = list(filters)
        if chunk_type is None:
            side_filters.append({"chunk_type": "body_text"})
        side_where = combine_filters(side_filters)
        side_n = n if side_where == where else len(col.get(where=side_where, include=[])["ids"])
        if side_n:
            comparison_groups = []
            for index, (term, side_query) in enumerate(zip(terms, side_queries), start=1):
                side_hits = _query_one(
                    col, vectors[index], min(comparison_top_k, side_n), side_where,
                    retrieval_method="comparison_side",
                )
                comparison_groups.append((term, side_query, side_hits))
            retrieval_hits = _merge_comparison_hits(dense_hits, comparison_groups)

    if not expand_context:
        return retrieval_hits
    return expand_context_hits(retrieval_hits, window=context_window)

    
def knowledge_base_search(query: str, top_k: int=5, chapter: int|None=None,
                          chunk_type: str|None=None, *, expand_context=True, context_window=2,
                          comparison_expansion=True, comparison_top_k=3):
    """Query the two collections using SQLite's current accepted/indexed allowlist.
    No static-corpus fallback. Every returned record is hydrated from SQLite.
    """
    from .managed_index import active_records, managed_collection, MANAGED_COLLECTION
    if not isinstance(query,str) or not query.strip():
        raise ValueError("Query must not be empty")
    if type(top_k) is not int or not 1 <= top_k <= 50:
        raise ValueError("top_k must be 1..50")
    if chapter is not None and (type(chapter) is not int or chapter <= 0):
        raise ValueError("chapter must be positive")
    if chunk_type not in (None,"body_text","visual_asset"):
        raise ValueError("Unknown chunk_type")
    if type(expand_context) is not bool or type(comparison_expansion) is not bool:
        raise ValueError("invalid expansion flag")
    if type(context_window) is not int or not 0<=context_window<=5:
        raise ValueError("invalid context window")
    if type(comparison_top_k) is not int or not 1<=comparison_top_k<=10:
        raise ValueError("invalid comparison top k")
    records = active_records()
    eligible = [r for r in records if (chapter is None or r["chapter_no"]==chapter)
                and (chunk_type is None or r["chunk_type"]==chunk_type)]
    if not eligible:
        return []
    groups = {}
    for r in eligible:
        groups.setdefault(r["index_collection"],[]).append(r)
    collections = {name: (open_index() if name==COLLECTION else managed_collection())
                   for name in groups}

    def hydrate(hit, allowed):
        cid = hit["chunk_id"]
        if cid not in allowed:
            raise RuntimeError("Chroma returned a record outside SQLite allowlist")
        record = allowed[cid]
        if hit.get("text") != record["text"] or hit.get("content_hash") != record["content_hash"]:
            raise RuntimeError("Chroma/SQLite text mismatch")
        # Ranking fields come from Chroma; all source/provenance fields are authoritative SQLite data.
        ranking = {k: hit[k] for k in ("cosine_distance", "similarity", "retrieval_method",
            "dense_rank", "is_context_expansion", "context_source_chunk_ids") if k in hit}
        return {**record, **ranking}

    def query_all(vector, limit, body_only=False):
        hits=[]
        for name, group in groups.items():
            allowed={r["chunk_id"]: r for r in group if not body_only or r["chunk_type"]=="body_text"}
            if not allowed:
                continue
            col=collections[name]
            # Keep requests bounded even if the textbook corpus grows.
            for start in range(0,len(allowed),500):
                ids=list(allowed)[start:start+500]
                where={"chunk_id":{"$in":ids}}
                for h in _query_one(col, vector, min(limit,len(ids)),where):
                    hits.append(hydrate(h,allowed))
        hits.sort(key=lambda h:(h["cosine_distance"],h["chunk_id"]))
        hits=hits[:limit]
        for rank,h in enumerate(hits,1):
            h["dense_rank"]=rank
        return hits

    numbers=asset_numbers(query)
    if numbers and chunk_type!="body_text":
        hits=[]
        for name, group in groups.items():
            allowed={r["chunk_id"]:r for r in group if r.get("asset_no") in numbers and r["chunk_type"]=="visual_asset"}
            if not allowed:
                continue
            for start in range(0,len(allowed),500):
                ids=list(allowed)[start:start+500]
                raw=collections[name].get(ids=ids,include=["documents","metadatas"])
                if set(raw["ids"]) != set(ids):
                    raise RuntimeError("精确图表索引缺失")
                for cid,doc,meta in zip(raw["ids"],raw["documents"],raw["metadatas"]):
                    hits.append(hydrate({**restore_metadata(meta),"chunk_id":cid,"text":doc,
                        "cosine_distance":None,"similarity":None,"retrieval_method":"exact_asset_no",
                        "dense_rank":None,"is_context_expansion":False,"context_source_chunk_ids":[]},allowed))
        hits.sort(key=lambda r:(numbers.index(r["asset_no"]),r["chunk_id"]))
        hits=hits[:top_k]
    else:
        terms=comparison_terms(query) if comparison_expansion and chunk_type!="visual_asset" else None
        side_queries=[f"{term} 的主要特点" for term in terms] if terms else []
        from .embedding import embed
        vectors=embed([query.strip(),*side_queries])
        hits=query_all(vectors[0],top_k)
        if side_queries:
            sides=[(term,q,query_all(vectors[i+1],comparison_top_k,True))
                   for i,(term,q) in enumerate(zip(terms,side_queries))]
            hits=_merge_comparison_hits(hits,sides)
        if expand_context:
            hits=expand_context_hits(hits,window=context_window,records=records)
    # If a publish/delete happened while queries were in progress, remove stale hits.
    current={r["chunk_id"]:r for r in active_records()}
    return [apply_metadata_errata(h) for h in hits if h["chunk_id"] in current
            and h["content_hash"]==current[h["chunk_id"]]["content_hash"]]

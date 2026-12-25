"""Smoke-test the actual registered local knowledge tools, not the staging index."""
from __future__ import annotations
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from scripts.knowledge.freeze_corpus import require,read_jsonl
from scripts.knowledge.publish import DOC_ID,stamp
from app.managed_index import active_records,MANAGED_COLLECTION
from app.config import COLLECTION
from app.tools import execute_tool

def main():
    old=read_jsonl(ROOT/"data/chunks/textbook_ch1_3.jsonl")
    new=read_jsonl(ROOT/"data/chunks/textbook_ch4_6_frozen.jsonl")
    active={r["chunk_id"]:r for r in active_records()}
    require(len(old)==208 and len(new)==148,"Unexpected textbook snapshot size")
    for group,col in [(old,COLLECTION),(new,MANAGED_COLLECTION)]:
        for r in group:
            a=active.get(r["chunk_id"])
            require(a is not None and a["index_collection"]==col and all(a.get(k)==v for k,v in r.items()),f"Active record mismatch: {r['chunk_id']}")
            if col==MANAGED_COLLECTION:require(a["doc_id"]==DOC_ID,"Extension document mismatch")
    print("ACTIVE TEXTBOOK: 356 records (208 baseline + 148 extension)")
    checks=[]
    def check(name,tool,args,validator):
        result=execute_tool(tool,args)
        try:
            require(result["ok"] is True,str(result.get("error")))
            ok,detail=validator(result["data"])
        except Exception as e:
            ok,detail=False,str(e)
        checks.append(dict(name=name,passed=bool(ok),detail=detail))
        print(name+": "+("PASS" if ok else "FAIL"),flush=True)
    def coverage(d):
        chapters=d["coverage"]["accepted_corpus_chapters"]
        return set(range(1,7))<=set(chapters),chapters
    check("Coverage","course_info",{"query_type":"coverage"},coverage)
    for number,section,pages in [("图1.8","1.4.4",[21]),("图4.1","4.2.1",[78]),("图5.10","5.5.1",[106]),("图6.15","6.5.1",[138]),("表6.1","6.3.4",[128])]:
        def validate(d):
            h=d["hits"]
            return len(h)==1 and h[0].get("asset_no")==number and h[0].get("section_id")==section and h[0].get("printed_pages")==pages,[{k:x.get(k) for k in ("asset_no","section_id","printed_pages","chunk_id")} for x in h]
        check(number,"knowledge_base_search",{"query":number},validate)
    check("Excluded 图6.18","knowledge_base_search",{"query":"图6.18"},lambda d:(not d["hits"],d["missing_asset_numbers"]))
    for filename,ids in [("first_round_eval_v1_1.jsonl",["Q01"]),("extension_retrieval.jsonl",["NEW02","NEW05","NEW08","NEW12"])]:
        rows={r["case_id"]:r for r in read_jsonl(ROOT/"evaluation"/"datasets"/filename)}
        for cid in ids:
            r=rows[cid];expected=set(r["required_chunk_ids"])
            query=r.get("retrieval_query") or r.get("original_question") or r.get("query") or r["question"]
            def validate(d):
                matched=expected & {h["chunk_id"] for h in d["hits"]}
                return bool(matched),sorted(matched)
            check(cid,"knowledge_base_search",{"query":query},validate)
    count=sum(c["passed"] for c in checks)
    out=ROOT/"evaluation/results/publication";out.mkdir(parents=True,exist_ok=True)
    path=out/("verify_"+stamp()+".json")
    path.write_text(json.dumps(dict(passed=count,total=len(checks),checks=checks),ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(f"PRODUCTION TOOL SMOKE: {count}/{len(checks)}")
    print("RESULT:",path.relative_to(ROOT))
    require(count==len(checks)==12,"KNOWLEDGE TOOL VERIFICATION FAIL")
    print("KNOWLEDGE TOOL VERIFICATION PASS")
if __name__=="__main__":main()

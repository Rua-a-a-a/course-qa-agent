"""Verify the actual Docker knowledge tools after additive publication."""
from pathlib import Path
import json,sys
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from scripts.knowledge.publish import DOC_ID,stamp,read_jsonl,require
from app.config import DATA,COLLECTION
from app.managed_index import active_records,MANAGED_COLLECTION
from app.database import connect_db
from app.tools import execute_tool
from scripts.deployment.initialize import _guard_container


def main():
    _guard_container()
    old=read_jsonl(DATA/"chunks/textbook_ch1_3.jsonl")
    new=read_jsonl(DATA/"chunks/textbook_ch4_6_frozen.jsonl")
    require(len(old)==208 and len(new)==148,"Unexpected textbook count")
    active={r["chunk_id"]:r for r in active_records()}
    for records,col in ((old,COLLECTION),(new,MANAGED_COLLECTION)):
        for r in records:
            a=active.get(r["chunk_id"])
            require(a is not None and a["index_collection"]==col and all(a.get(k)==v for k,v in r.items()),f"Active record mismatch: {r['chunk_id']}")
            if col==MANAGED_COLLECTION:require(a["doc_id"]==DOC_ID,"Unexpected extension document")
    conn=connect_db()
    try:
        require({"is_active","token_version"}<={r[1] for r in conn.execute("PRAGMA table_info(users)")},
                "Account schema migration missing")
        require(conn.execute("PRAGMA foreign_key_check").fetchone() is None,"Foreign key check failed")
    finally:conn.close()
    print("ACTIVE TEXTBOOK: 356 records; ACCOUNT SCHEMA READY")
    checks=[]
    def check(name,tool,args,validator):
        result=execute_tool(tool,args)
        try:
            require(result["ok"] is True,str(result.get("error")))
            passed,detail=validator(result["data"])
        except Exception as e:passed,detail=False,str(e)
        checks.append(dict(name=name,passed=bool(passed),detail=detail))
        print(name+": "+("PASS" if passed else "FAIL"),flush=True)
    check("Coverage","course_info",{"query_type":"coverage"},lambda d:(set(range(1,7))<=set(d["coverage"]["accepted_corpus_chapters"]),d["coverage"]["accepted_corpus_chapters"]))
    for number,section,pages in [("图1.8","1.4.4",[21]),("图4.1","4.2.1",[78]),("图6.15","6.5.1",[138])]:
        def validate(d):
            hits=d["hits"]
            return len(hits)==1 and hits[0].get("asset_no")==number and hits[0].get("section_id")==section and hits[0].get("printed_pages")==pages,[{k:x.get(k) for k in ("asset_no","section_id","printed_pages")} for x in hits]
        check(number,"knowledge_base_search",{"query":number},validate)
    def dense(d):
        matches=[h["chunk_id"] for h in d["hits"] if h.get("section_id")=="5.2.5" and h.get("chapter_no")==5]
        return bool(matches),matches
    check("CH5 dense retrieval","knowledge_base_search",{"query":"模块独立性如何衡量？"},dense)
    count=sum(c["passed"] for c in checks)
    output=ROOT/"evaluation/results/deployment";output.mkdir(parents=True,exist_ok=True)
    dest=output/("verify_"+stamp()+".json")
    dest.write_text(json.dumps(dict(passed=count,total=len(checks),checks=checks),ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(f"DOCKER TOOL SMOKE: {count}/{len(checks)}")
    print("RESULT:",dest)
    require(count==len(checks)==5,"DOCKER TOOL VERIFICATION FAIL")
    print("DOCKER VERIFICATION PASS")


if __name__=="__main__":main()

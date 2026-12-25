"""Real offline BGE-M3 + real Chroma test in a disposable child workspace."""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from app.config import ROOT


def worker(root):
    os.environ["HF_HUB_OFFLINE"]="1"
    os.environ["TRANSFORMERS_OFFLINE"]="1"
    import chromadb
    from chromadb.config import Settings
    from app import database, store, managed_index as m
    from app.api import document_repository as repo
    from app.document_processing import parse_document_file
    from scripts.database.migrate_documents import migrate

    db_path=root/"test.db"
    conn=sqlite3.connect(db_path)
    try:
        conn.executescript((ROOT/"tests/fixtures/baseline_schema_v1_1.sql").read_text(encoding="utf-8-sig"))
        conn.execute("INSERT INTO users(username,password_hash,role) VALUES('smoke','unused','admin')")
        conn.commit()
    finally:
        conn.close()
    migrate(db_path)
    chroma=chromadb.PersistentClient(path=str(root/"chroma"),settings=Settings(anonymized_telemetry=False))

    def create(doc_id, content):
        file=root/(doc_id+".txt")
        file.write_text("[印刷页码：80]\n第4章 测试章节\n4.1 测试小节\n"+content,encoding="utf-8")
        sha=hashlib.sha256(file.read_bytes()).hexdigest()
        repo.create_uploaded_document(document_id=doc_id,filename=file.name,file_type="txt",
            file_path=str(file),file_size_bytes=file.stat().st_size,file_sha256=sha,
            document_title="临时联调资料",uploaded_by=1)
        result=parse_document_file(file,file_type="txt",document_id=doc_id,
            source_title="临时联调资料",source_file=file.name)
        repo.replace_document_chunks(doc_id,result["chunks"])
        repo.review_document(doc_id,"accept")

    def verify(condition, message):
        if not condition:
            raise RuntimeError(message)

    def hits():
        return store.knowledge_base_search("测试联调知识点是什么？",chapter=4,expand_context=False,
                                           comparison_expansion=False)

    with patch.object(database,"get_db_path",return_value=db_path), patch.object(store,"client",return_value=chroma):
        create("v1","本地索引联调测试内容，版本一。")
        verify(not m.active_records(),"未发布资料泄漏")
        print("1/5 publishing actual BGE-M3 vectors...",flush=True)
        r=m.publish_document("v1")
        verify(r["dimension"]==1024 and r["status"]=="published","实际向量发布失败")
        verify(hits() and all(h["doc_id"]=="v1" and h["printed_pages"]==[80] for h in hits()),"检索/印刷页码不符")
        print("2/5 actual publish and retrieval OK",flush=True)
        create("v2","本地索引联调测试内容，版本二。")
        verify(all(h["doc_id"]=="v1" for h in hits()),"待发布新版本提前生效")
        m.publish_document("v2")
        verify(hits() and all(h["doc_id"]=="v2" for h in hits()),"版本切换失败")
        print("3/5 version switch OK",flush=True)
        repo.soft_delete_document("v2")
        verify(m.retry_cleanup("v2")["status"]=="synced","向量清理失败")
        verify(not hits(),"删除后仍可检索或自动回退")
        print("4/5 delete and no fallback OK",flush=True)
        repo.restore_document("v2")
        verify(not hits(),"恢复未发布资料泄漏")
        m.publish_document("v2")
        verify(hits() and all(h["doc_id"]=="v2" for h in hits()),"恢复发布失败")
        print("5/5 restore and republish OK",flush=True)
        print(json.dumps({"status":"OK","real_model":"BAAI/bge-m3","dimension":1024,
                          "real_chromadb":True,"test_steps":5,
                          "production_database_modified":False,"production_chroma_modified":False},
                         ensure_ascii=False,indent=2),flush=True)


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--worker":
        worker(Path(sys.argv[2]))
    elif len(sys.argv)==1:
        # Child process releases Chroma file locks before Windows temp cleanup.
        with tempfile.TemporaryDirectory(prefix="course-qa-554-") as tmp:
            sys.exit(subprocess.call([sys.executable,"-m","scripts.smoke.test_managed_index","--worker",tmp],
                cwd=ROOT,env={**os.environ,"HF_HUB_OFFLINE":"1","TRANSFORMERS_OFFLINE":"1",
                              "ANONYMIZED_TELEMETRY":"FALSE"}))
    else:
        raise SystemExit("Run python -m scripts.smoke.test_managed_index")

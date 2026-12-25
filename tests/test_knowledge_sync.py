"""Offline transfer/file-plan checks using synthetic material, never the live volume."""
import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from scripts.knowledge import export_vectors as transfer
from scripts.deployment.sync_knowledge_base import file_plan


class SyncTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.seed=Path(temp.name)/"seed"
        self.data=Path(temp.name)/"data"
        for root in (self.seed,self.data):
            (root/"visual_assets").mkdir(parents=True)
            (root/"chunks").mkdir()
        def records(ch,n,visual):
            result=[]
            for i in range(n):
                r=dict(chunk_id=f"{ch}-{i}",chapter_no=ch,
                       chunk_type="visual_asset" if i<visual else "body_text",
                       rag_ready=True,review_status="accepted")
                if i<visual:
                    r["image_path"]=f"visual_assets/{ch}-{i}.png"
                    (self.seed/r["image_path"]).write_bytes(r["chunk_id"].encode())
                result.append(r)
            return result
        self.old=records(1,208,45)
        self.new=records(4,43,20)+records(5,51,22)+records(6,54,24)
        merged=self.old+self.new
        for name,rows in ((transfer.BASELINE,self.old),(transfer.FROZEN,self.new),(transfer.MERGED,merged)):
            (self.seed/"chunks"/name).write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf-8")
        (self.data/"chunks"/transfer.BASELINE).write_bytes((self.seed/"chunks"/transfer.BASELINE).read_bytes())
        assets=[]
        for r in merged:
            if r["chunk_type"]=="visual_asset":
                f=self.seed/r["image_path"]
                assets.append(dict(chunk_id=r["chunk_id"],image_path=r["image_path"],sha256=transfer.sha(f.read_bytes())))
                if r in self.old:(self.data/r["image_path"]).write_bytes(f.read_bytes())
        vectors={r["chunk_id"]:[1.,2.] for r in self.new}
        self.bundle=dict(format=1,model="test",dimension=2,max_length=10,
            frozen_file_sha256=transfer.sha((self.seed/"chunks"/transfer.FROZEN).read_bytes()),
            manifest=dict(assets=assets,merged_digest=transfer.digest(merged),frozen_digest=transfer.digest(self.new)),
            vectors=vectors,vectors_digest=transfer.digest(vectors))
        for name,value in (("BASELINE_HASH",transfer.digest(self.old)),("REVIEW_HASH",transfer.digest([dict(r,rag_ready=False,review_status="pending_review") for r in self.new]))):
            p=patch.object(transfer,name,value);p.start();self.addCleanup(p.stop)

    def validate(self):
        return transfer.validate_bundle(self.seed,self.bundle,"test",2,10)
    def plan(self):
        old,new,manifest,_=self.validate()
        return file_plan(self.seed,self.data,old,new,manifest)
    def test_additive_copy_and_retry(self):
        (self.data/"private.db").write_bytes(b"preserve")
        pairs=self.plan()
        self.assertEqual(len(pairs),67)
        for a,b in pairs:b.write_bytes(a.read_bytes())
        self.assertEqual(self.plan(),[])
        self.assertEqual((self.data/"private.db").read_bytes(),b"preserve")
    def test_conflict_refused(self):
        f=self.data/self.new[0]["image_path"];f.write_bytes(b"conflict")
        with self.assertRaises(Exception):self.plan()
        self.assertEqual(f.read_bytes(),b"conflict")
    def test_vector_tamper_refused(self):
        self.bundle["vectors"][self.new[0]["chunk_id"]][0]=999
        with self.assertRaises(Exception):self.validate()
    def test_missing_baseline_refused(self):
        (self.data/self.old[0]["image_path"]).unlink()
        with self.assertRaises(Exception):self.plan()
    def test_asset_tamper_refused(self):
        (self.seed/self.new[0]["image_path"]).write_bytes(b"tamper")
        with self.assertRaises(Exception):self.validate()


if __name__=="__main__":unittest.main()

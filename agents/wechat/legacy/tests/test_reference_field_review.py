"""Disposable PostgreSQL tests. Synthetic evidence never enters production."""
import copy
import hashlib
import json
import sys
import unittest
import uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from tests import test_research_quality as base
import wi_reference_field_review as f
from wi_reference_retrieval import _paragraphs

class FieldReviewPGTests(unittest.TestCase):
    setUpClass=classmethod(base.ResearchQualityPGTests.setUpClass.__func__)
    tearDownClass=classmethod(base.ResearchQualityPGTests.tearDownClass.__func__)
    def fixture(self,ref=False):
        a,d,o=base.ResearchQualityPGTests.fixture(self)
        rid=base.quality.ensure_claim(o["id"])
        claim=base.db.one("SELECT * FROM rq_claims WHERE research_id=%s",(rid,))
        anchor={k:claim[k] for k in ("article_id","article_version","original_evidence","evidence_location","source_url")}
        eid=rid
        if ref:
            eid=f"ref:{a['id']}:{claim['article_version']}:"+f._sha(claim["evidence_location"]["paragraph_id"]+"\n"+claim["original_evidence"])[:20]
            payload={**anchor,"evidence_id":eid,"evidence_excerpt":anchor["original_evidence"]}
            with base.db.connection() as c:
                c.execute("""INSERT INTO reference_evidence(evidence_id,article_id,article_version,claim_text,evidence_excerpt,evidence_location,
                  source_url,verification_status,content_sha256,payload) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (eid,a["id"],claim["article_version"],claim["original_evidence"],claim["original_evidence"],base.db.Jsonb(claim["evidence_location"]),
                   claim["source_url"],"UNVERIFIED",f._sha(claim["original_evidence"]),base.db.Jsonb(payload)))
        _, old=base.ResearchQualityPGTests.packet(self,o)
        review={**anchor,"evidence_id":eid,"field_name":"revenue","field_quote":"100亿元人民币","original_value":"100亿元人民币",
          "reviewed_value":"100亿元人民币","outcome":"PRIMARY_DISCLOSURE_CONFIRMED","claim_kind":"REPORTED_DISCLOSURE",
          "reason":"Synthetic disclosure of this revenue field only","uncovered_scope":"Other claims and actual independent financial audit are not verified",
          "comparison":{"scope_compatible":True,"reason":"Same synthetic entity, currency and reporting year"},
          "external_evidence":old["cases"][0]["external_evidence"]}
        packet={"schema_version":f.VERSION,"batch_id":"isolated-field-test","reviews":[review]}
        return a,o,rid,packet
    def write(self,p):
        path=self.out/(uuid.uuid4().hex+"-field-packet.json")
        path.write_text(json.dumps(p,ensure_ascii=False),"utf-8")
        return path
    def count(self):
        return base.db.one("SELECT count(*) n FROM reference_field_reviews")["n"]
    def test_mapped_field_is_append_only_and_never_promotes_whole_claim(self):
        a,o,rid,p=self.fixture()
        before=base.db.one("SELECT * FROM rq_claims WHERE research_id=%s",(rid,))
        receipt=f.import_packet(self.write(p))
        self.assertEqual(receipt["review_count"],1)
        self.assertEqual(base.db.one("SELECT * FROM rq_claims WHERE research_id=%s",(rid,)),before)
        self.assertFalse(receipt["whole_claim_status_changed"])
        with base.db.connection() as c:public=f.load_field_reviews(c,rid)
        self.assertEqual(public[0]["field_scope"],"FIELD_ONLY")
        self.assertFalse(public[0]["whole_claim_confirmed"])
        text=json.dumps(public)
        for forbidden in ("raw_path","raw_sha256","source_text","tool_reference"):
            self.assertNotIn(forbidden,text)
    def test_identical_packet_replay_has_no_new_rows(self):
        a,o,rid,p=self.fixture();path=self.write(p)
        first=f.import_packet(path);n=self.count();second=f.import_packet(path)
        self.assertTrue(second["idempotent_replay"]);self.assertEqual(self.count(),n)
        self.assertEqual(first["review_ids"],second["review_ids"])
    def test_ref_anchor_stores_field_without_creating_or_upgrading_claim(self):
        a,o,rid,p=self.fixture(ref=True)
        before=base.db.one("SELECT count(*) n FROM rq_claims")["n"]
        f.import_packet(self.write(p))
        self.assertEqual(base.db.one("SELECT count(*) n FROM rq_claims")["n"],before)
        with base.db.connection() as c:result=f.load_field_reviews(c,p["reviews"][0]["evidence_id"])
        self.assertEqual(len(result),1)
    def test_field_quote_must_be_original_contiguous_substring(self):
        a,o,rid,p=self.fixture();p["reviews"][0]["field_quote"]="absent fabricated field"
        with self.assertRaisesRegex(ValueError,"substring"):f.import_packet(self.write(p))
    def test_original_hash_range_version_tampering_rejected(self):
        for key,val in (("quote_sha256","0"*64),("paragraph_sha256","0"*64),("character_start",1),("article_content_hash","0"*64),("article_version",99)):
            a,o,rid,p=self.fixture();p["reviews"][0]["evidence_location"][key]=val
            with self.subTest(key=key),self.assertRaises(ValueError):f.import_packet(self.write(p))
    def test_atomic_batch_rejects_valid_first_plus_invalid_second(self):
        a,o,rid,p=self.fixture();second=copy.deepcopy(p["reviews"][0]);second["field_name"]="other";second["field_quote"]="no such quote"
        p["reviews"].append(second);before=self.count()
        with self.assertRaises(ValueError):f.import_packet(self.write(p))
        self.assertEqual(self.count(),before)
    def test_source_sha_and_search_snippet_cannot_confirm(self):
        a,o,rid,p=self.fixture();source=p["reviews"][0]["external_evidence"][0]["source"]
        source["raw_sha256"]="0"*64
        with self.assertRaisesRegex(ValueError,"SHA256"):f.import_packet(self.write(p))
        a,o,rid,p=self.fixture();source=p["reviews"][0]["external_evidence"][0]["source"]
        path=Path(source["raw_path"]);raw=path.read_text("utf-8").replace("Source: open","Source: search_query")
        path.write_text(raw,"utf-8");source["raw_sha256"]=hashlib.sha256(path.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError,"open/click/find"):f.import_packet(self.write(p))
    def test_conflict_requires_contradictory_primary_read_and_distinct_value(self):
        a,o,rid,p=self.fixture();r=p["reviews"][0];r["outcome"]="CONFLICT";r["reviewed_value"]="different amount"
        with self.assertRaisesRegex(ValueError,"CONFLICTS"):f.import_packet(self.write(p))
        r["external_evidence"][0]["relation"]="CONFLICTS";r["external_evidence"][0]["source"]["source_type"]="secondary_media"
        with self.assertRaisesRegex(ValueError,"primary"):f.import_packet(self.write(p))
        r["external_evidence"][0]["source"]["source_type"]="official_financial"
        self.assertEqual(f.import_packet(self.write(p))["review_count"],1)
    def test_forecast_can_only_be_attributed_as_forecast(self):
        a,o,rid,p=self.fixture();r=p["reviews"][0];r["claim_kind"]="FORECAST"
        with self.assertRaisesRegex(ValueError,"forecast"):f.import_packet(self.write(p))
        r["outcome"]="FORECAST_SOURCE_CONFIRMED";self.assertEqual(f.import_packet(self.write(p))["review_count"],1)
    def test_unverified_without_external_read_is_allowed(self):
        a,o,rid,p=self.fixture();r=p["reviews"][0];r.update(outcome="UNVERIFIED",reviewed_value=None,external_evidence=[])
        self.assertEqual(f.import_packet(self.write(p))["external_evidence_count"],0)
    def test_independence_not_inferred_from_single_issuer(self):
        a,o,rid,p=self.fixture();p["reviews"][0]["outcome"]="INDEPENDENTLY_CORROBORATED"
        with self.assertRaisesRegex(ValueError,"two distinct"):f.import_packet(self.write(p))
    def test_immutable_new_tables_block_update_delete_and_truncate(self):
        a,o,rid,p=self.fixture();receipt=f.import_packet(self.write(p))
        for sql,args in [("UPDATE reference_field_reviews SET outcome='UNVERIFIED' WHERE id=%s",(receipt["review_ids"][0],)),
                         ("DELETE FROM reference_field_review_imports WHERE id=%s",(receipt["import_id"],)),
                         ("TRUNCATE reference_field_review_evidence",())]:
            with self.subTest(sql=sql),self.assertRaisesRegex(Exception,"append-only"):
                with base.db.connection() as c:c.execute(sql,args)
    def test_changed_current_version_hides_old_field_reviews(self):
        a,o,rid,p=self.fixture();f.import_packet(self.write(p))
        with base.db.connection() as c:c.execute("UPDATE articles SET version=version+1 WHERE id=%s",(a["id"],))
        with base.db.connection() as c:self.assertEqual(f.load_field_reviews(c,rid),[])
    def test_concurrent_same_packet_is_single_append(self):
        from concurrent.futures import ThreadPoolExecutor
        a,o,rid,p=self.fixture();path=self.write(p);before=self.count()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(f.import_packet,[path,path]))
        self.assertEqual(self.count(),before+1)
        self.assertEqual(sorted(r["idempotent_replay"] for r in results),[False,True])
        self.assertEqual(results[0]["review_ids"],results[1]["review_ids"])
    def test_public_projection_selects_latest_per_field_key(self):
        a,o,rid,p=self.fixture();f.import_packet(self.write(p))
        p["reviews"][0].update(outcome="UNVERIFIED",reviewed_value=None,external_evidence=[],reason="Synthetic subsequent scoped review")
        second=f.import_packet(self.write(p))
        with base.db.connection() as c:rows=f.load_field_reviews(c,rid)
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]["review_id"],second["review_ids"][0]);self.assertEqual(rows[0]["outcome"],"UNVERIFIED")
    def test_public_values_preserve_scientific_scope_keys(self):
        v={"benchmark":"B","protocol":"zero-shot","model":"M","trial":"NCTtest","primary_endpoint":"P","date":"2026","policy":"pass@1","raw":"forbidden"}
        public=f._public_value(v)
        self.assertEqual(set(public),set(v)-{"raw"})
    def test_public_values_whitelist_nested_keys_and_lengths(self):
        value={"amount":10,"raw_path":"secret","scope":[{"text":"full secret","year":2026}],"currency":"x"*500}
        projected=f._public_value(value)
        self.assertNotIn("raw_path",projected);self.assertNotIn("text",projected["scope"][0]);self.assertEqual(len(projected["currency"]),400)

if __name__=="__main__":unittest.main()

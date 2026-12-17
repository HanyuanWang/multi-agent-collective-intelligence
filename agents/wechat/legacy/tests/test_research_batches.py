"""Isolated real-PostgreSQL regression tests for append-only review batches."""
import sys,json,copy,unittest,hashlib,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tests'),str(ROOT.parent/'.local-deps'),str(ROOT)]
import test_research_quality as legacy
import wi_db as db
import wi_research_quality as q
import wi_research_batches as batches

class BatchReviewPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        legacy.ResearchQualityPGTests.setUpClass.__func__(cls)
        cls.out=ROOT/'acceptance/research-verification-20261106/tests'/cls.schema
        cls.out.mkdir(parents=True,exist_ok=True)
    @classmethod
    def tearDownClass(cls):legacy.ResearchQualityPGTests.tearDownClass.__func__(cls)
    fixture=legacy.ResearchQualityPGTests.fixture
    packet=legacy.ResearchQualityPGTests.packet
    write=legacy.ResearchQualityPGTests.write
    def conflict(self):
        a,d,o=self.fixture();p,v=self.packet(o,'CONFLICT',relation='CONFLICTS')
        old=q.import_packet(p)['case_ids'][0]
        return a,d,o,old
    def test_latest_is_unique_while_conflict_history_remains(self):
        a,d,o,old=self.conflict();p,v=self.packet(o)
        v['cases'][0].update(parent_case_id=old,is_conflict_review=True,review_resolution='EXTRACTION_CORRECTED')
        v['batch_id']='synthetic-recheck';self.write(p,v);new=q.import_packet(p)['case_ids'][0]
        rid=q.ensure_claim(o['id'])
        self.assertEqual(db.one('SELECT count(*) n FROM rq_cases WHERE research_id=%s',(rid,))['n'],2)
        latest=db.rows(q.CASE_CURRENT+'SELECT * FROM latest_cases WHERE research_id=%s',(rid,))
        self.assertEqual(len(latest),1);self.assertEqual(latest[0]['id'],new)
        self.assertEqual(latest[0]['parent_case_id'],old)
        self.assertEqual(db.one('SELECT outcome FROM rq_cases WHERE id=%s',(old,))['outcome'],'CONFLICT')
        report=q.overview()
        self.assertGreater(sum(x['historical_case_rows'] for x in report['historical_by_status']),sum(x['unique_research_records'] for x in report['current_by_status']))
    def test_parent_cannot_bind_other_original_claim(self):
        _,_,o,old=self.conflict();_,_,different=self.fixture();p,v=self.packet(different)
        v['cases'][0].update(parent_case_id=old,is_conflict_review=True);self.write(p,v)
        with self.assertRaisesRegex(ValueError,'same original'):q.import_packet(p)
    def test_failed_recheck_cannot_clear_conflict(self):
        _,_,o,old=self.conflict();p,v=self.packet(o,'ACCESS_FAILED')
        v['cases'][0].update(parent_case_id=old,is_conflict_review=True);self.write(p,v)
        with self.assertRaisesRegex(ValueError,'silently clear'):q.import_packet(p)
    def test_incomparable_scope_needs_two_primary_reads_and_reason(self):
        _,_,o,old=self.conflict();p,v=self.packet(o,'UNVERIFIED')
        case=v['cases'][0];case.update(parent_case_id=old,is_conflict_review=True,review_resolution='SCOPE_CLARIFIED')
        case['comparison'].update(scope_compatible=False,claims_are_equivalent=False,resolution_reason='Different stages are not equivalent; preserve both original disclosures without asserting the old sentence false')
        case['external_evidence'][0]['relation']='CONTEXT';self.write(p,v)
        with self.assertRaisesRegex(ValueError,'clarification'):q.import_packet(p)
        extra=copy.deepcopy(case['external_evidence'][0]);extra['source']['url']='https://second-primary.example.test/'+uuid.uuid4().hex
        raw=self.out/(uuid.uuid4().hex+'.json');ref='synthetic-second-primary'
        raw.write_text(json.dumps({'synthetic_test_fixture':True,'content':'Synthetic ('+extra['source']['url']+')\n【'+ref+'】 Source: open({}); Total lines: 1\nL0: '+extra['source']['text']},ensure_ascii=False),encoding='utf-8')
        extra['source'].update(tool_reference=ref,raw_path=str(raw),raw_sha256=hashlib.sha256(raw.read_bytes()).hexdigest())
        case['external_evidence'].append(extra);self.write(p,v);q.import_packet(p)
        detail=q.claim_detail(q.ensure_claim(o['id']))
        self.assertEqual(detail['verification_status'],'UNVERIFIED')
        self.assertIsNone(detail['verified_at'])
        self.assertTrue(any(c['field']=='verification_status' and c['original_value']=='CONFLICT' for k in detail['verifications'] for c in k['corrections']))
    def test_p0_lease_prevents_other_batch_and_does_not_verify(self):
        _,_,o=self.fixture();rid=q.ensure_claim(o['id']);q.sync_backlog()
        one=batches.reserve_batch('synthetic-owner-a',[rid]);two=batches.reserve_batch('synthetic-owner-b',[rid])
        self.assertEqual(one['reserved'],1);self.assertEqual(two['reserved'],0)
        self.assertEqual(q.claim_detail(rid)['verification_status'],'UNVERIFIED')
        self.assertEqual(db.one('SELECT attempts FROM rq_verification_backlog WHERE research_id=%s',(rid,))['attempts'],0)
        with db.connection() as c:c.execute("UPDATE rq_verification_backlog SET assigned_batch=NULL,lease_until=NULL,attempts=max_attempts WHERE research_id=%s",(rid,))
        self.assertEqual(batches.reserve_batch('synthetic-owner-c',[rid])['reserved'],0)
    def test_current_cases_ignore_superseded_revision(self):
        a,d,o=self.fixture();p,v=self.packet(o);case=q.import_packet(p)['case_ids'][0]
        doc=dict(a['document']);doc['markdown']+=' Additional revision for synthetic scope test.'
        newer=db.save_article(doc);item=legacy.store._article_input(newer,{'text_complete':True,'quality_level':3})
        with db.connection() as conn:legacy.store.index_item(item,conn)
        self.assertEqual(db.one(q.CASE_CURRENT+'SELECT count(*) n FROM latest_cases WHERE id=%s',(case,))['n'],0)
        self.assertIsNotNone(db.one('SELECT id FROM rq_cases WHERE id=%s',(case,)))
    def test_current_cases_follow_explicit_duplicate_alias(self):
        a,d,o=self.fixture();p,v=self.packet(o);case=q.import_packet(p)['case_ids'][0]
        replacement,_,_=self.fixture()
        with db.connection() as conn:conn.execute('UPDATE articles SET duplicate_of=%s WHERE id=%s',(replacement['id'],a['id']))
        self.assertEqual(db.one(q.CASE_CURRENT+'SELECT count(*) n FROM latest_cases WHERE id=%s',(case,))['n'],0)
        self.assertIsNotNone(db.one('SELECT id FROM rq_cases WHERE id=%s',(case,)))

    def test_empirical_predictive_performance_is_not_future_forecast(self):
        row={'quote':'~50× less compute, 97% of predictive performance compared to GigaPath','assertion_kind':'FORECAST','publisher':'Microsoft Research'}
        self.assertEqual(q.claim_kind(row),'REPORTED_DISCLOSURE')
        row['quote']='We expect predictive performance compared to GigaPath to improve in 2027.'
        self.assertEqual(q.claim_kind(row),'FORECAST')
        row['quote']='The model will retain 97% of predictive accuracy compared with the benchmark next year.'
        self.assertEqual(q.claim_kind(row),'FORECAST')

    def test_computational_inference_is_not_speculation(self):
        row={'quote':'The inference cost was 17% lower in this measured experiment.','assertion_kind':'REPORTED_FACT','publisher':'Synthetic Lab'}
        self.assertEqual(q.claim_kind(row),'REPORTED_DISCLOSURE')
        row['quote']='From this evidence we infer a wider competitive effect.'
        self.assertEqual(q.claim_kind(row),'INFERENCE')
if __name__=='__main__':unittest.main()

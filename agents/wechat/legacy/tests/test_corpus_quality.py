"""Meaningful local cleanup guards; synthetic fixtures remain in isolated PG schemas."""
import json,sys,unittest,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_corpus_quality as cq
import wi_industry_store as store
import wi_research_quality as quality
class SemanticScreenTests(unittest.TestCase):
    def test_code_literals_and_sidebar_are_removed(self):
        self.assertEqual(cq.sentence_quality('08 / AI市场规模33万亿')['quality_status'],'REMOVED')
        self.assertEqual(cq.sentence_quality('Revenue rose 33%', 'documents = ["Revenue rose 33%"]')['reason_code'],'CODE_SAMPLE')
    def test_example_is_quarantined_without_claiming_fake(self):
        self.assertEqual(cq.sentence_quality('For example, Alpha increased revenue by 30%.')['quality_status'],'QUARANTINED')
    def test_short_complete_fact_survives(self):
        self.assertIsNone(cq.sentence_quality('2025年营业收入为3亿元。'))
        self.assertIsNone(cq.sentence_quality('Revenue was $12 million.'))
    def test_ordinary_unverified_body_is_retained(self):
        self.assertIsNone(cq.sentence_quality('The model reaches 71.5% on the reported benchmark under the stated evaluation protocol.'))
class CorpusCleanupPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate()
        cls.out=ROOT/'acceptance'/'corpus-quality-20261106'/'tests'/cls.schema;cls.out.mkdir(parents=True)
    @classmethod
    def tearDownClass(cls):
        from psycopg import sql
        with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
        db.SCHEMA=cls.previous
    def fixture(self,text,kind='p'):
        slug=uuid.uuid4().hex
        doc={'url':'https://synthetic.example.test/'+slug,'title':'Synthetic isolated AI industry research',
          'publisher':'Synthetic Publisher','source_kind':'official','analysis_allowed':True,
          'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','paragraphs':[{'id':'p1','text':text,'kind':kind}],'markdown':text}
        a=db.save_article(doc);item=store._article_input(a,{'text_complete':True,'quality_level':3})
        with db.connection() as c:r=store.index_item(item,c)
        return a,r
    def addobs(self,d,text,raw=None):
        oid=uuid.uuid4().hex;data={'method':'synthetic-isolated-test'}
        if raw:data['raw_value']=raw
        with db.connection() as c:c.execute("INSERT INTO research_observations(id,document_id,field,quote,paragraph_id,assertion_kind,data) VALUES(%s,%s,'quantitative_data',%s,'p1','REPORTED_FACT',%s)",(oid,d['id'],text,db.Jsonb(data)))
        return oid
    def test_full_coverage_archive_and_no_source_deletion(self):
        text='08 / AI市场规模预计达到33万亿。';a,d=self.fixture(text);oid=self.addobs(d,text,'33万亿')
        before=db.one('SELECT * FROM articles WHERE id=%s',(a['id'],))
        result=cq.review(self.out,apply=True)
        self.assertEqual(result['latest_run']['inventory_count'],result['latest_run']['reviewed_count'])
        self.assertIsNotNone(db.one('SELECT * FROM research_observations WHERE id=%s',(oid,)))
        self.assertIsNone(db.one('SELECT * FROM cq_active_observations WHERE id=%s',(oid,)))
        self.assertIsNone(db.one("SELECT * FROM corpus_active_evidence WHERE record_type='OBSERVATION' AND record_id=%s",(oid,)))
        ar=db.one("SELECT * FROM corpus_record_archive WHERE record_type='OBSERVATION' AND record_id=%s",(oid,))
        self.assertEqual(ar['full_row']['quote'],text);self.assertTrue(Path(ar['snapshot_path']).is_file())
        self.assertEqual(before,db.one('SELECT * FROM articles WHERE id=%s',(a['id'],)))
    def test_incremental_gate_stops_noise_and_keeps_good_quote_unverified(self):
        a,d=self.fixture('公司2025年营业收入为100亿元人民币，统计口径为合并财务报表。')
        o=db.one("SELECT id FROM cq_active_observations WHERE document_id=%s AND data ? 'raw_value' LIMIT 1",(d['id'],))['id']
        with db.connection() as c:cq.gate_document(d['id'],c)
        self.assertIsNotNone(db.one('SELECT * FROM cq_active_observations WHERE id=%s',(o,)))
        rid=quality.ensure_claim(o)
        self.assertEqual(db.one('SELECT verification_status FROM rq_claims WHERE research_id=%s',(rid,))['verification_status'],'UNVERIFIED')
        bad='documents = ["Commercial real estate prices fell 6%."]';_,b=self.fixture(bad)
        bo=self.addobs(b,bad,'6%')
        with db.connection() as c:cq.gate_document(b['id'],c)
        brid=quality.ensure_claim(bo)
        self.assertIsNone(db.one('SELECT * FROM cq_active_claims WHERE research_id=%s',(brid,)))
        self.assertIsNotNone(db.one('SELECT * FROM rq_claims WHERE research_id=%s',(brid,)))
    def test_failed_quote_is_quarantined_not_verified(self):
        _,d=self.fixture('公司2025年营业收入为100亿元人民币，统计口径为合并财务报表。')
        oid=self.addobs(d,'Not present in the immutable source.','123%')
        with db.connection() as c:cq.gate_document(d['id'],c)
        self.assertEqual(cq.quality_state('OBSERVATION',oid)['reason_code'],'ORIGINAL_QUOTE_MISMATCH')
    def test_duplicate_scope_does_not_delete_newer_document(self):
        _,d=self.fixture('公司2025年营业收入为100亿元人民币，统计口径为合并财务报表。')
        text='公司2025年营业收入为100亿元人民币，统计口径为合并财务报表。'
        first=self.addobs(d,text,'100亿元');second=self.addobs(d,text,'100亿元')
        with db.connection() as c:cq.gate_document(d['id'],c)
        states=[cq.quality_state('OBSERVATION',x)['quality_status'] for x in [first,second]]
        self.assertGreaterEqual(states.count('REMOVED'),1)
    def test_rerun_is_idempotent_and_sql_views_survive_migrate(self):
        run='synthetic-'+uuid.uuid4().hex
        first=cq.review(self.out,apply=True,run_id=run);second=cq.review(self.out,apply=True,run_id=run)
        self.assertEqual(first['latest_run']['reviewed_count'],second['latest_run']['reviewed_count'])
        db.migrate()
        with db.connection() as c:
            view=c.execute("SELECT pg_get_viewdef('industry_records'::regclass) d").fetchone()['d']
        self.assertIn('corpus_record_state',view)
    def test_previous_withdrawal_never_reactivated_by_quote_match(self):
        class Fake:maps={};previous=lambda *args:None
        decision=cq.classify('LEGACY_EVIDENCE',{'validity_status':'RETRACTED','quote':'same quote'},'old',Fake())
        self.assertEqual(decision['quality_status'],'QUARANTINED')
        self.assertEqual(decision['reason_code'],'PRIOR_EVIDENCE_NOT_VALID')

    def test_repeated_legacy_extraction_cannot_reactivate_sidebar(self):
        text='08 / AI市场规模预计达到33万亿。';article,_=self.fixture(text)
        result={'method':'synthetic-isolated-test','companies':[{'name':'Synthetic Alpha Technology'}],
          'facts':[{'track':'industry','category':'market','entity_name':'','field':'market_size','value':'33万亿','quote':text,'paragraph_id':'p1','fact_type':'reported','verification_status':'source_reported'}]}
        for _ in range(2):
            db.save_extraction(article,result)
            fact=db.one('SELECT * FROM facts WHERE article_id=%s',(article['id'],))
            self.assertFalse(fact['active'])
            self.assertIsNone(db.one('SELECT * FROM cq_active_facts WHERE id=%s',(fact['id'],)))
        self.assertEqual(db.one('SELECT count(*) n FROM facts WHERE article_id=%s',(article['id'],))['n'],1)
    def test_unbound_quantity_not_returned_as_formal_data(self):
        text='Researchers used study identifier 12345 in the supplied reference appendix.'
        _,d=self.fixture(text);oid=self.addobs(d,text,'12345')
        with db.connection() as c:cq.gate_document(d['id'],c)
        rid=quality.ensure_claim(oid);detail=quality.claim_detail(rid)
        self.assertIsNone(detail['quantitative'])
        self.assertEqual(detail['quantitative_quality']['reason_code'],'NUMERIC_ROLE_UNBOUND')
        self.assertIsNotNone(db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,)))
    def test_frozen_preview_applies_without_second_snapshot(self):
        run='synthetic-preview-'+uuid.uuid4().hex
        cq.review(self.out,apply=False,run_id=run)
        before=db.one('SELECT snapshot_path,snapshot_sha256 FROM corpus_quality_runs WHERE run_id=%s',(run,))
        result=cq.apply_review(run)
        after=db.one('SELECT snapshot_path,snapshot_sha256 FROM corpus_quality_runs WHERE run_id=%s',(run,))
        self.assertEqual(before,after);self.assertEqual(result['latest_run']['mode'],'APPLY')


    def test_definite_share_citation_deleted_only_after_full_archive(self):
        article,d=self.fixture('The model reaches 71.5% on a reported benchmark under the stated evaluation protocol.')
        cid=uuid.uuid4().hex;url='https://twitter.com/intent/tweet?text=synthetic-isolated'
        with db.connection() as c:
            c.execute('INSERT INTO research_citations(id,document_id,url,data) VALUES(%s,%s,%s,%s)',(cid,d['id'],url,db.Jsonb({'anchor_text':'Share'})))
            cq.gate_document(d['id'],c)
        self.assertIsNone(db.one('SELECT * FROM research_citations WHERE id=%s',(cid,)))
        archived=db.one("SELECT * FROM corpus_record_archive WHERE record_type='CITATION' AND record_id=%s",(cid,))
        self.assertEqual(archived['full_row']['url'],url);self.assertTrue(Path(archived['snapshot_path']).is_file())
        self.assertIsNotNone(db.one('SELECT * FROM articles WHERE id=%s',(article['id'],)))
    def test_false_body_location_cannot_keep_functional_citation(self):
        _,d=self.fixture('The model reaches 71.5% on a reported benchmark under the stated evaluation protocol.')
        cid=uuid.uuid4().hex
        with db.connection() as c:
            c.execute('INSERT INTO research_citations(id,document_id,url,data) VALUES(%s,%s,%s,%s)',(cid,d['id'],'https://arxiv.org/abs/1234.56789',db.Jsonb({'anchor_text':'Paper','quote':'Absent body quote','paragraph_id':'p1'})))
            cq.gate_document(d['id'],c)
        self.assertEqual(cq.quality_state('CITATION',cid)['reason_code'],'CITATION_BODY_QUOTE_MISMATCH')
        self.assertIsNotNone(db.one('SELECT * FROM research_citations WHERE id=%s',(cid,)))
    def test_invalid_external_proof_stops_formal_confirmation_without_rewriting_case(self):
        import hashlib
        text='公司2025年营业收入为100亿元人民币，统计口径为合并财务报表。'
        _,d=self.fixture(text)
        obs=db.one("SELECT * FROM cq_active_observations WHERE document_id=%s AND data ? 'raw_value' LIMIT 1",(d['id'],))
        ref='synthetic-isolated-proof-'+uuid.uuid4().hex;url='https://official.synthetic.example.test/'+uuid.uuid4().hex
        raw=self.out/(uuid.uuid4().hex+'.json');raw.write_text(json.dumps({'synthetic_test_fixture':True,'content':'Synthetic ('+url+')\n【'+ref+'】 Source: open({}); Total lines: 1\nL0: '+text},ensure_ascii=False),'utf-8')
        source={'url':url,'source_type':'official_financial','method':'web_tool','http_status':None,'access_status':'READ','tool_reference':ref,'raw_path':str(raw),'raw_sha256':hashlib.sha256(raw.read_bytes()).hexdigest(),'text':text}
        case={'observation_id':obs['id'],'cohort':'commercialization','outcome':'PRIMARY_DISCLOSURE_CONFIRMED','conclusion':'Synthetic isolated exact source disclosure','comparison':{'scope_compatible':True,'reason':'Synthetic same reporting period'},'external_evidence':[{'source':source,'quote':text,'location':'L0','relation':'SUPPORTS','independence_group':'synthetic-test','reason':'Synthetic same exact disclosure'}]}
        packet=self.out/(uuid.uuid4().hex+'-packet.json');packet.write_text(json.dumps({'schema_version':quality.VERSION,'cases':[case]},ensure_ascii=False),'utf-8')
        quality.import_packet(packet)
        rid=quality.ensure_claim(obs['id']);before=db.one('SELECT * FROM rq_cases WHERE research_id=%s',(rid,))
        source_id=db.one('SELECT id FROM rq_sources WHERE url=%s',(url,))['id']
        with db.connection() as c:c.execute('UPDATE rq_sources SET raw_sha256=%s WHERE id=%s',('0'*64,source_id))
        cq.review(self.out,apply=True)
        self.assertIsNone(db.one('SELECT * FROM cq_active_claims WHERE research_id=%s',(rid,)))
        self.assertIsNone(db.one('SELECT * FROM cq_active_cases WHERE id=%s',(before['id'],)))
        self.assertEqual(db.one('SELECT * FROM rq_cases WHERE id=%s',(before['id'],)),before)
        self.assertEqual(quality.claim_detail(rid)['verification_status'],'PRIMARY_DISCLOSURE_CONFIRMED')
        self.assertEqual(quality.claim_detail(rid)['quality_status'],'QUARANTINED')
        self.assertIsNone(quality.claim_detail(rid)['quantitative'])
        quality.ensure_claim(obs['id'])
        self.assertIsNone(db.one('SELECT * FROM cq_active_claims WHERE research_id=%s',(rid,)))


    def test_validated_packet_restores_corrected_unbound_metric_but_bad_proof_cannot(self):
        import hashlib
        text='公司2025年营业收入为100亿元人民币，统计口径为合并财务报表。'
        article,d=self.fixture(text)
        obs=db.one("SELECT * FROM cq_active_observations WHERE document_id=%s AND data ? 'raw_value' LIMIT 1",(d['id'],))
        rid=quality.ensure_claim(obs['id'])
        with db.connection() as c:
            c.execute("UPDATE rq_quantities SET metric_type='other_reported_quantity' WHERE research_id=%s",(rid,))
            cq.gate_claim(rid,c)
        self.assertEqual(cq.quality_state('QUANTITY',rid)['quality_status'],'QUARANTINED')
        before=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,))
        ref='synthetic-restore-proof-'+uuid.uuid4().hex;url='https://official.synthetic.example.test/'+uuid.uuid4().hex
        raw=self.out/(uuid.uuid4().hex+'.json');raw.write_text(json.dumps({'synthetic_test_fixture':True,'content':'Synthetic ('+url+')\n【'+ref+'】 Source: open({}); Total lines: 1\nL0: '+text},ensure_ascii=False),'utf-8')
        digest=hashlib.sha256(raw.read_bytes()).hexdigest()
        source={'url':url,'source_type':'official_financial','method':'web_tool','http_status':None,'access_status':'READ','tool_reference':ref,'raw_path':str(raw),'raw_sha256':'0'*64,'text':text}
        quant={'metric_type':'revenue_arr_profit','value':before['value'],'unit':before['unit'],'currency':'CNY','statistical_year':2025,'geography':None,'research_object':'Synthetic company annual revenue','measurement_basis':'2025 consolidated annual revenue as explicitly disclosed in the official financial source','source_urls':[url],'is_estimate':False}
        case={'observation_id':obs['id'],'cohort':'commercialization','outcome':'PRIMARY_DISCLOSURE_CONFIRMED','conclusion':'Synthetic isolated field correction','comparison':{'scope_compatible':True,'reason':'Same explicit revenue and reporting year'},'quantitative':quant,'external_evidence':[{'source':source,'quote':text,'location':'L0','relation':'SUPPORTS','independence_group':'synthetic-test','reason':'Original financial disclosure'}]}
        packet={'schema_version':quality.VERSION,'cases':[case]};path=self.out/(uuid.uuid4().hex+'-packet.json');path.write_text(json.dumps(packet,ensure_ascii=False),'utf-8')
        with self.assertRaisesRegex(ValueError,'SHA256'):quality.import_packet(path)
        self.assertIsNone(db.one('SELECT * FROM cq_active_quantities WHERE research_id=%s',(rid,)))
        source['raw_sha256']=digest;path.write_text(json.dumps(packet,ensure_ascii=False),'utf-8')
        receipt=quality.import_packet(path)
        restored=db.one('SELECT * FROM cq_active_quantities WHERE research_id=%s',(rid,))
        self.assertEqual(restored['metric_type'],'revenue_arr_profit')
        self.assertEqual(cq.quality_state('QUANTITY',rid)['quality_status'],'ACTIVE')
        self.assertEqual(restored['verification_status'],'PRIMARY_DISCLOSURE_CONFIRMED')
        archive=db.rows("SELECT full_row,snapshot_path FROM corpus_record_archive WHERE record_type='QUANTITY' AND record_id=%s",(rid,))
        self.assertTrue(any(x['full_row']['metric_type']=='other_reported_quantity' for x in archive))
        self.assertTrue(all(Path(x['snapshot_path']).is_file() for x in archive))
        self.assertEqual(db.one('SELECT * FROM research_observations WHERE id=%s',(obs['id'],)),obs)
        self.assertEqual(len(receipt['case_ids']),1)

if __name__=='__main__':unittest.main()

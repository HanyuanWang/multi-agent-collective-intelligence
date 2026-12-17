"""Generated fragment removal regression tests in disposable PG, never production.

Synthetic text exists solely to exercise boundary, persistence and archive guards.
Network and request admission are patched to fail if this module tries to call them.
"""
import copy,json,sys,unittest,uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_corpus_quality as cq
import wi_industry_store as store
import wi_quantitative_transport as qv
import wi_research_quality as quality
import wi_quantitative_fragment_quality as fragment

class GeneratedFragmentPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex
        db.SCHEMA=cls.schema;db.migrate()
        cls.out=ROOT/'acceptance/quantitative-all-5138-20261106/tests'/cls.schema
        cls.out.mkdir(parents=True)
    @classmethod
    def tearDownClass(cls):
        from psycopg import sql
        assert cls.schema.startswith('wi_test_') and len(cls.schema)==40
        with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
        db.SCHEMA=cls.previous
    def setUp(self):
        self.network=patch.object(qv.acquisition,'fetch_public',side_effect=AssertionError('No HTTP permitted'))
        self.budget=patch.object(qv.channels,'consume_request',side_effect=AssertionError('No request admission permitted'))
        self.network.start();self.budget.start();self.addCleanup(self.network.stop);self.addCleanup(self.budget.stop)
    def fixture(self,mutate=None,persist=True,link=False):
        slug=uuid.uuid4().hex;url='https://synthetic.example.test/'+slug
        original='人工编辑段：某公司披露2025年合并收入为200亿元，保留待外部核实。'
        target='What happened： 合成测试公司于2025年报告营业收入100亿元，这仅是隔离测试片段。'
        marker='总结由 deepseek-ai/DeepSeek-V3.2 生成'
        closing='[[Synthetic/2025/收入100亿元]] https://original.synthetic.example.test/report'
        paragraphs=[{'id':'p1','kind':'h2','text':'Editorial research'}, {'id':'p2','kind':'p','text':original},
          {'id':'p3','kind':'h2','text':'Generated summary test section '+slug}, {'id':'p4','kind':'p','text':target},
          {'id':'p5','kind':'p','text':marker},{'id':'p6','kind':'p','text':closing},
          {'id':'p7','kind':'h2','text':'Independent editorial section'}, {'id':'p8','kind':'p','text':'人工编辑说明：以上报道尚待核验，不能把AI生成内容替代实际披露。'}]
        doc={'url':url,'title':'Isolated synthetic boundary test','publisher':'Synthetic fixture','source_kind':'official','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','paragraphs':paragraphs,'markdown':'\n\n'.join(p['text'] for p in paragraphs)}
        article=db.save_article(doc)
        with db.connection() as c:document=store.index_item(store._article_input(article,{'text_complete':True,'quality_level':3}),c)
        pid='p6' if link else 'p4';text=closing if link else target;oid=uuid.uuid4().hex
        with db.connection() as c:
            c.execute("INSERT INTO research_observations(id,document_id,field,quote,paragraph_id,assertion_kind,data) VALUES(%s,%s,'quantitative_data',%s,%s,'REPORTED_FACT',%s)",(oid,document['id'],text,pid,db.Jsonb({'raw_value':'100亿元','method':'synthetic-isolated-test'})))
        rid=quality.ensure_claim(oid);claim=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,));quant=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,))
        snap={**claim,'value':quant['value'],'article_version':article['version']};run='synthetic-generated-'+slug
        with db.connection() as c:
            c.execute("INSERT INTO rq_verification_backlog(id,research_id,priority,reason) VALUES(%s,%s,'P0','Synthetic isolated backlog fixture')",(uuid.uuid4().hex,rid))
            c.execute('INSERT INTO qv_runs(run_id,cohort_sha256,cohort_path,expected_count) VALUES(%s,%s,%s,1)',(run,qv.sha(rid),str(self.out)))
            c.execute("INSERT INTO qv_items(run_id,research_id,ordinal,original_status,priority,body_complete,source_url,source_snapshot) VALUES(%s,%s,1,'UNVERIFIED','P0',true,%s,%s)",(run,rid,url,db.Jsonb(json.loads(qv.json_text(snap)))))
        loc=snap['evidence_location'];section=paragraphs[2:6]
        review={'run_id':run,'research_id':rid,'decision':'INVALID_COMPOUND_EXTRACTION','reason':'Synthetic complete-section review: generated summary fragment must not enter formal original-source research evidence.','original_value':snap['value'],'corrected_value':None,'original_evidence':text,'full_context':text,'evidence_location':loc,'generation_section_binding':{'source_article_id':article['id'],'source_version':article['version'],'source_content_hash':loc['article_content_hash'],'section_heading':section[0],'section_paragraph_ids':[p['id'] for p in section],'section_paragraphs':section,'generation_marker':paragraphs[4],'closing_source_link_paragraphs':[paragraphs[5]],'section_sha256':qv.sha(qv.json_text(section)),'record_paragraph_index_in_section':3 if link else 1,'frozen_evidence_kind':'p','is_heading_or_link_only':link},'external_fact_confirmed':False}
        if mutate:mutate(review)
        path=self.out/(slug+'-batch.json');path.write_text(json.dumps({'run_id':run,'reviews':[review]},ensure_ascii=False,indent=2),'utf-8')
        if persist:qv.record_local_reviews(path)
        return {'article':article,'doc':document,'rid':rid,'oid':oid,'run':run,'path':path,'review':review,'paragraphs':paragraphs}
    def call(self,f,apply=True):return fragment.withdraw_proven_generated_fragments(f['run'],f['path'],apply=apply)
    def removal_count(self):return db.one("SELECT count(*) n FROM corpus_record_state WHERE reason_code=%s",(fragment.REASON,))['n']
    def reject(self,f,regex):
        before=self.removal_count()
        with self.assertRaisesRegex(ValueError,regex):self.call(f)
        self.assertEqual(before,self.removal_count())
    def test_actual_archive_three_views_and_source_retention(self):
        f=self.fixture();a=db.one('SELECT * FROM articles WHERE id=%s',(f['article']['id'],));v=db.one('SELECT * FROM article_versions WHERE article_id=%s',(a['id'],));rows={k:db.one('SELECT * FROM '+t+' WHERE '+key+'=%s',(rid,)) for k,t,key,rid in [('OBSERVATION','research_observations','id',f['oid']),('CLAIM','rq_claims','research_id',f['rid']),('QUANTITY','rq_quantities','research_id',f['rid'])]}
        editorial=db.one("SELECT id FROM cq_active_observations WHERE document_id=%s AND paragraph_id='p2' LIMIT 1",(f['doc']['id'],))
        self.assertIsNotNone(editorial)
        result=self.call(f);self.assertEqual(result['new_derived_records_removed'],3)
        for kind,table,key,rid in [('OBSERVATION','observations','id',f['oid']),('CLAIM','claims','research_id',f['rid']),('QUANTITY','quantities','research_id',f['rid'])]:
            self.assertIsNone(db.one('SELECT * FROM cq_active_'+table+' WHERE '+key+'=%s',(rid,)))
            archive=db.one('SELECT * FROM corpus_record_archive WHERE record_type=%s AND record_id=%s ORDER BY archived_at DESC LIMIT 1',(kind,rid))
            self.assertEqual(archive['full_row'],json.loads(cq.canonical(rows[kind])));self.assertTrue(Path(archive['snapshot_path']).is_file())
            self.assertTrue(any(json.loads(line)['record_id']==rid for line in Path(archive['snapshot_path']).read_text('utf-8').splitlines()))
            self.assertEqual(cq.quality_state(kind,rid)['reason_code'],fragment.REASON)
        self.assertIsNotNone(db.one('SELECT * FROM cq_active_observations WHERE id=%s',(editorial['id'],)))
        self.assertEqual(a,db.one('SELECT * FROM articles WHERE id=%s',(a['id'],)));self.assertEqual(v,db.one('SELECT * FROM article_versions WHERE id=%s',(v['id'],)))
        self.assertEqual(db.one('SELECT expected_count FROM qv_runs WHERE run_id=%s',(f['run'],))['expected_count'],1)
        self.assertEqual(db.one('SELECT status FROM rq_verification_backlog WHERE research_id=%s',(f['rid'],))['status'],'REMOVED_LOW_QUALITY')
        self.assertEqual(db.one('SELECT verification_status FROM rq_claims WHERE research_id=%s',(f['rid'],))['verification_status'],'UNVERIFIED')
    def test_replay_idempotent_and_no_new_archive(self):
        f=self.fixture();first=self.call(f);n=db.one('SELECT count(*) n FROM corpus_record_archive')['n'];again=self.call(f)
        self.assertEqual(first['new_derived_records_removed'],3);self.assertEqual(again['new_derived_records_removed'],0);self.assertIsNone(again['supplement_id']);self.assertEqual(n,db.one('SELECT count(*) n FROM corpus_record_archive')['n'])
    def test_readonly_preview_writes_nothing(self):
        f=self.fixture();before=self.removal_count();r=self.call(f,False);self.assertEqual(r['eligible_derived_records'],3);self.assertEqual(r['new_derived_records_removed'],0);self.assertEqual(before,self.removal_count())
    def test_exact_closing_link_is_title_only_not_generated_body(self):
        f=self.fixture(link=True);r=self.call(f);self.assertEqual(r['new_derived_records_removed'],3)
        state=cq.quality_state('CLAIM',f['rid']);decision=db.one('SELECT checks FROM corpus_review_items WHERE decision_id=%s',(state['decision_id'],))['checks'];self.assertEqual(decision['generation_section']['fragment_role'],'SOURCE_LINK_ONLY_IN_GENERATED_SECTION');self.assertFalse(decision['generation_section']['link_title_itself_proven_generated'])
    def test_unpersisted_review_rejected(self):self.reject(self.fixture(persist=False),'persisted INVALID')
    def test_incomplete_section_rejected(self):
        def mutate(r):r['generation_section_binding']['section_paragraphs']=r['generation_section_binding']['section_paragraphs'][:-1]
        self.reject(self.fixture(mutate),'continuous section')
    def test_false_section_sha_rejected(self):
        self.reject(self.fixture(lambda r:r['generation_section_binding'].update(section_sha256='0'*64)),'section SHA')
    def test_cross_section_marker_rejected(self):
        def mutate(r):r['generation_section_binding']['generation_marker']={'id':'p8','kind':'p','text':'总结由 deepseek-ai/DeepSeek-V3.2 生成'}
        self.reject(self.fixture(mutate),'marker paragraph')
    def test_marker_in_other_section_does_not_remove_editorial(self):
        f=self.fixture();review=f['review'];version=db.one('SELECT document,content_hash FROM article_versions WHERE article_id=%s',(f['article']['id'],));frozen=db.one('SELECT source_snapshot FROM qv_items WHERE run_id=%s',(f['run'],))['source_snapshot']
        review=copy.deepcopy(review);review['generation_section_binding']['section_heading']=f['paragraphs'][0];review['generation_section_binding']['section_paragraphs']=f['paragraphs'][:2];review['generation_section_binding']['section_paragraph_ids']=['p1','p2'];review['generation_section_binding']['section_sha256']=qv.sha(qv.json_text(f['paragraphs'][:2]))
        with self.assertRaisesRegex(ValueError,'marker required'):fragment.validate_section(review,frozen,version)
    def test_false_marker_from_same_section_text_rejected(self):
        self.reject(self.fixture(lambda r:r['generation_section_binding']['generation_marker'].update(text='Summary produced by human editor')),'continuous section|marker paragraph')
    def test_changed_original_article_document_rejected(self):
        f=self.fixture();v=db.one('SELECT document FROM article_versions WHERE article_id=%s',(f['article']['id'],));v['document']['paragraphs'][3]['text']+=' mutation'
        with db.connection() as c:c.execute('UPDATE article_versions SET document=%s WHERE article_id=%s',(db.Jsonb(v['document']),f['article']['id']))
        self.reject(f,'document/content SHA')
    def test_local_transcript_tamper_rejected(self):
        f=self.fixture();local=db.one('SELECT review_path FROM qv_local_reviews WHERE run_id=%s',(f['run'],));p=Path(local['review_path']);p.write_bytes(p.read_bytes()+b' ');self.reject(f,'transcript SHA')
    def test_parent_batch_tamper_rejected(self):
        f=self.fixture();f['path'].write_bytes(f['path'].read_bytes()+b' ');self.reject(f,'parent batch SHA')
    def test_current_confirmed_quantity_rejected(self):
        f=self.fixture()
        with db.connection() as c:c.execute("UPDATE rq_quantities SET verification_status='PRIMARY_DISCLOSURE_CONFIRMED' WHERE research_id=%s",(f['rid'],))
        self.reject(f,'Later confirmed')
    def test_later_primary_case_rejected_even_if_current_status_unverified(self):
        f=self.fixture();iid=uuid.uuid4().hex
        with db.connection() as c:
            c.execute("INSERT INTO rq_imports(id,packet_hash,source_path,case_count,receipt) VALUES(%s,%s,%s,1,'{}')",(iid,uuid.uuid4().hex,str(self.out)))
            c.execute("INSERT INTO rq_cases(id,research_id,import_id,cohort,outcome,conclusion,comparison,evidence_count,packet_case,created_at) VALUES(%s,%s,%s,'commercialization','PRIMARY_DISCLOSURE_CONFIRMED','Synthetic subsequent confirmation fixture','{}',0,'{}',clock_timestamp())",(uuid.uuid4().hex,f['rid'],iid))
        self.reject(f,'Later PRIMARY')
    def test_other_external_primary_source_kept(self):
        f=self.fixture();sid=uuid.uuid4().hex
        with db.connection() as c:c.execute("INSERT INTO rq_sources(id,url,title,publisher,source_type,method,access_status,raw_path,raw_sha256,text_sha256,source_text) VALUES(%s,%s,'Synthetic official source','Synthetic issuer','official_financial','web_tool','READ',%s,%s,%s,%s)",(sid,'https://original.synthetic.example.test/'+sid,str(self.out),qv.sha('raw'),qv.sha('text'),'Synthetic independent original disclosure fixture, never production.'))
        row=db.one('SELECT * FROM rq_sources WHERE id=%s',(sid,))
        cq.review_supplement([{'record_type':'EXTERNAL_SOURCE','record_id':sid,'row':row,'table':'rq_sources'}],lambda r:cq.verdict('ACTIVE','SYNTHETIC_TEST_ONLY','Synthetic fixture retention guard, no real fact claim.'),'test-only','synthetic-source-'+uuid.uuid4().hex)
        self.call(f);self.assertEqual(row,db.one('SELECT * FROM rq_sources WHERE id=%s',(sid,)));self.assertIsNotNone(db.one('SELECT * FROM cq_active_sources WHERE id=%s',(sid,)))

if __name__=='__main__':unittest.main()

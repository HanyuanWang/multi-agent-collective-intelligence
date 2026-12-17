"""Model-tagged summary-only withdrawals in disposable PostgreSQL, no HTTP.

Synthetic articles and quantities are isolated regression fixtures only. They
are never loaded into the production corpus or reported as collected content.
"""
import copy,json,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from bs4 import BeautifulSoup
from tests import test_quantitative_fragment_quality as base
from tests.test_quantitative_fragment_quality import db,cq,store,qv,quality,fragment,ROOT

class ModelTaggedSummaryPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):base.GeneratedFragmentPGTests.setUpClass.__func__(cls)
    @classmethod
    def tearDownClass(cls):base.GeneratedFragmentPGTests.tearDownClass.__func__(cls)
    def setUp(self):base.GeneratedFragmentPGTests.setUp(self)
    def fixture(self,mutate=None,persist=True,category="aigcnews"):
        slug=uuid.uuid4().hex;url='https://www.xuexiaigc.com/'+category+'/synthetic-'+slug+'/'
        editorial='人工编辑保留段：合成测试公司披露2025年合并收入200亿元，此内容仅为隔离回归，不是真实财经数据。'+slug
        target='合成测试生成摘要：测试公司2025年报告营业收入100亿元，这是明确隔离的测试假设；不能作为公司原始披露或真实采集结果，正常人工编辑和外部一级证据必须保留。'
        metadata='【原文链接】 阅读原文 [ 1000字 | 5分钟 ] 【原文作者】 Synthetic Original 【摘要模型】 synthetic-model-test-v1 【摘要评分】 ★★★★☆'
        ps=[{'id':'p1','kind':'h2','text':'Original editorial section '+slug},{'id':'p2','kind':'p','text':editorial},{'id':'p3','kind':'h2','text':'文章摘要'},{'id':'p4','kind':'p','text':'【关 键 词】 合成测试 、 隔离回归'},{'id':'p5','kind':'p','text':target},{'id':'p6','kind':'h2','text':'原文和模型'},{'id':'p7','kind':'p','text':metadata},{'id':'p8','kind':'h2','text':'Other retained editorial section'},{'id':'p9','kind':'p','text':'人工原文编辑说明：以上测试值均为隔离数据，原文、原作者与外部披露不得随摘要删除。'}]
        html='<html><head><title>Synthetic model-tagged article '+slug+'</title></head><body><article class="panel-body single"><h2>'+ps[0]['text']+'</h2><p>'+editorial+'</p><h2>文章摘要</h2><p>'+ps[3]['text']+'</p><p>'+target+'</p><h2>原文和模型</h2><p><strong>【原文链接】</strong> <a href="https://original.example.test/'+slug+'">阅读原文</a> [ 1000字 | 5分钟 ] <strong>【原文作者】</strong> <a href="https://original.example.test/author">Synthetic Original</a> <strong>【摘要模型】</strong> <a href="https://www.xuexiaigc.com/tag/synthetic-model-test-v1/">synthetic-model-test-v1</a> <strong>【摘要评分】</strong> ★★★★☆</p><h2>'+ps[7]['text']+'</h2><p>'+ps[8]['text']+'</p></article></body></html>'
        raw=html.encode();body=ROOT/'runtime/public-responses'/(qv.sha(raw)+'.html');body.write_bytes(raw)
        doc={'url':url,'title':'Synthetic model-summary test '+slug,'publisher':'Synthetic fixture','source_kind':'official','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','collected_at':'2025-07-01T00:00:00+00:00','paragraphs':ps,'markdown':'\n\n'.join(p['text'] for p in ps),'metadata':{'provider':'public_url','http_status':200,'content_type':'text/html; charset=utf-8','content_storage_allowed':True,'public_response_path':str(body),'response_sha256':qv.sha(raw),'public_response_archive_scope':'public_html_without_session_credentials; not_fulltext_success'}}
        article=db.save_article(doc)
        with db.connection() as c:document=store.index_item(store._article_input(article,{'text_complete':True,'quality_level':3}),c)
        editor_id=uuid.uuid4().hex;oid=uuid.uuid4().hex
        with db.connection() as c:
            for key,text,pid,val in [(editor_id,editorial,'p2','200亿元'),(oid,target,'p5','100亿元')]:c.execute("INSERT INTO research_observations(id,document_id,field,quote,paragraph_id,assertion_kind,data) VALUES(%s,%s,'quantitative_data',%s,%s,'REPORTED_FACT',%s)",(key,document['id'],text,pid,db.Jsonb({'raw_value':val,'method':'synthetic-model-summary-isolated-test'})))
        quality.ensure_claim(editor_id);rid=quality.ensure_claim(oid);claim=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,));quant=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,));snap={**claim,'value':quant['value'],'article_version':article['version']};run='synthetic-model-summary-'+slug
        with db.connection() as c:
            c.execute('INSERT INTO qv_runs(run_id,cohort_sha256,cohort_path,expected_count) VALUES(%s,%s,%s,1)',(run,qv.sha(rid),str(self.out)))
            c.execute("INSERT INTO qv_items(run_id,research_id,ordinal,original_status,priority,body_complete,source_url,source_snapshot) VALUES(%s,%s,1,'UNVERIFIED','P0',true,%s,%s)",(run,rid,url,db.Jsonb(json.loads(qv.json_text(snap)))))
            c.execute("INSERT INTO rq_verification_backlog(id,research_id,priority,reason) VALUES(%s,%s,'P0','Synthetic isolated model summary test')",(uuid.uuid4().hex,rid))
        task=qv.claim_task(run,qv.ensure_source_task(run,url,[rid],role='PRIMARY_VERIFICATION')['task_id']);capture=qv.capture_archive(task,article['id'],article['version']);self.assertEqual(capture['state'],'READ');version=db.one('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(article['id'],article['version']))
        with db.connection() as c:proof=fragment.build_model_tagged_article_summary_proof(c,snap,version,capture['receipt_id'])
        if mutate:mutate(proof)
        review={'run_id':run,'research_id':rid,'decision':'INVALID_COMPOUND_EXTRACTION','reason':'Synthetic exact complete h2 section, explicit summary model metadata and actual raw HTML prove only this generated summary fragment inadmissible as original-source fact evidence.','original_value':snap['value'],'corrected_value':None,'original_evidence':target,'full_context':target,'evidence_location':snap['evidence_location'],'model_tagged_summary_binding':proof}
        bp=self.out/(slug+'-model-summary-reviews.json');bp.write_text(qv.json_text({'run_id':run,'reviews':[review]}),'utf-8');mp=self.out/(slug+'-model-summary-proofs.json');mp.write_text(qv.json_text({'run_id':run,'proofs':[proof]}),'utf-8')
        if persist:qv.record_local_reviews(bp)
        return {'run':run,'rid':rid,'oid':oid,'editor_id':editor_id,'article':article,'doc':document,'body':body,'html':html,'snapshot':snap,'version':version,'capture':capture,'batch':bp,'manifest':mp,'proof':proof,'paragraphs':ps}
    def call(self,f,apply=True):return fragment.withdraw_proven_model_tagged_article_summaries(f['run'],f['batch'],f['manifest'],apply=apply)
    def reject(self,f,regex):
        n=db.one('SELECT count(*) n FROM corpus_record_archive')['n']
        with self.assertRaisesRegex(ValueError,regex):self.call(f)
        self.assertEqual(n,db.one('SELECT count(*) n FROM corpus_record_archive')['n'])
    def test_archive_three_derived_views_preserves_article_editorial_external_and_parent(self):
        f=self.fixture();before=db.one('SELECT * FROM article_versions WHERE article_id=%s',(f['article']['id'],));parent=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['capture']['receipt_id'],));sid=uuid.uuid4().hex
        with db.connection() as c:c.execute("INSERT INTO rq_sources(id,url,title,publisher,source_type,method,access_status,raw_path,raw_sha256,text_sha256,source_text) VALUES(%s,%s,'Synthetic original source','Synthetic issuer','official_financial','web_tool','READ',%s,%s,%s,%s)",(sid,'https://original.example.test/'+sid,str(self.out),qv.sha('raw'),qv.sha('text'),'Synthetic retained original disclosure.'))
        external=db.one('SELECT * FROM rq_sources WHERE id=%s',(sid,));cq.review_supplement([{'record_type':'EXTERNAL_SOURCE','record_id':sid,'row':external,'table':'rq_sources'}],lambda r:cq.verdict('ACTIVE','SYNTHETIC_TEST_ONLY','Retention control only.'),'test-only','synthetic-summary-source-'+uuid.uuid4().hex)
        self.assertEqual(self.call(f)['new_derived_records_removed'],3)
        for kind,view,key,val in [('OBSERVATION','observations','id',f['oid']),('CLAIM','claims','research_id',f['rid']),('QUANTITY','quantities','research_id',f['rid'])]:
            self.assertIsNone(db.one('SELECT * FROM cq_active_'+view+' WHERE '+key+'=%s',(val,)));state=cq.quality_state(kind,val);self.assertEqual(state['reason_code'],fragment.MODEL_SUMMARY_REASON);archive=db.one('SELECT * FROM corpus_record_archive WHERE decision_id=%s',(state['decision_id'],));self.assertTrue(Path(archive['snapshot_path']).is_file());self.assertTrue(archive['full_row']);self.assertTrue(any(json.loads(line)['record_id']==val for line in Path(archive['snapshot_path']).read_text('utf-8').splitlines()))
        self.assertEqual(before,db.one('SELECT * FROM article_versions WHERE id=%s',(before['id'],)));self.assertEqual(parent,db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(parent['receipt_id'],)));self.assertIsNotNone(db.one('SELECT * FROM cq_active_observations WHERE id=%s',(f['editor_id'],)));self.assertEqual(external,db.one('SELECT * FROM cq_active_sources WHERE id=%s',(sid,)));self.assertEqual(db.one('SELECT expected_count FROM qv_runs WHERE run_id=%s',(f['run'],))['expected_count'],1);self.assertEqual(db.one('SELECT status FROM rq_verification_backlog WHERE research_id=%s',(f['rid'],))['status'],'REMOVED_LOW_QUALITY')
    def test_idempotent_archive_replay(self):
        f=self.fixture();self.call(f);n=db.one('SELECT count(*) n FROM corpus_record_archive')['n'];self.assertEqual(self.call(f)['new_derived_records_removed'],0);self.assertEqual(n,db.one('SELECT count(*) n FROM corpus_record_archive')['n'])
    def test_readonly_preview_zero_writes(self):
        f=self.fixture();n=db.one('SELECT count(*) n FROM corpus_record_archive')['n'];r=self.call(f,False);self.assertEqual(r['eligible_derived_records'],3);self.assertEqual(r['new_derived_records_removed'],0);self.assertEqual(n,db.one('SELECT count(*) n FROM corpus_record_archive')['n'])
    def test_unpersisted_invalid_rejected(self):self.reject(self.fixture(persist=False),'persisted INVALID')
    def test_whole_section_omission_rejected(self):self.reject(self.fixture(lambda p:p['whole_summary_section_paragraphs'].pop()),'whole-boundary proof mismatch')
    def test_model_identity_forgery_rejected(self):self.reject(self.fixture(lambda p:p.update(declared_summary_model='other-model')),'proof mismatch')
    def test_dom_hash_forgery_rejected(self):self.reject(self.fixture(lambda p:p.update(summary_target_html_sha256='0'*64)),'proof mismatch')
    def test_offset_forgery_rejected(self):self.reject(self.fixture(lambda p:p.update(quote_start_in_summary=1)),'proof mismatch')
    def test_parent_other_article_rejected(self):
        a=self.fixture();self.reject(self.fixture(lambda p:p.update(source_receipt_id=a['capture']['receipt_id'])),'URL|version')
    def test_raw_bytes_tamper_rejected(self):
        f=self.fixture();f['body'].write_bytes(f['body'].read_bytes()+b'changed');self.reject(f,'SHA|changed|mismatch')
    def test_immutable_original_tamper_rejected(self):
        f=self.fixture();v=copy.deepcopy(f['version']['document']);v['paragraphs'][4]['text']+=' altered'
        with db.connection() as c:c.execute('UPDATE article_versions SET document=%s WHERE article_id=%s',(db.Jsonb(v),f['article']['id']))
        self.reject(f,'SHA|mismatch|changed')
    def test_persisted_transcript_tamper_rejected(self):
        f=self.fixture();p=Path(db.one('SELECT review_path FROM qv_local_reviews WHERE run_id=%s',(f['run'],))['review_path']);p.write_bytes(p.read_bytes()+b' ');self.reject(f,'transcript SHA')
    def test_later_confirmed_claim_rejected(self):
        f=self.fixture()
        with db.connection() as c:c.execute("UPDATE rq_claims SET verification_status='PRIMARY_DISCLOSURE_CONFIRMED' WHERE research_id=%s",(f['rid'],))
        self.reject(f,'Later confirmed')
    def test_later_primary_case_rejected_without_claim_promotion(self):
        f=self.fixture();iid=uuid.uuid4().hex
        with db.connection() as c:
            c.execute("INSERT INTO rq_imports(id,packet_hash,source_path,case_count,receipt) VALUES(%s,%s,%s,1,'{}')",(iid,uuid.uuid4().hex,str(self.out)))
            c.execute("INSERT INTO rq_cases(id,research_id,import_id,cohort,outcome,conclusion,comparison,evidence_count,packet_case,created_at) VALUES(%s,%s,%s,'commercialization','PRIMARY_DISCLOSURE_CONFIRMED','Synthetic later confirmation','{}',0,'{}',clock_timestamp())",(uuid.uuid4().hex,f['rid'],iid))
        self.reject(f,'Later PRIMARY')
    def test_editorial_before_summary_is_ineligible(self):
        f=self.fixture();s=copy.deepcopy(f['snapshot']);t=f['paragraphs'][1]['text'];s['original_evidence']=t;s['evidence_location'].update(paragraph_id='p2',character_start=0,character_end=len(t),paragraph_sha256=qv.sha(t),quote_sha256=qv.sha(t))
        with db.connection() as c:
            with self.assertRaisesRegex(ValueError,'outside model-tagged summary body'):fragment.build_model_tagged_article_summary_proof(c,s,f['version'],f['capture']['receipt_id'])
    def test_keyword_paragraph_is_ineligible(self):
        f=self.fixture();s=copy.deepcopy(f['snapshot']);t=f['paragraphs'][3]['text'];s['original_evidence']=t;s['evidence_location'].update(paragraph_id='p4',character_start=0,character_end=len(t),paragraph_sha256=qv.sha(t),quote_sha256=qv.sha(t))
        with db.connection() as c:
            with self.assertRaisesRegex(ValueError,'outside model-tagged summary body'):fragment.build_model_tagged_article_summary_proof(c,s,f['version'],f['capture']['receipt_id'])
    def test_fake_page_wide_AI_label_not_model_attribution(self):
        f=self.fixture();s=BeautifulSoup(f['html'].replace('【摘要模型】','AI工具协助'),'html.parser')
        with self.assertRaisesRegex(ValueError,'explicit complete model attribution'):fragment._model_summary_dom(s)
    def test_unknown_extra_between_summary_and_next_h2_rejected(self):
        f=self.fixture();s=BeautifulSoup(f['html'].replace('<h2>原文和模型</h2>','<p>Unclassified editorial paragraph must not disappear.</p><h2>原文和模型</h2>'),'html.parser')
        with self.assertRaisesRegex(ValueError,'complete raw heading'):fragment._model_summary_dom(s)
    def test_model_marker_in_other_container_rejected(self):
        f=self.fixture();s=BeautifulSoup(f['html'],'html.parser');meta=[n for n in s.find_all('p') if '【摘要模型】' in n.get_text()][0];meta.extract();s.body.append(meta)
        with self.assertRaisesRegex(ValueError,'next actual h2 and metadata'):fragment._model_summary_dom(s)
    def test_hidden_model_attribution_rejected(self):
        f=self.fixture();s=BeautifulSoup(f['html'],'html.parser');[n for n in s.find_all('a') if n.get_text()=='synthetic-model-test-v1'][0]['hidden']=''
        with self.assertRaisesRegex(ValueError,'visible static DOM'):fragment._model_summary_dom(s)
    def test_metadata_next_heading_forgery_rejected(self):self.reject(self.fixture(lambda p:p['next_section_heading'].update(text='Forged outside boundary')),'proof mismatch')
    def test_archive_first_verification_not_skipped(self):
        f=self.fixture();n=db.one('SELECT count(*) n FROM corpus_record_archive')['n']
        with patch.object(cq,'review_supplement',return_value=None):
            with self.assertRaisesRegex(ValueError,'archive-first removal did not persist'):self.call(f)
        self.assertEqual(n,db.one('SELECT count(*) n FROM corpus_record_archive')['n']);self.assertIsNotNone(db.one('SELECT * FROM cq_active_observations WHERE id=%s',(f['oid'],)))

    def test_gptgpts_same_explicit_model_summary_archives_exact_three(self):
        f=self.fixture(category='gptgpts');self.assertEqual(self.call(f,False)['eligible_derived_records'],3);self.assertEqual(self.call(f)['new_derived_records_removed'],3);self.assertIsNotNone(db.one('SELECT * FROM cq_active_observations WHERE id=%s',(f['editor_id'],)))
    def test_unproven_other_category_still_rejected(self):
        n=db.one('SELECT count(*) n FROM corpus_record_state WHERE reason_code=%s',(fragment.MODEL_SUMMARY_REASON,))['n']
        with self.assertRaisesRegex(ValueError,'actual supported article source'):self.fixture(category='unknown-category')
        self.assertEqual(n,db.one('SELECT count(*) n FROM corpus_record_state WHERE reason_code=%s',(fragment.MODEL_SUMMARY_REASON,))['n'])

if __name__=='__main__':unittest.main()
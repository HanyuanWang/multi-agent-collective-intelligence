"""AI sidebar DOM guards with real archive machinery in disposable PG only."""
import copy,json,sys,unittest,uuid
from pathlib import Path
from tests import test_quantitative_fragment_quality as base
from tests.test_quantitative_fragment_quality import db,cq,store,qv,quality,fragment,ROOT
from bs4 import BeautifulSoup

class AISidebarPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):base.GeneratedFragmentPGTests.setUpClass.__func__(cls)
    @classmethod
    def tearDownClass(cls):base.GeneratedFragmentPGTests.tearDownClass.__func__(cls)
    def setUp(self):base.GeneratedFragmentPGTests.setUp(self)
    def fixture(self,mutate=None,persist=True,hidden=False,overlap=False,duplicate=False,skip_other=False):
        slug=uuid.uuid4().hex;url='https://news.pedaily.cn/synthetic-isolated-tests/'+slug
        author=('Synthetic editorial source '+slug+' reports annual revenue of 200 million dollars on its stated consolidated basis, with no independent validation implied. This entire body remains present and must never be removed by a sidebar decision.')
        quote='Synthetic AI reading assistant summary reports revenue of 100 million dollars; these invented test words are not a real fact.'
        label='AI Assistant AI 阅读助手';side='<div id="newsaiinvestor" class="newsaiinvestor"><div class="newsai"><h3 class="h-title"'+(' style="display:none"' if hidden else '')+'><span>AI Assistant</span> AI 阅读助手</h3><div class="txt">'+quote+'</div></div></div>'
        main='<div id="news-content" class="news-content"><p>'+author+'</p>'+(side if overlap else '')+'</div>'
        body=('<html><head><title>Synthetic isolated sidebar '+slug+'</title></head><body><article id="final-content">'+main+('' if overlap else '<div class="news-show-r">'+side+('</div>'))+(side if duplicate else '')+'</article></body></html>').encode()
        path=ROOT/'runtime/public-responses'/(qv.sha(body)+'.html');path.write_bytes(body)
        doc={'url':url,'title':'Synthetic isolated sidebar '+slug,'publisher':'Synthetic test fixture','source_kind':'official','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','collected_at':'2025-07-01T00:00:00+00:00','paragraphs':[{'id':'p1','kind':'p','text':author},{'id':'p2','kind':'h3','text':label},{'id':'p3','kind':'p','text':quote}],'markdown':author+'\n\n'+label+'\n\n'+quote,'metadata':{'provider':'public_url','http_status':200,'content_type':'text/html; charset=utf-8','content_storage_allowed':True,'public_response_path':str(path),'response_sha256':qv.sha(body),'public_response_archive_scope':'public_html_without_session_credentials; not_fulltext_success'}}
        a=db.save_article(doc)
        with db.connection() as c:d=store.index_item(store._article_input(a,{'text_complete':True,'quality_level':3}),c)
        oid=uuid.uuid4().hex
        with db.connection() as c:c.execute("INSERT INTO research_observations(id,document_id,field,quote,paragraph_id,assertion_kind,data) VALUES(%s,%s,'quantitative_data',%s,'p3','REPORTED_FACT',%s)",(oid,d['id'],quote,db.Jsonb({'raw_value':'100 million','method':'synthetic-isolated-test'})))
        rid=quality.ensure_claim(oid);claim=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,));quant=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,));snap={**claim,'value':quant['value'],'article_version':a['version']};run='synthetic-ai-sidebar-'+slug
        with db.connection() as c:
            c.execute('INSERT INTO qv_runs(run_id,cohort_sha256,cohort_path,expected_count) VALUES(%s,%s,%s,1)',(run,qv.sha(rid),str(self.out)))
            c.execute("INSERT INTO qv_items(run_id,research_id,ordinal,original_status,priority,body_complete,source_url,source_snapshot) VALUES(%s,%s,1,'UNVERIFIED','P0',true,%s,%s)",(run,rid,url,db.Jsonb(json.loads(qv.json_text(snap)))))
            c.execute("INSERT INTO rq_verification_backlog(id,research_id,priority,reason) VALUES(%s,%s,'P0','Synthetic isolated sidebar fixture')",(uuid.uuid4().hex,rid))
        task=qv.ensure_source_task(run,url,[rid],role='PRIMARY_VERIFICATION');task=qv.claim_task(run,task['task_id']);capture=qv.capture_archive(task,a['id'],a['version']);self.assertEqual(capture['state'],'READ')
        n=BeautifulSoup(body,'html.parser').select_one('#newsaiinvestor');proof={'research_id':rid,'exact_quote':quote,'source_receipt_id':capture['receipt_id'],'raw_body_path':str(path),'raw_body_sha256':qv.sha(body),'selector':'#newsaiinvestor','selected_html_sha256':qv.sha(str(n)),'selected_text_sha256':qv.sha(n.get_text(' ',strip=True)),'visible_generation_label':'AI 阅读助手','quote_start_in_selected_text':n.get_text(' ',strip=True).index(quote),'outside_author_main_body':True}
        if mutate:mutate(proof)
        review={'run_id':run,'research_id':rid,'decision':'INVALID_COMPOUND_EXTRACTION','reason':'Synthetic archived DOM proves this particular extraction is AI reading assistant sidebar text, preserving the independent editorial body.','original_value':snap['value'],'corrected_value':None,'original_evidence':quote,'full_context':quote,'evidence_location':snap['evidence_location'],'generated_sidebar_raw_DOM_proof':proof}
        batch={'run_id':run,'reviews':[review]}
        if skip_other:batch['reviews'].append({'run_id':run,'research_id':uuid.uuid4().hex,'decision':'CALCULATION_REPRODUCED','synthetic_unprocessed_non_target':True})
        bp=self.out/(slug+'-sidebar-reviews.json');bp.write_text(qv.json_text(batch),'utf-8');mp=self.out/(slug+'-DOM-proofs.json');mp.write_text(qv.json_text({'run_id':run,'proofs':[proof]}),'utf-8')
        if persist:
            transcript={**review,'parent_review_path':str(bp.resolve()),'parent_review_sha256':qv.sha(bp.read_bytes())};rp=self.out/(slug+'-local-transcript.json');rp.write_text(qv.json_text(transcript),'utf-8');qv.record_local_review(run,rid,review['decision'],review['reason'],rp)
        return {'run':run,'rid':rid,'oid':oid,'article':a,'doc':d,'body_path':path,'batch':bp,'manifest':mp,'proof':proof,'capture':capture}
    def call(self,f,apply=True):return fragment.withdraw_proven_ai_sidebars(f['run'],f['batch'],f['manifest'],apply=apply)
    def reject(self,f,regex):
        before=db.one('SELECT count(*) n FROM corpus_record_archive')['n']
        with self.assertRaisesRegex(ValueError,regex):self.call(f)
        self.assertEqual(before,db.one('SELECT count(*) n FROM corpus_record_archive')['n'])
    def test_actual_three_views_archive_editorial_and_parent_preserved(self):
        f=self.fixture(skip_other=True);v=db.one('SELECT * FROM article_versions WHERE article_id=%s',(f['article']['id'],));parent=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['capture']['receipt_id'],));editor=db.one("SELECT id FROM cq_active_observations WHERE document_id=%s AND paragraph_id='p1' LIMIT 1",(f['doc']['id'],));self.assertIsNotNone(editor)
        preview=self.call(f,False);self.assertEqual(preview['eligible_derived_records'],3);r=self.call(f);self.assertEqual(r['new_derived_records_removed'],3);self.assertEqual(r['non_INVALID_reviews_skipped'],1)
        for kind,key,view,keycol in [('OBSERVATION',f['oid'],'observations','id'),('CLAIM',f['rid'],'claims','research_id'),('QUANTITY',f['rid'],'quantities','research_id')]:
            self.assertIsNone(db.one('SELECT * FROM cq_active_'+view+' WHERE '+keycol+'=%s',(key,)));state=cq.quality_state(kind,key);self.assertEqual(state['reason_code'],fragment.SIDEBAR_REASON);archive=db.one('SELECT * FROM corpus_record_archive WHERE decision_id=%s',(state['decision_id'],));self.assertTrue(Path(archive['snapshot_path']).is_file());self.assertIsNotNone(archive['full_row'])
        self.assertEqual(v,db.one('SELECT * FROM article_versions WHERE id=%s',(v['id'],)));self.assertEqual(parent,db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(parent['receipt_id'],)));self.assertIsNotNone(db.one('SELECT * FROM cq_active_observations WHERE id=%s',(editor['id'],)));self.assertEqual(db.one('SELECT expected_count FROM qv_runs WHERE run_id=%s',(f['run'],))['expected_count'],1)
    def test_idempotent_replay(self):
        f=self.fixture();self.call(f);before=db.one('SELECT count(*) n FROM corpus_record_archive')['n'];r=self.call(f);self.assertEqual(r['new_derived_records_removed'],0);self.assertEqual(before,db.one('SELECT count(*) n FROM corpus_record_archive')['n'])
    def test_unpersisted_invalid_rejected(self):self.reject(self.fixture(persist=False),'persisted INVALID')
    def test_wrong_selector_rejected(self):self.reject(self.fixture(lambda p:p.update(selector='#news-content')),'selector')
    def test_forged_selected_html_sha_rejected(self):self.reject(self.fixture(lambda p:p.update(selected_html_sha256='0'*64)),'DOM SHA')
    def test_forged_selected_text_sha_rejected(self):self.reject(self.fixture(lambda p:p.update(selected_text_sha256='0'*64)),'text SHA')
    def test_wrong_dom_quote_offset_rejected(self):self.reject(self.fixture(lambda p:p.update(quote_start_in_selected_text=0)),'DOM quote offset')
    def test_raw_body_path_substitution_rejected(self):self.reject(self.fixture(lambda p:p.update(raw_body_path=str(self.out/'wrong-body.html'))),'body path')
    def test_hidden_generation_label_rejected(self):self.reject(self.fixture(hidden=True),'visible static')
    def test_ai_label_inside_author_main_cannot_remove_body(self):self.reject(self.fixture(overlap=True),'overlaps author')
    def test_duplicate_sidebar_ids_rejected(self):self.reject(self.fixture(duplicate=True),'Unique actual')
    def test_actual_raw_body_tamper_rejected(self):
        f=self.fixture();f['body_path'].write_bytes(f['body_path'].read_bytes()+b' changed');self.reject(f,'SHA|changed|match')
    def test_other_url_actual_read_parent_cannot_substitute(self):
        first=self.fixture();second=self.fixture(lambda p:p.update(source_receipt_id=first['capture']['receipt_id']));self.reject(second,'URL|version')
    def test_later_confirmed_claim_rejected(self):
        f=self.fixture()
        with db.connection() as c:c.execute("UPDATE rq_claims SET verification_status='PRIMARY_DISCLOSURE_CONFIRMED' WHERE research_id=%s",(f['rid'],))
        self.reject(f,'Later confirmed')

if __name__=='__main__':unittest.main()

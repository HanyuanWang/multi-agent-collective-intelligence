"""Strict same-card AI fragment withdrawal in disposable PG; no real fact mocks."""
import copy,json,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from bs4 import BeautifulSoup
from tests import test_quantitative_fragment_quality as base
from tests.test_quantitative_fragment_quality import db,cq,store,qv,quality,fragment,ROOT

class AIReadingCardPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):base.GeneratedFragmentPGTests.setUpClass.__func__(cls)
    @classmethod
    def tearDownClass(cls):base.GeneratedFragmentPGTests.tearDownClass.__func__(cls)
    def setUp(self):base.GeneratedFragmentPGTests.setUp(self)
    def fixture(self,mutate=None,persist=True,navigation=False,nav_text="04"):
        slug=uuid.uuid4().hex;url='https://aicxd.com/ai-hot/daily/2025-07-01?isolated='+slug
        lead='Synthetic editorial lead: this hypothetical test issuer reports annual revenue of 200 million dollars, retained for separate review, without treating its adjacent AI card analysis as proof. '+slug
        target='Synthetic generated analysis: annual revenue of 100 million dollars is an invented isolated test quantity; this is not a real article or financial disclosure.'
        ps=[{'id':'p1','kind':'h4','text':'Synthetic AI card '+slug},{'id':'p2','kind':'p','text':'公众号 Synthetic fixture'}, {'id':'p3','kind':'p','text':lead},{'id':'p4','kind':'p','text':fragment.CARD_LABEL},{'id':'p5','kind':'p','text':'Synthetic AI interpretation; all following figures are test-only.'},{'id':'p6','kind':'li','text':target},{'id':'p7','kind':'p','text':fragment.CARD_FOOTER},{'id':'p8','kind':'p','text':'原文 ↗'},{'id':'p9','kind':'h4','text':'Next separate editorial card '+slug},{'id':'p10','kind':'p','text':'Synthetic next card editorial statement: 300 million dollars remains unrelated and unchanged.'}]
        html='<html><head><title>Isolated synthetic card '+slug+'</title><style>.a-badge[data-v-ab12]::-webkit-details-marker{display:none}</style></head><body><article><div class="art"><h4 class="a-title">'+ps[0]['text']+'</h4><div class="a-meta"><span>公众号</span><span>Synthetic fixture</span></div><p class="a-body">'+lead+'</p><div class="a-foot"><details class="a-read"><summary class="a-badge" data-v-ab12="">AI 解读</summary><div class="an dense a-an"><p class="an-intro">'+ps[4]['text']+'</p><ul class="an-list"><li>'+target+'</li></ul><p class="an-mark">'+fragment.CARD_FOOTER+'</p></div></details><a class="a-link" href="https://original.example.test/'+slug+'">原文 ↗</a></div></div><div><h4>'+ps[8]['text']+'</h4><p>'+ps[9]['text']+'</p></div></article></body></html>'
        if navigation:
            ps[8:8]=[{'id':'p8a','kind':'p','text':nav_text},{'id':'p8b','kind':'h3','text':'Synthetic next section'}]
            html=html.replace('<article><div class="art">','<article><section class="sec"><div class="art">').replace('</a></div></div><div><h4>','</a></div></div></section><section class="sec"><div class="s-head"><span class="s-no">'+nav_text+'</span><h3 class="s-zh">Synthetic next section</h3></div><div><h4>').replace('</article>','</section></article>')
        raw=html.encode();body=ROOT/'runtime/public-responses'/(qv.sha(raw)+'.html');body.write_bytes(raw)
        doc={'url':url,'title':'Synthetic test-only AI card '+slug,'publisher':'Synthetic fixture','source_kind':'official','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','collected_at':'2025-07-01T00:00:00+00:00','paragraphs':ps,'markdown':'\n\n'.join(p['text'] for p in ps),'metadata':{'provider':'public_url','http_status':200,'content_type':'text/html; charset=utf-8','content_storage_allowed':True,'public_response_path':str(body),'response_sha256':qv.sha(raw),'public_response_archive_scope':'public_html_without_session_credentials; not_fulltext_success'}}
        article=db.save_article(doc)
        with db.connection() as c:document=store.index_item(store._article_input(article,{'text_complete':True,'quality_level':3}),c)
        # Explicit editorial controls avoid relying on the language heuristics
        # of the extractor to manufacture an unrelated observation for this test.
        for paragraph,raw_value in [(ps[2],'200 million'),(next(p for p in ps if p['id']=='p10'),'300 million')]:
            editorial_id=uuid.uuid4().hex
            with db.connection() as c:c.execute("INSERT INTO research_observations(id,document_id,field,quote,paragraph_id,assertion_kind,data) VALUES(%s,%s,'quantitative_data',%s,%s,'REPORTED_FACT',%s)",(editorial_id,document['id'],paragraph['text'],paragraph['id'],db.Jsonb({'raw_value':raw_value,'method':'synthetic-editorial-retention-control'})))
            quality.ensure_claim(editorial_id)
        oid=uuid.uuid4().hex
        with db.connection() as c:c.execute("INSERT INTO research_observations(id,document_id,field,quote,paragraph_id,assertion_kind,data) VALUES(%s,%s,'quantitative_data',%s,'p6','REPORTED_FACT',%s)",(oid,document['id'],target,db.Jsonb({'raw_value':'100 million','method':'synthetic-isolated-test'})))
        rid=quality.ensure_claim(oid);claim=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,));quant=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,));snap={**claim,'value':quant['value'],'article_version':article['version']};run='synthetic-ai-card-'+slug
        with db.connection() as c:
            c.execute('INSERT INTO qv_runs(run_id,cohort_sha256,cohort_path,expected_count) VALUES(%s,%s,%s,1)',(run,qv.sha(rid),str(self.out)))
            c.execute("INSERT INTO qv_items(run_id,research_id,ordinal,original_status,priority,body_complete,source_url,source_snapshot) VALUES(%s,%s,1,'UNVERIFIED','P0',true,%s,%s)",(run,rid,url,db.Jsonb(json.loads(qv.json_text(snap)))))
            c.execute("INSERT INTO rq_verification_backlog(id,research_id,priority,reason) VALUES(%s,%s,'P0','Synthetic isolated AI card test')",(uuid.uuid4().hex,rid))
        task=qv.claim_task(run,qv.ensure_source_task(run,url,[rid],role='PRIMARY_VERIFICATION')['task_id']);capture=qv.capture_archive(task,article['id'],article['version']);self.assertEqual(capture['state'],'READ')
        version=db.one('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(article['id'],article['version']))
        with db.connection() as c:proof=fragment.build_ai_reading_card_proof(c,snap,version,capture['receipt_id'])
        if mutate:mutate(proof)
        review={'run_id':run,'research_id':rid,'decision':'INVALID_COMPOUND_EXTRACTION','reason':'Synthetic test complete same-card boundary proves only the analysis fragment generated, retaining the editorial lead and all external original sources.','original_value':snap['value'],'corrected_value':None,'original_evidence':target,'full_context':target,'evidence_location':snap['evidence_location'],'generated_ai_reading_card_proof':proof}
        bp=self.out/(slug+'-card-reviews.json');bp.write_text(qv.json_text({'run_id':run,'reviews':[review]}),'utf-8');mp=self.out/(slug+'-card-proofs.json');mp.write_text(qv.json_text({'run_id':run,'proofs':[proof]}),'utf-8')
        if persist:qv.record_local_reviews(bp)
        return {'run':run,'rid':rid,'oid':oid,'article':article,'doc':document,'body':body,'html':html,'snapshot':snap,'version':version,'capture':capture,'batch':bp,'manifest':mp,'proof':proof,'paragraphs':ps}
    def call(self,f,apply=True):return fragment.withdraw_proven_ai_reading_cards(f['run'],f['batch'],f['manifest'],apply=apply)
    def reject(self,f,regex):
        n=db.one('SELECT count(*) n FROM corpus_record_archive')['n']
        with self.assertRaisesRegex(ValueError,regex):self.call(f)
        self.assertEqual(n,db.one('SELECT count(*) n FROM corpus_record_archive')['n'])
    def test_real_archive_three_views_and_editorial_source_history_retained(self):
        f=self.fixture();before=db.one('SELECT * FROM article_versions WHERE article_id=%s',(f['article']['id'],));parent=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['capture']['receipt_id'],));lead=db.one("SELECT id FROM cq_active_observations WHERE document_id=%s AND paragraph_id='p3' LIMIT 1",(f['doc']['id'],));nxt=db.one("SELECT id FROM cq_active_observations WHERE document_id=%s AND paragraph_id='p10' LIMIT 1",(f['doc']['id'],));self.assertIsNotNone(lead);self.assertIsNotNone(nxt)
        self.assertEqual(self.call(f,False)['eligible_derived_records'],3);self.assertEqual(self.call(f)['new_derived_records_removed'],3)
        for kind,view,key,value in [('OBSERVATION','observations','id',f['oid']),('CLAIM','claims','research_id',f['rid']),('QUANTITY','quantities','research_id',f['rid'])]:
            self.assertIsNone(db.one('SELECT * FROM cq_active_'+view+' WHERE '+key+'=%s',(value,)));state=cq.quality_state(kind,value);self.assertEqual(state['reason_code'],fragment.CARD_REASON);archive=db.one('SELECT * FROM corpus_record_archive WHERE decision_id=%s',(state['decision_id'],));self.assertTrue(Path(archive['snapshot_path']).is_file());self.assertTrue(archive['full_row']);self.assertTrue(any(json.loads(x)['record_id']==value for x in Path(archive['snapshot_path']).read_text('utf-8').splitlines()))
        self.assertEqual(before,db.one('SELECT * FROM article_versions WHERE id=%s',(before['id'],)));self.assertEqual(parent,db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(parent['receipt_id'],)));self.assertIsNotNone(db.one('SELECT * FROM cq_active_observations WHERE id=%s',(lead['id'],)));self.assertIsNotNone(db.one('SELECT * FROM cq_active_observations WHERE id=%s',(nxt['id'],)));self.assertEqual(db.one('SELECT expected_count FROM qv_runs WHERE run_id=%s',(f['run'],))['expected_count'],1);self.assertEqual(db.one('SELECT status FROM rq_verification_backlog WHERE research_id=%s',(f['rid'],))['status'],'REMOVED_LOW_QUALITY')
    def test_idempotent_archive_replay(self):
        f=self.fixture();self.call(f);n=db.one('SELECT count(*) n FROM corpus_record_archive')['n'];self.assertEqual(self.call(f)['new_derived_records_removed'],0);self.assertEqual(n,db.one('SELECT count(*) n FROM corpus_record_archive')['n'])
    def test_unpersisted_review_rejected(self):self.reject(self.fixture(persist=False),'persisted INVALID')
    def test_boundary_omission_rejected(self):self.reject(self.fixture(lambda p:p['card_paragraphs'].pop()),'proof mismatch')
    def test_wrong_next_card_boundary_rejected(self):self.reject(self.fixture(lambda p:p['next_boundary_paragraph'].update(text='forged boundary')),'proof mismatch')
    def test_raw_html_sha_forgery_rejected(self):self.reject(self.fixture(lambda p:p.update(card_html_sha256='0'*64)),'proof mismatch')
    def test_raw_quote_offset_forgery_rejected(self):self.reject(self.fixture(lambda p:p.update(quote_start_in_card_text=0)),'proof mismatch')
    def test_parent_other_url_cannot_be_substituted(self):
        a=self.fixture();self.reject(self.fixture(lambda p:p.update(source_receipt_id=a['capture']['receipt_id'])),'URL|version')
    def test_raw_bytes_tamper_rejected(self):
        f=self.fixture();f['body'].write_bytes(f['body'].read_bytes()+b' changed');self.reject(f,'SHA|changed|mismatch')
    def test_frozen_version_tamper_rejected(self):
        f=self.fixture();v=copy.deepcopy(f['version']['document']);v['paragraphs'][5]['text']+=' changed'
        with db.connection() as c:c.execute('UPDATE article_versions SET document=%s WHERE article_id=%s',(db.Jsonb(v),f['article']['id']))
        self.reject(f,'SHA|mismatch|immutable proof changed')
    def test_local_transcript_tamper_rejected(self):
        f=self.fixture();p=Path(db.one('SELECT review_path FROM qv_local_reviews WHERE run_id=%s',(f['run'],))['review_path']);p.write_bytes(p.read_bytes()+b' ');self.reject(f,'transcript SHA')
    def test_later_confirmed_claim_rejected(self):
        f=self.fixture()
        with db.connection() as c:c.execute("UPDATE rq_claims SET verification_status='PRIMARY_DISCLOSURE_CONFIRMED' WHERE research_id=%s",(f['rid'],))
        self.reject(f,'Later confirmed')
    def test_later_primary_case_rejected_even_if_claim_not_promoted(self):
        f=self.fixture();iid=uuid.uuid4().hex
        with db.connection() as c:
            c.execute("INSERT INTO rq_imports(id,packet_hash,source_path,case_count,receipt) VALUES(%s,%s,%s,1,'{}')",(iid,uuid.uuid4().hex,str(self.out)))
            c.execute("INSERT INTO rq_cases(id,research_id,import_id,cohort,outcome,conclusion,comparison,evidence_count,packet_case,created_at) VALUES(%s,%s,%s,'commercialization','PRIMARY_DISCLOSURE_CONFIRMED','Synthetic later confirmation','{}',0,'{}',clock_timestamp())",(uuid.uuid4().hex,f['rid'],iid))
        self.reject(f,'Later PRIMARY')
    def test_preserved_lead_before_AI_label_is_ineligible(self):
        f=self.fixture();s=copy.deepcopy(f['snapshot']);text=f['paragraphs'][2]['text'];s['original_evidence']=text;s['evidence_location'].update(paragraph_id='p3',character_start=0,character_end=len(text),paragraph_sha256=qv.sha(text),quote_sha256=qv.sha(text))
        with db.connection() as c:
            with self.assertRaisesRegex(ValueError,'outside explicit AI analysis'):fragment.build_ai_reading_card_proof(c,s,f['version'],f['capture']['receipt_id'])
    def test_same_card_footer_missing_or_wrong_identity_cannot_be_inferred(self):
        f=self.fixture();soup=BeautifulSoup(f['html'].replace(fragment.CARD_FOOTER,'Other unrelated note'),'html.parser')
        with self.assertRaisesRegex(ValueError,'explicit AI label/footer'):fragment._card_dom_paragraphs(soup,f['paragraphs'][0]['text'])
    def test_hidden_label_and_cross_card_marker_rejected(self):
        f=self.fixture();soup=BeautifulSoup(f['html'],'html.parser');soup.select_one('summary').attrs['hidden']=''
        with self.assertRaisesRegex(ValueError,'hidden/fake'):fragment._card_dom_paragraphs(soup,f['paragraphs'][0]['text'])
        soup=BeautifulSoup(f['html'],'html.parser');mark=soup.select_one('.an-mark');mark.extract();soup.article.append(mark)
        with self.assertRaisesRegex(ValueError,'unique exact DOM'):fragment._card_dom_paragraphs(soup,f['paragraphs'][0]['text'])
    def test_unknown_hidden_pseudo_fails_closed_while_disclosure_arrow_is_allowed(self):
        f=self.fixture();soup=BeautifulSoup(f['html'].replace('::-webkit-details-marker','::unknown-content'),'html.parser')
        with self.assertRaisesRegex(ValueError,'Unsupported AI-card CSS'):fragment._card_dom_paragraphs(soup,f['paragraphs'][0]['text'])
    def test_exact_next_section_number_and_h3_preserved_outside_AI_card(self):
        f=self.fixture(navigation=True);p=f['proof'];self.assertEqual(p['inter_card_navigation']['paragraphs'][0]['text'],'04');self.assertEqual(p['full_h4_to_next_heading_paragraphs'][-1]['id'],'p8a');self.assertNotIn('p8a',p['card_paragraph_ids']);self.assertEqual(p['next_boundary_paragraph']['id'],'p8b');self.assertEqual(self.call(f)['new_derived_records_removed'],3);self.assertEqual(f['version'],db.one('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(f['article']['id'],f['article']['version'])))
    def test_unknown_between_card_paragraph_fails_closed(self):
        # Ingestion has its own legitimate quality archives; measure only this
        # withdrawal rule, not archives created while constructing the fixture.
        n=db.one('SELECT count(*) n FROM corpus_record_state WHERE reason_code=%s',(fragment.CARD_REASON,))['n']
        with self.assertRaisesRegex(ValueError,'unknown between-card'):self.fixture(navigation=True,nav_text='Unknown editorial paragraph must not be discarded')
        self.assertEqual(n,db.one('SELECT count(*) n FROM corpus_record_state WHERE reason_code=%s',(fragment.CARD_REASON,))['n'])
    def test_external_real_source_remains_active(self):
        f=self.fixture();sid=uuid.uuid4().hex
        with db.connection() as c:c.execute("INSERT INTO rq_sources(id,url,title,publisher,source_type,method,access_status,raw_path,raw_sha256,text_sha256,source_text) VALUES(%s,%s,'Synthetic original source','Synthetic issuer','official_financial','web_tool','READ',%s,%s,%s,%s)",(sid,'https://original.example.test/'+sid,str(self.out),qv.sha('raw'),qv.sha('text'),'Synthetic retained original disclosure fixture.'))
        row=db.one('SELECT * FROM rq_sources WHERE id=%s',(sid,));cq.review_supplement([{'record_type':'EXTERNAL_SOURCE','record_id':sid,'row':row,'table':'rq_sources'}],lambda r:cq.verdict('ACTIVE','SYNTHETIC_TEST_ONLY','Retention regression only.'),'test-only','synthetic-card-source-'+uuid.uuid4().hex);self.call(f);self.assertEqual(row,db.one('SELECT * FROM cq_active_sources WHERE id=%s',(sid,)))

if __name__=='__main__':unittest.main()

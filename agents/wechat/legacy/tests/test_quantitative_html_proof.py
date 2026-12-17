"""Static HTML body provenance regression; synthetic PG data only in isolated schemas."""
import copy,json,sys,unittest,uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_channels as channels
import wi_industry_store as store
import wi_research_quality as quality
import wi_quantitative_transport as native
import wi_quantitative_html_proof as html

class HtmlBodyParserTests(unittest.TestCase):
 def parse(self,fragment,url='https://synthetic.example.test/story/one'):
  return html.parse_html_body(('<html><head><title>Isolated body</title></head><body>'+fragment+'</body></html>').encode(),url)
 def test_bare_direct_text_is_not_dropped_when_paragraphs_exist(self):
  d=self.parse('<article><p>Before</p>Real round of 110 million.<p>After</p></article>');self.assertEqual([s['text'] for s in d['segments']],['Before','Real round of 110 million.','After']);self.assertIn('/text()[1]',d['segments'][1]['nodes'][0]['dom_path'])
 def test_literal_inline_adjacency_and_whitespace_are_preserved(self):
  d=self.parse('<article><p>AI<b>Agent</b> revenue \n  <strong>100</strong> million.</p></article>');self.assertEqual(d['text'],'AIAgent revenue 100 million.\n');self.assertEqual(''.join(n['normalized_text'] for n in d['segments'][0]['nodes']),d['segments'][0]['text'])
 def test_all_locations_slice_exact_original_normalized_text(self):
  d=self.parse('<article><p>First <b>100</b> million.</p>Next 200.<div>Third<br/>Fourth</div></article>')
  for s in d['segments']:
   self.assertEqual(d['text'][s['text_start']:s['text_end']],s['text'])
   for n in s['nodes']:self.assertEqual(d['text'][n['text_start']:n['text_end']],n['normalized_text'])
  self.assertEqual([s['text'] for s in d['segments']],['First 100 million.','Next 200.','Third','Fourth'])
 def test_script_comment_template_nav_and_form_values_excluded(self):
  d=self.parse('<article><p>Real 100.</p><!-- 999 --><script>888</script><style>.x{color:red}</style><template>777</template><nav>666</nav><div class="nav__abc">555</div><form>444</form><footer>333</footer></article>');self.assertEqual(d['text'],'Real 100.\n')
 def test_hidden_inert_aria_inline_and_embedded_css_excluded(self):
  d=self.parse('<style>.conceal{display:none}.transparent{opacity:0}</style><article><p>Public 100.</p><p hidden>999</p><p inert>888</p><p aria-hidden="true">777</p><p style="visibility:hidden">666</p><p class="conceal">555</p><p class="transparent">444</p><p class="sr-only">333</p></article>');self.assertEqual(d['text'],'Public 100.\n')
 def test_closed_details_only_summary_and_closed_dialog_omitted(self):
  d=self.parse('<article><p>Public</p><details><summary>Visible summary</summary><p>Locked details</p></details><details open><summary>Open summary</summary><p>Open text</p></details><dialog>Hidden dialog</dialog></article>');self.assertIn('Visible summary',d['text']);self.assertNotIn('Locked details',d['text']);self.assertIn('Open text',d['text']);self.assertNotIn('Hidden dialog',d['text'])
 def test_multiple_article_roots_rejected_instead_of_longest(self):
  with self.assertRaisesRegex(ValueError,'multiple'):self.parse('<article><p>One</p></article><article><p>Two much longer</p></article>')
 def test_nested_articlebody_is_selected_without_chrome(self):
  d=self.parse('<main><nav>999</nav><article><div itemprop="articleBody"><p>Real 100</p>Real 200</div></article></main>');self.assertEqual(d['body_selector'],'[itemprop="articleBody"]');self.assertNotIn('999',d['text']);self.assertIn('Real 200',d['text'])
 def test_no_generic_whole_body_or_script_state_fallback(self):
  for fragment in ['<p>Only unlocated metadata</p>','<script>{"articleBody":"Fake 100"}</script>','<article hidden><p>Hidden 100</p></article>']:
   with self.assertRaises(ValueError):self.parse(fragment)
 def test_challenge_and_truncated_page_rejected_even_http200_layout(self):
  for phrase in ['verify you are human','请完成验证','登录后阅读全文','付费后阅读全文','正文加载中','展开剩余全文']:
   with self.subTest(phrase=phrase),self.assertRaisesRegex(ValueError,'challenge|truncated|authorization'):self.parse('<article><p>'+phrase+'</p><p>'+('Real-looking text. '*50)+'</p></article>')
 def test_long_teaser_plus_paywall_dom_is_still_rejected(self):
  with self.assertRaisesRegex(ValueError,'authorization|payment'):self.parse('<article><p>'+('Public teaser '*100)+'</p><div class="paywall">Subscribe</div></article>')
 def test_challenge_form_never_hidden_by_chrome_exclusion(self):
  with self.assertRaisesRegex(ValueError,'challenge'):self.parse('<article><p>'+('Real-looking teaser '*100)+'</p><form action="/captcha"><input/></form></article>')
 def test_structured_paid_permission_rejected(self):
  for metadata in ['<script type="application/ld+json">{"@type":"NewsArticle","isAccessibleForFree":false}</script>','<meta itemprop="isAccessibleForFree" content="false">','<span data-paywall="true"></span>']:
   with self.assertRaisesRegex(ValueError,'paid|authorization|payment'):self.parse(metadata+'<article><p>Publicly returned but payment required 100</p></article>')
 def test_directory_and_collection_never_whole_articles(self):
  with self.assertRaisesRegex(ValueError,'Directory'):self.parse('<main><p>List</p></main>','https://synthetic.example.test/newsroom/')
  with self.assertRaisesRegex(ValueError,'Collection'):self.parse('<script type="application/ld+json">{"@type":"CollectionPage"}</script><main><p>List</p></main>')
 def test_narrow_paper_direct_text_layout(self):
  d=self.parse('<main><p>Chrome</p><div class="cententWrap__Fixture"><p>Paragraph</p>Anysphere 900 million.<p></p>Nexthop 110 million.</div></main>','https://www.thepaper.cn/newsDetail_forward_12345');self.assertNotIn('Chrome',d['text']);self.assertIn('Anysphere',d['text']);self.assertIn('Nexthop',d['text'])
 def test_identical_bytes_reparse_deterministic_and_cache_not_mutable(self):
  d=self.parse('<article><p>Real 100</p></article>');d['segments'][0]['text']='corrupted caller';other=self.parse('<article><p>Real 100</p></article>');self.assertEqual(other['segments'][0]['text'],'Real 100')
 def test_complete_bound_no_truncation(self):
  with patch.object(html,'MAX_BYTES',10),self.assertRaisesRegex(ValueError,'never truncate'):self.parse('<article><p>Too long</p></article>')
  with patch.object(html,'MAX_NODES',3),self.assertRaisesRegex(ValueError,'never truncate'):self.parse('<article><p>Node limit</p></article>')

class HtmlBodyProofPGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate();channels.ensure_channels();cls.out=ROOT/'acceptance/quantitative-all-5138-20261106/tests'/cls.schema;cls.out.mkdir(parents=True)
 @classmethod
 def tearDownClass(cls):
  from psycopg import sql
  with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
  db.SCHEMA=cls.previous
 def fixture(self,archive=False):
  slug=uuid.uuid4().hex;url='https://synthetic.example.test/story/'+slug;text='Synthetic Company '+slug+' reported AI revenue of 100 million dollars in 2025 on a consolidated financial basis.'
  body=('<html><head><title>Isolated body proof</title></head><body><article><p>'+text+'</p>Recovered direct public funding of 110 million.<p>After direct text.</p><p hidden>Hidden amount 999</p><nav>Navigation amount 888</nav></article></body></html>').encode();path=ROOT/'runtime/public-responses'/(native.sha(body)+'.html');native._write_new(path,body)
  doc={'url':url,'title':'Synthetic isolated AI body source','publisher':'Isolated Fixture','source_kind':'official','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','collected_at':'2025-07-01T00:00:00+00:00','paragraphs':[{'id':'p1','text':text}],'markdown':text,'metadata':{'provider':'public_url','http_status':200,'content_type':'text/html; charset=utf-8','content_storage_allowed':True,'public_response_path':str(path),'response_sha256':native.sha(body),'public_response_archive_scope':'public_html_without_session_credentials; not_fulltext_success'}}
  a=db.save_article(doc)
  with db.connection() as c:d=store.index_item(store._article_input(a,{'text_complete':True,'quality_level':3}),c)
  obs=db.one("SELECT * FROM research_observations WHERE document_id=%s AND data ? 'raw_value' ORDER BY id LIMIT 1",(d['id'],));rid=quality.ensure_claim(obs['id']);claim=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,));n=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,));snap={**claim,'value':n['value'],'article_version':a['version']};run='synthetic-html-'+slug;f=self.out/(slug+'.json');native._write_new(f,native.json_text({'cohort_id':run,'total':1,'ids_sha256':native.sha(rid),'items':[snap]}).encode());native.seed_cohort(f);task=native.claim_task(run)
  if archive:r=native.capture_archive(task,a['id'],a['version'])
  else:
   def fetch(url,*,admission_check=None,**kwargs):
    admission_check(url);return {'url':url,'body':body,'text':body.decode(),'content_type':'text/html; charset=utf-8','status_code':200,'headers':{'content-type':'text/html'},'transport_kind':'validated_public_http'}
   with patch.object(native.acquisition,'fetch_public',fetch):r=native.capture_http(task)
  self.assertEqual(r['state'],'READ');result=html.create_html_proof(r['receipt_id']);s=html.source_for_packet(result['proof_id'],'official_financial','Isolated publisher');e=html.html_evidence(s,1,relation='SUPPORTS',reason='Synthetic direct original text and DOM location test')
  return {'result':result,'s':s,'e':e,'receipt':r['receipt_id'],'run':run,'article_id':a['id']}
 def test_real_parent_binding_and_recovered_direct_node(self):
  f=self.fixture();p=html.validate_html_source(f['s'],f['e']);self.assertTrue(p['quote_location_validated']);self.assertIn('Recovered direct',f['e']['quote']);self.assertNotIn('Hidden amount',f['s']['text']);self.assertFalse(p['fact_verified']);self.assertFalse(p['full_article_verified'])
 def test_zero_network_no_quota_or_old_record_mutation(self):
  f=self.fixture();before=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['receipt'],));task=db.one('SELECT * FROM qv_source_tasks WHERE task_id=%s',(before['task_id'],));article=db.one('SELECT * FROM articles WHERE id=%s',(f['article_id'],));events=db.one('SELECT count(*) n FROM channel_events')['n'];paths={p:Path(before[p]).read_bytes() for p in ['body_path','envelope_path']}
  with patch.object(native.acquisition,'fetch_public',side_effect=AssertionError('No HTTP allowed')),patch.object(native.channels,'consume_request',side_effect=AssertionError('No quota allowed')):
   p=html.validate_html_source(f['s'],f['e']);r=html.create_html_proof(f['receipt'])
  self.assertEqual(p['network_requests'],0);self.assertTrue(r['idempotent_replay']);self.assertEqual(before,db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['receipt'],)));self.assertEqual(task,db.one('SELECT * FROM qv_source_tasks WHERE task_id=%s',(before['task_id'],)));self.assertEqual(article,db.one('SELECT * FROM articles WHERE id=%s',(f['article_id'],)));self.assertEqual(events,db.one('SELECT count(*) n FROM channel_events')['n'])
  for p,raw in paths.items():self.assertEqual(raw,Path(before[p]).read_bytes())
 def test_archive_preserves_actual_date_and_mode(self):
  f=self.fixture(True);p=html.validate_html_source(f['s'],f['e']);self.assertIn('2025-07-01',f['s']['fetched_at']);self.assertEqual(p['parent_capture_mode'],'IMMUTABLE_PUBLIC_ARCHIVE')
 def test_wrong_url_parent_method_time_and_whole_article_flag_rejected(self):
  f=self.fixture()
  for changed in [{'url':'https://other.example.test/story/'},{'parent_receipt_id':'wrong'},{'method':'runtime_http'},{'capture_mode':'NEW_HTTP'},{'request_sent':True},{'network_requests':1},{'fetched_at':'2026-11-06T00:00:00+00:00'},{'full_article_verified':True}]:
   with self.subTest(changed=changed),self.assertRaises(ValueError):html.validate_html_source({**f['s'],**changed},f['e'])
 def test_empty_locator_cannot_become_entire_document_quote(self):
  f=self.fixture()
  for e in [{'quote':f['s']['text']},{'quote':f['e']['quote'],'location':{}},{'quote':'invented 999','location':f['e']['location']}]:
   with self.assertRaises(ValueError):html.validate_html_source(f['s'],e)
  p=html.validate_html_document(f['s']);self.assertFalse(p['quote_location_validated']);self.assertFalse(p['fact_verified'])
 def test_dom_path_character_bounds_node_sha_and_segment_binding_rejected(self):
  f=self.fixture();changes=[('segment_index',0),('segment_id','s0'),('block_dom_path','/fake'),('text_start',f['e']['location']['text_start']+1),('text_end',f['e']['location']['text_end']+1),('segment_text_sha256','0'*64),('html_proof_id','wrong'),('selected_body_html_sha256','0'*64),('document_text_sha256','0'*64)]
  for k,v in changes:
   e=copy.deepcopy(f['e']);e['location'][k]=v
   with self.subTest(field=k),self.assertRaises(ValueError):html.validate_html_source(f['s'],e)
  for k,v in [('dom_path','/fake/text()[1]'),('raw_node_sha256','0'*64),('node_text_start',0)]:
   e=copy.deepcopy(f['e']);e['location']['dom_ranges'][0][k]=v
   with self.subTest(nodefield=k),self.assertRaises(ValueError):html.validate_html_source(f['s'],e)
 def test_persisted_source_without_private_metadata_still_db_bound(self):
  f=self.fixture();s={k:v for k,v in f['s'].items() if k not in ['html_proof_id','parent_receipt_id','capture_mode','request_sent','network_requests','full_article_verified']};self.assertTrue(html.validate_html_source(s,f['e'])['quote_location_validated']);s['html_proof_id']='fabricated'
  with self.assertRaisesRegex(ValueError,'app-owned'):html.validate_html_source(s,f['e'])
 def test_missing_and_failed_parent_rejected(self):
  with self.assertRaisesRegex(ValueError,'READ/200'):html.create_html_proof('does-not-exist')
  f=self.fixture()
  with db.connection() as c:c.execute("UPDATE qv_http_receipts SET state='READ_FAILED' WHERE receipt_id=%s",(f['receipt'],))
  with self.assertRaisesRegex(ValueError,'READ/200'):html.validate_html_source(f['s'],f['e'])
 def test_wrong_parent_run_task_url_and_status_rejected(self):
  f=self.fixture();old=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(f['receipt'],))
  with db.connection() as c:c.execute("UPDATE qv_http_receipts SET state='READ_FAILED',http_status=403 WHERE receipt_id=%s",(f['receipt'],))
  with self.assertRaisesRegex(ValueError,'READ/200'):html.validate_html_source(f['s'],f['e'])
  with db.connection() as c:c.execute("UPDATE qv_http_receipts SET state='READ',http_status=200, requested_url=%s WHERE receipt_id=%s",('https://wrong.example.test/',f['receipt']))
  with self.assertRaisesRegex(ValueError,'URL/run'):html.validate_html_source(f['s'],f['e'])
 def test_source_text_and_title_substitution_rejected(self):
  f=self.fixture()
  for changed in [{'text':f['s']['text'].replace('110','999')},{'title':'Invented publication'}]:
   with self.assertRaisesRegex(ValueError,'substitution'):html.validate_html_source({**f['s'],**changed},f['e'])
 def test_native_body_tampering_rejected(self):
  f=self.fixture();r=db.one('SELECT body_path FROM qv_http_receipts WHERE receipt_id=%s',(f['receipt'],));p=Path(r['body_path']);old=p.read_bytes()
  try:
   p.write_bytes(old.replace(b'110',b'999'))
   with self.assertRaisesRegex(ValueError,'SHA'):html.validate_html_source(f['s'],f['e'])
  finally:p.write_bytes(old)
 def test_envelope_tampering_rejected(self):
  f=self.fixture();p=Path(f['s']['raw_path']);old=p.read_bytes()
  try:
   p.write_bytes(old+b'changed')
   with self.assertRaisesRegex(ValueError,'SHA'):html.validate_html_source(f['s'],f['e'])
  finally:p.write_bytes(old)
 def test_recompute_rejects_self_consistent_forged_derived_document(self):
  f=self.fixture();p=Path(f['s']['raw_path']);old=p.read_bytes();envelope=json.loads(old);envelope['document']['segments'][1]['text']='Forged 999';raw=native.json_text(envelope).encode();p.write_bytes(raw)
  try:
   with db.connection() as c:c.execute('UPDATE qv_html_body_proofs SET envelope_sha256=%s WHERE proof_id=%s',(native.sha(raw),f['result']['proof_id']))
   with self.assertRaisesRegex(ValueError,'recomputed'):html.validate_html_source({**f['s'],'raw_sha256':native.sha(raw)},f['e'])
  finally:p.write_bytes(old)
 def test_substring_has_specific_node_and_character_range(self):
  f=self.fixture();e=html.html_evidence(f['s'],1,quote='110 million',reason='Precise substring not invented');p=html.validate_html_source(f['s'],e);self.assertEqual(f['s']['text'][p['text_start']:p['text_end']],'110 million')
  with self.assertRaises(ValueError):html.html_evidence(f['s'],1,quote='999',reason='Absent')
  with self.assertRaises(ValueError):html.html_evidence(f['s'],True,reason='Bool is not an index')
 def test_parent_db_sha_cannot_relabel_other_body(self):
  f=self.fixture()
  with db.connection() as c:c.execute('UPDATE qv_html_body_proofs SET parent_body_sha256=%s WHERE proof_id=%s',('0'*64,f['result']['proof_id']))
  with self.assertRaisesRegex(ValueError,'binding'):html.validate_html_source(f['s'],f['e'])
if __name__=='__main__':unittest.main()
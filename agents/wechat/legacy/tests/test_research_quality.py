"""Isolated PostgreSQL guards for field-level source verification, never production fixtures."""
import json,hashlib,sys,unittest,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_industry_store as store
import wi_research_quality as quality

class ResearchQualityPGTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate()
  cls.out=ROOT/'acceptance'/'research-evidence-20261105'/'tests'/cls.schema;cls.out.mkdir(parents=True)
 @classmethod
 def tearDownClass(cls):
  from psycopg import sql
  with db.connection() as c:c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
  db.SCHEMA=cls.previous
 def fixture(self,body=True,forecast=False):
  slug=uuid.uuid4().hex;quote=('机构预测2025年全球AI市场规模达到100亿美元。' if forecast else '公司2025年营业收入为100亿元人民币，统计口径为合并财务报表。')
  doc={'url':'https://synthetic.example.test/'+slug,'title':'Synthetic AI技术研究与商业化数据','publisher':'Synthetic Test Publisher','source_kind':'official','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','paragraphs':[{'id':'p1','text':quote}],'markdown':quote+slug}
  a=db.save_article(doc);item=store._article_input(a,{'text_complete':body,'quality_level':3})
  with db.connection() as c:d=store.index_item(item,c)
  obs=db.one("SELECT * FROM research_observations WHERE document_id=%s AND data ? 'raw_value' LIMIT 1",(d['id'],))
  return a,d,obs
 def packet(self,obs,outcome='PRIMARY_DISCLOSURE_CONFIRMED',text=None,relation='SUPPORTS'):
  text=text or obs['quote'];raw=self.out/(uuid.uuid4().hex+'.json');url='https://primary.example.test/'+uuid.uuid4().hex;opened='Synthetic fixture ('+url+')\n【synthetic-isolated-test】 Source: open({}); Total lines: 1\nL0: '+text;raw.write_text(json.dumps({'synthetic_test_fixture':True,'content':opened},ensure_ascii=False),'utf-8')
  source={'url':url,'source_type':'official_financial','method':'web_tool','http_status':None,'access_status':'READ','tool_reference':'synthetic-isolated-test','raw_path':str(raw),'raw_sha256':hashlib.sha256(raw.read_bytes()).hexdigest(),'text':text}
  case={'observation_id':obs['id'],'cohort':'commercialization','outcome':outcome,'conclusion':'Synthetic exact field-level comparison','comparison':{'scope_compatible':True,'reason':'same explicit reporting period and audited entity'},'external_evidence':[{'source':source,'quote':text,'location':'paragraph1','relation':relation,'independence_group':'synthetic-fixture','reason':'Synthetic exact matching original disclosure'}]}
  packet={'schema_version':quality.VERSION,'cases':[case]};path=self.out/(uuid.uuid4().hex+'-packet.json');path.write_text(json.dumps(packet,ensure_ascii=False),'utf-8');return path,packet
 def write(self,path,p):path.write_text(json.dumps(p,ensure_ascii=False),'utf-8')
 def test_exact_source_chain_and_idempotence(self):
  a,d,o=self.fixture();before=db.one('SELECT * FROM articles WHERE id=%s',(a['id'],));rid=quality.ensure_claim(o['id']);row=quality.claim_detail(rid)
  self.assertEqual(row['article_id'],a['id']);self.assertEqual(row['original_evidence'],o['quote']);self.assertEqual(row['evidence_location']['paragraph_id'],o['paragraph_id']);self.assertEqual(row['verification_status'],'UNVERIFIED')
  quality.ensure_claim(o['id']);self.assertEqual(db.one('SELECT count(*) n FROM rq_claims WHERE observation_id=%s',(o['id'],))['n'],1);self.assertEqual(db.one('SELECT * FROM articles WHERE id=%s',(a['id'],)),before)
 def test_metadata_has_no_claims(self):
  a,d,o=self.fixture(body=False);self.assertIsNone(o)
  with self.assertRaises(LookupError):quality.ensure_claim('nonexistent-metadata-observation')
 def test_raw_sha_tamper_rolls_back(self):
  a,d,o=self.fixture();p,v=self.packet(o);v['cases'][0]['external_evidence'][0]['source']['raw_sha256']='0'*64;self.write(p,v)
  with self.assertRaisesRegex(ValueError,'SHA256'):quality.import_packet(p)
  self.assertIsNone(db.one('SELECT * FROM rq_claims WHERE observation_id=%s',(o['id'],)))
 def test_quote_not_in_original_source_rejected(self):
  a,d,o=self.fixture();p,v=self.packet(o);v['cases'][0]['external_evidence'][0]['quote']='Fabricated absent quote';self.write(p,v)
  with self.assertRaisesRegex(ValueError,'quote'):quality.import_packet(p)
 def test_source_text_not_in_raw_rejected(self):
  a,d,o=self.fixture();p,v=self.packet(o);v['cases'][0]['external_evidence'][0]['source']['text']='Fabricated source text';self.write(p,v)
  with self.assertRaisesRegex(ValueError,'raw response'):quality.import_packet(p)
 def test_search_snippet_is_not_opened_body(self):
  a,d,o=self.fixture();p,v=self.packet(o);src=v['cases'][0]['external_evidence'][0]['source'];rp=Path(src['raw_path']);rp.write_text(json.dumps({'content':'Synthetic search ('+src['url']+')\n【synthetic-isolated-test】 Source: search_query({})\n'+src['text']},ensure_ascii=False),'utf-8');src['raw_sha256']=hashlib.sha256(rp.read_bytes()).hexdigest();self.write(p,v)
  with self.assertRaisesRegex(ValueError,'open/click/find'):quality.import_packet(p)
 def test_open_reference_bound_to_wrong_url_rejected(self):
  a,d,o=self.fixture();p,v=self.packet(o);v['cases'][0]['external_evidence'][0]['source']['url']='https://wrong.example.test/elsewhere';self.write(p,v)
  with self.assertRaisesRegex(ValueError,'bound'):quality.import_packet(p)
 def test_tool_error_is_not_read_success(self):
  a,d,o=self.fixture();p,v=self.packet(o);src=v['cases'][0]['external_evidence'][0]['source'];rp=Path(src['raw_path']);body=json.loads(rp.read_text('utf-8'));body['isError']=True;rp.write_text(json.dumps(body,ensure_ascii=False),'utf-8');src['raw_sha256']=hashlib.sha256(rp.read_bytes()).hexdigest();self.write(p,v)
  with self.assertRaisesRegex(ValueError,'error response'):quality.import_packet(p)
 def test_source_disclosure_not_independent(self):
  a,d,o=self.fixture();p,v=self.packet(o);result=quality.import_packet(p);self.assertEqual(result['cases'],1)
  claim=quality.claim_detail(quality.ensure_claim(o['id']));self.assertEqual(claim['verification_status'],'PRIMARY_DISCLOSURE_CONFIRMED');self.assertFalse(quality.import_packet(p).get('new_evidence',0)>result['new_evidence']);self.assertTrue(quality.import_packet(p)['idempotent_replay'])
  self.assertEqual(db.one('SELECT verification_status FROM research_observations WHERE id=%s',(o['id'],))['verification_status'],'UNVERIFIED')
 def test_forecast_cannot_be_verified_fact(self):
  a,d,o=self.fixture(forecast=True);p,v=self.packet(o)
  with self.assertRaisesRegex(ValueError,'Forecast'):quality.import_packet(p)
  v['cases'][0]['outcome']='FORECAST_SOURCE_CONFIRMED';self.write(p,v);self.assertEqual(quality.import_packet(p)['cases'],1)
 def test_scope_compatibility_required(self):
  a,d,o=self.fixture();p,v=self.packet(o);v['cases'][0]['comparison']['scope_compatible']=False;self.write(p,v)
  with self.assertRaisesRegex(ValueError,'comparable'):quality.import_packet(p)
 def test_secondary_reposts_not_primary(self):
  a,d,o=self.fixture();p,v=self.packet(o);v['cases'][0]['external_evidence'][0]['source']['source_type']='secondary';self.write(p,v)
  with self.assertRaisesRegex(ValueError,'primary'):quality.import_packet(p)
 def test_independence_reason_required(self):
  a,d,o=self.fixture();p,v=self.packet(o,outcome='INDEPENDENTLY_CORROBORATED')
  with self.assertRaisesRegex(ValueError,'Independent'):quality.import_packet(p)
 def test_conflict_requires_contradictory_evidence(self):
  a,d,o=self.fixture();p,v=self.packet(o,outcome='CONFLICT')
  with self.assertRaisesRegex(ValueError,'Conflict'):quality.import_packet(p)
  v['cases'][0]['external_evidence'][0]['relation']='CONFLICTS';self.write(p,v);self.assertEqual(quality.import_packet(p)['cases'],1)
 def test_unverified_failure_can_be_persisted_without_success(self):
  a,d,o=self.fixture();p,v=self.packet(o,outcome='ACCESS_FAILED');v['cases'][0]['external_evidence']=[];self.write(p,v)
  result=quality.import_packet(p);self.assertEqual(result['new_evidence'],0);self.assertIsNone(quality.claim_detail(quality.ensure_claim(o['id']))['verified_at'])
 def test_quantities_preserve_bare_dollar_ambiguity(self):
  q=quality.quantity_fields({'quote':'A GPU costs $300.','publisher':'Synthetic','assertion_kind':'REPORTED_FACT','data':{'raw_value':'$300','unit':'$'}})
  self.assertIsNone(q['currency']);self.assertEqual(q['value'],'$300');self.assertIsNone(q['research_object'])
 def test_structure_prediction_task_is_not_future_forecast(self):
  q={'quote':'The combination of these improvements accelerated the structure prediction models by 4x, on average.','assertion_kind':'FORECAST','publisher':'Synthetic Lab'}
  self.assertEqual(quality.claim_kind(q),'REPORTED_DISCLOSURE')
  q['quote']='通义实验室通过动作轨迹预测框架统一操作、导航与轨迹预测任务。'
  self.assertEqual(quality.claim_kind(q),'REPORTED_DISCLOSURE')
  q['quote']='We forecast a 20 percent improvement in structure prediction next year.'
  self.assertEqual(quality.claim_kind(q),'FORECAST')
 def test_navigation_heading_example_and_code_are_candidates(self):
  self.assertEqual(quality.eligibility('https://example.test/research/x','GPQA [8]'),'CANDIDATE_HEADING')
  self.assertEqual(quality.eligibility('https://example.test/research/x','01 / 理财市场规模突破33万亿，银行积极布局'),'CODE_OR_NAVIGATION')
  self.assertEqual(quality.eligibility('https://example.test/blog/','The $1 Trillion AI Buildout | State of Markets'),'CODE_OR_NAVIGATION')
  self.assertEqual(quality.eligibility('https://example.test/research/x','For example, assume a 20 percent revenue growth next year.'),'ILLUSTRATIVE_EXAMPLE')
  self.assertEqual(quality.eligibility('https://example.test/research/x','import torch; print(1234567890123456789012345678901234567890123)'),'CODE_OR_NAVIGATION')
 def test_financing_and_valuation_same_sentence_keep_roles(self):
  text='The startup raised $65 billion, valuing the company at $965 billion.'
  self.assertEqual(quality.metric_type_for_value(text,'$65 billion'),'financing')
  self.assertEqual(quality.metric_type_for_value(text,'$965 billion'),'valuation')
 def test_article_body_host_holds_inherited_without_network(self):
  from wi_verification_net import inherited_hold
  import wi_channels as channels
  channels.ensure_channels()
  with db.connection() as c:
   c.execute("INSERT INTO channel_host_holds(channel_id,host,state,reason,next_allowed_condition) VALUES('article_body','held-synthetic.example.test','AUTH_REQUIRED','Synthetic inherited hold','complete authorized verification')")
  with self.assertRaises(channels.ChannelBlocked):inherited_hold('https://held-synthetic.example.test/page')
 def test_overview_separates_denominators(self):
  report=quality.overview();self.assertIn('article_topic_links',report['structure']);self.assertIn('quantitative_source_documents',report['structure']);self.assertIn('missing_primary_source_records',report['quality']);self.assertIn('WITH chosen',report['sql']['structure'])
 def test_case_exposes_original_and_external_chain(self):
  a,d,o=self.fixture();p,v=self.packet(o);quality.import_packet(p);cases=quality.cases(limit=200)['items'];row=next(x for x in cases if x['observation_id']==o['id']);self.assertEqual(row['source_url'],a['url']);self.assertTrue(row['database_write_result']['persisted']);self.assertTrue(row['external_evidence'][0]['raw_sha256'])
if __name__=='__main__':unittest.main()

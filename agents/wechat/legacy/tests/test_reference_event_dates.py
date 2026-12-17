"""Event dates use confirmed current field evidence; fixtures never enter production."""
import copy,unittest,uuid
from unittest.mock import patch
from pathlib import Path
import wi_db as db
import wi_reference_events as events
import wi_reference_retrieval as retrieval
import wi_reference_api as api
import wi_reference_access as access
import wi_reference_field_review as fields
import wi_industry_store as store
import wi_research_quality as quality
import reference_mcp
from tests import test_research_quality as base

class EventDateTests(unittest.TestCase):
 def review(self,**overrides):
  return {'review_id':'fixture-review','evidence_id':'fixture-evidence','field_name':'announcement_date',
   'field_scope':'FIELD_ONLY','outcome':'PRIMARY_DISCLOSURE_CONFIRMED','reviewed_value':'2025-07-16',
   'original_evidence':'Synthetic announcement on July 16, 2025.',
   'external_sources':[{'url':'https://issuer.example.test/disclosure','source_type':'official_financial','access_status':'READ','relation':'SUPPORTS'}],**overrides}
 def test_precisions_do_not_invent_a_day(self):
  for raw,grain in [('2025-07-16','DAY'),('2025年7月16日','DAY'),('2025年7月','MONTH'),('2025','YEAR')]:
   with self.subTest(raw=raw):
    parsed=events.date_interval(raw);self.assertEqual(parsed['granularity'],grain)
    if grain!='DAY':self.assertIsNone(parsed['date']);self.assertEqual(parsed['raw'],raw)
  for raw in ['今年7月','2025-02-30','7月16日','2025H1',None]:
   self.assertIsNone(events.date_interval(raw))
 def test_interval_filter_requires_whole_known_period(self):
  month=events.project_event_dates([self.review(field_name='financing_month',reviewed_value='2025-07')])[0]
  self.assertTrue(events.matches_date(month,{'event_start_date':'2025-07-01','event_end_date':'2025-07-31'}))
  self.assertFalse(events.matches_date(month,{'event_start_date':'2025-07-10','event_end_date':'2025-07-31'}))
  self.assertFalse(events.matches_date(month,{'event_start_date':'2025-07-01','event_end_date':'2025-07-16'}))
  self.assertEqual(month['date_kind'],'funding_month')
 def test_announcement_is_not_renamed_actual_event(self):
  item=events.project_event_dates([self.review()])[0]
  self.assertEqual(item['date_kind'],'announcement');self.assertEqual(item['date_basis'],'announcement_date')
  self.assertFalse(events.matches_date(item,{'event_date_kind':'event'}))
  self.assertTrue(events.matches_date(item,{'event_date_kind':'announcement'}))
  self.assertFalse(item['publication_date_substituted'])
 def test_unverified_forecast_secondary_search_and_no_date_excluded(self):
  for review in [self.review(outcome='UNVERIFIED'),self.review(outcome='FORECAST_SOURCE_CONFIRMED'),
      self.review(reviewed_value=None),self.review(external_sources=[]),
      self.review(external_sources=[{'url':'https://secondary.example.test/a','source_type':'secondary_media','access_status':'READ','relation':'SUPPORTS'}]),
      self.review(external_sources=[{'url':'https://issuer.example.test/a','source_type':'official_financial','access_status':'SEARCH_ONLY','relation':'SUPPORTS'}]),
      self.review(field_name='revenue',reviewed_value={'period':'2025','year':2025})]:
   with self.subTest(review=review):self.assertEqual(events.project_event_dates([review]),[])
 def test_explicit_nested_event_date_retained_with_type(self):
  item=events.project_event_dates([self.review(field_name='trial_result',reviewed_value={'announcement_date':'2026-06-11','period':'2026H1'})])[0]
  self.assertEqual(item['date'],'2026-06-11');self.assertEqual(item['date_kind'],'announcement')
  self.assertEqual(fields._public_value({'event_date':'2026-06-11','raw_path':'PRIVATE'}),{'event_date':'2026-06-11'})
 def test_http_and_mcp_date_contract_and_validation(self):
  data=api.SearchRequest(query='AI research',search_mode='local',event_start_date='2025-01-01',event_end_date='2025-12-31',event_date_kind='announcement').model_dump(mode='json')
  self.assertEqual(retrieval._validate(data)['event_start_date'],'2025-01-01')
  properties=next(t for t in reference_mcp.definitions() if t.name=='wechat_research_search').inputSchema['properties']
  for key in ('event_start_date','event_end_date','event_date_kind'):self.assertIn(key,properties)
  for data in ({'event_start_date':'2026-01-01','event_end_date':'2025-01-01'},{'event_date_kind':'publication'}):
   with self.assertRaises(ValueError):api.SearchRequest(query='AI research',**data)
   with self.assertRaises(ValueError):retrieval._validate({'query':'AI research',**data})
 def test_event_filter_changes_cache_key(self):
  keys=[];client={'client_id':'fixture-client','scopes':['search']}
  for extra in ({'event_start_date':'2025-01-01'},{'event_start_date':'2026-01-01'},
                {'event_start_date':'2025-01-01','event_date_kind':'announcement'}):
   params=api.SearchRequest(query='AI research',search_mode='local',**extra).model_dump(mode='json')
   with patch.object(access,'corpus_watermark',return_value='fixed'),patch.object(access,'read_cache',return_value={'results':[]}) as cache,patch.object(access,'persist_evidence',return_value=0):
    api._search(client,'fixture-request',params);keys.append(cache.call_args.args[0])
  self.assertEqual(len(set(keys)),3)

class EventDatePGTests(unittest.TestCase):
 setUpClass=classmethod(base.ResearchQualityPGTests.setUpClass.__func__)
 tearDownClass=classmethod(base.ResearchQualityPGTests.tearDownClass.__func__)
 def fixture(self,when='2025年7月16日',value='2025-07-16',kind='announcement_date',review=True):
  assert db.SCHEMA.startswith('wi_test_')
  name='DateFixture'+uuid.uuid4().hex;quote='Synthetic 公司于'+when+'公告完成融资100亿元人民币，所述日期仅用于隔离测试。'
  document={'url':'https://synthetic.example.test/'+name,'title':name+' AI技术研究与融资公告','publisher':'Synthetic Publisher',
   'source_kind':'official','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL',
   'published_at':'2026-06-01','paragraphs':[{'id':'p1','text':quote}],'markdown':quote}
  article=db.save_article(document)
  with db.connection() as conn:
   doc=store.index_item(store._article_input(article,{'text_complete':True,'quality_level':3}),conn)
   from wi_reference_index import index_document
   index_document(conn.execute('SELECT id,source_hash,search_text FROM research_documents WHERE id=%s',(doc['id'],)).fetchone(),conn)
  obs=db.one("SELECT * FROM research_observations WHERE document_id=%s AND data ? 'raw_value' LIMIT 1",(doc['id'],))
  self.assertIsNotNone(obs)
  rid=quality.ensure_claim(obs['id']);claim=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,))
  anchor={k:claim[k] for k in ('article_id','article_version','original_evidence','evidence_location','source_url')}
  _,old=base.ResearchQualityPGTests.packet(self,obs)
  record={**anchor,'evidence_id':rid,'field_name':kind,'field_quote':when,'original_value':when,'reviewed_value':value,
    'outcome':'PRIMARY_DISCLOSURE_CONFIRMED','claim_kind':'REPORTED_DISCLOSURE','reason':'Synthetic exact date statement',
    'uncovered_scope':'No other composite claims verified','comparison':{'scope_compatible':True,'reason':'same explicit synthetic dated announcement'},
    'external_evidence':old['cases'][0]['external_evidence']}
  packet={'schema_version':fields.VERSION,'batch_id':'isolated-event-date','reviews':[record]}
  if review:self.import_packet(packet)
  return name,article,packet
 def import_packet(self,packet):
  import json
  path=self.out/(uuid.uuid4().hex+'-event-date.json');path.write_text(json.dumps(packet,ensure_ascii=False),'utf-8')
  return fields.import_packet(path)
 def search(self,name,**options):return retrieval.search_local({'query':name,'search_mode':'local',**options})
 def test_matches_event_date_and_excludes_publication_fallback(self):
  name,article,packet=self.fixture()
  result=self.search(name,event_start_date='2025-07-16',event_end_date='2025-07-16',event_date_kind='announcement')
  self.assertEqual([r['article_id'] for r in result['results']],[article['id']])
  self.assertEqual(result['results'][0]['published_at'],'2026-06-01')
  self.assertEqual(result['results'][0]['event_dates'][0]['date'],'2025-07-16')
  self.assertEqual(self.search(name,event_start_date='2026-06-01',event_end_date='2026-06-01')['results'],[])
  self.assertEqual(self.search(name,event_date_kind='event')['results'],[])
  self.assertEqual(self.search(name,start_date='2026-01-01',event_start_date='2025-01-01')['total_results'],1)
 def test_missing_verified_date_is_excluded_even_with_publication_date(self):
  name,article,packet=self.fixture(review=False)
  self.assertTrue(self.search(name)['results'])
  self.assertEqual(self.search(name,event_start_date='2025-01-01')['results'],[])
 def test_month_precision_does_not_match_narrow_day_range(self):
  name,article,packet=self.fixture(when='2025年7月',value='2025-07',kind='financing_month')
  result=self.search(name,event_start_date='2025-07-01',event_end_date='2025-07-31')
  self.assertEqual(result['total_results'],1)
  event=result['results'][0]['event_dates'][0]
  self.assertIsNone(event['date']);self.assertEqual(event['granularity'],'MONTH')
  self.assertEqual(self.search(name,event_start_date='2025-07-16',event_end_date='2025-07-16')['results'],[])
 def test_superseding_unverified_field_cannot_match_old_confirmation(self):
  name,article,packet=self.fixture()
  later=copy.deepcopy(packet);later['reviews'][0]['outcome']='UNVERIFIED';later['reviews'][0]['reason']='Superseding isolated audit with insufficient evidence'
  self.import_packet(later)
  self.assertEqual(self.search(name,event_start_date='2025-01-01')['results'],[])

if __name__=='__main__':unittest.main()

"""Isolated lexical/MCP-contract regressions; all documents are labelled fixtures."""
import hashlib,re,unittest
from unittest.mock import patch
from wi_reference_query import tokens,query_hints,contains
from wi_reference_topics import resolve_topics
from wi_reference_index import terms as index_terms
import wi_reference_retrieval as r
import wi_reference_api as api
import reference_mcp as mcp

class QueryPrecisionTests(unittest.TestCase):
 def entity(self,**extra):
  return {'id':'fixture-company','canonical_name':'测试智研','english_name':'FixtureMind','aliases':['测试思维'],
          'entity_type':'Company','review_status':'AGENT_VERIFIED',**extra}
 def test_decimal_is_one_rank_token(self):
  self.assertEqual(tokens('融资 0.5 亿美元'),['融资','0.5','亿美','美元'])
  self.assertNotEqual(tokens('0.5'),tokens('5.0'))
 def test_decimal_recall_uses_existing_index_but_exact_filter_preserves_value(self):
  req=r._validate({'query':'0.5 亿美元 融资'});resolved=resolve_topics(req['query'])
  sql,args=r._candidate_sql(req,resolved)
  self.assertIn(index_terms('0.5'),args)
  pattern=resolved['query_hints']['numeric_constraints'][0]['pattern']
  self.assertTrue(re.search(pattern,'融资0.50亿美元'))
  for text in ['融资10.5亿美元','融资0.51亿美元','0家公司及5亿美元']:
   self.assertIsNone(re.search(pattern,text))
  self.assertIn(pattern,args);self.assertIn('current.search_text ~* %s',sql)
 def test_money_commas_and_currency_aliases_are_explicit(self):
  hints=query_hints('1,000 USD')
  self.assertIn('美元',hints['unit_terms'])
  self.assertTrue(re.search(hints['numeric_constraints'][0]['pattern'],'1000美元'))
  self.assertTrue(re.search(hints['numeric_constraints'][0]['pattern'],'1,000 USD'))
  self.assertFalse(re.search(hints['numeric_constraints'][0]['pattern'],'11,000 USD'))
 def test_pure_year_is_not_forced_as_body_number(self):
  self.assertEqual(query_hints('2025年以来 AI融资')['numeric_constraints'],[])
  self.assertEqual(r._validate({'query':'2025年以来 AI融资'})['start_date'],'2025-01-01')
 def test_chinese_and_english_alias_retrieve_same_existing_entity(self):
  a=resolve_topics('FixtureMind 融资',entity_catalog=[self.entity()])
  b=resolve_topics('测试思维融资',entity_catalog=[self.entity()])
  self.assertEqual(a['query_hints']['entities'][0]['entity_id'],b['query_hints']['entities'][0]['entity_id'])
  self.assertIn('测试智研',a['terms']);self.assertIn('FixtureMind',b['terms'])
  sql,args=r._candidate_sql(r._validate({'query':'FixtureMind 融资'}),a)
  self.assertIn('current.search_text ~* %s OR current.title ~* %s',sql)
  self.assertTrue(any(isinstance(v,str) and 'FixtureMind' in v and '测试智研' in v for v in args))
 def test_unverified_or_ambiguous_alias_is_not_normalized(self):
  self.assertFalse(query_hints('FixtureMind',[self.entity(review_status='UNVERIFIED')])['entities'])
  second=self.entity(id='fixture-other',canonical_name='另一测试企业')
  self.assertFalse(query_hints('FixtureMind',[self.entity(),second])['entities'])
 def test_english_entity_has_word_boundaries(self):
  self.assertFalse(contains('metadata metadata','Meta'))
  self.assertFalse(query_hints('FixtureMindful',[self.entity()])['entities'])
 def test_known_entity_outranks_broad_finance_titles(self):
  query='FixtureMind 融资';hints=query_hints(query,[self.entity()])
  rows=[{'id':'noise-fixture','title':'融资 创投 融资金额 种子轮','search_excerpt':'投资机构融资融资融资','body_complete':True},
        {'id':'exact-fixture','title':'测试智研发布公告','search_excerpt':'测试智研融资进展','body_complete':True}]
  ranked=r.rank_candidates(rows,query,['融资','创投','融资金额','种子轮']+hints['entity_terms'],hints)
  self.assertEqual(ranked[0]['id'],'exact-fixture')
 def test_decimal_match_outweighs_partial_number_noise(self):
  rows=[{'id':'bad','title':'融资5亿美元','search_excerpt':'0家公司 5亿美元'},
        {'id':'good','title':'融资0.5亿美元','search_excerpt':'0.5亿美元'}]
  self.assertEqual(r.rank_candidates(rows,'0.5亿美元',['0.5','美元'])[0]['id'],'good')
 def test_unknown_entity_priority_precedes_generic_topic_limit(self):
  resolved=resolve_topics('FixtureMind 融资');sql,args=r._candidate_sql(r._validate({'query':'FixtureMind 融资'}),resolved)
  self.assertEqual(resolved['query_hints']['precision_terms'],['FixtureMind'])
  self.assertIn('(current.search_text ~* %s) DESC',sql)
 def test_required_research_questions_resolve_topics(self):
  queries=[('RSI技术路线与模型自进化研究','rsi'),('具身智能机器人数据及VLA产业研究','embodied_ai'),
           ('AI for Science技术路线与产业化','ai_for_science'),('中国AI Agent初创企业近两年融资情况','ai_venture'),
           ('AI推理优化与算力成本变化','ai_compute')]
  for query,topic in queries:
   with self.subTest(query=query):self.assertIn(topic,[x['topic_id'] for x in resolve_topics(query)['resolved_topics']])
 def test_compact_default_limit_and_no_literal_sql_injection(self):
  self.assertEqual(api.SearchRequest(query='AI研究').response_mode,'compact')
  definition=next(x for x in mcp.definitions() if x.name=='wechat_research_search')
  self.assertEqual(definition.inputSchema['properties']['response_mode']['default'],'compact')
  self.assertEqual(definition.inputSchema['properties']['limit']['default'],20)
  req=r._validate({'query':"0.5美元');DROP TABLE articles;--"})
  sql,args=r._candidate_sql(req,resolve_topics(req['query']))
  self.assertNotIn('DROP TABLE',sql);self.assertEqual(req['response_mode'],'compact')
 def test_compact_evidence_retains_exact_quote_location_and_status(self):
  quote='Fixture benchmark was measured under the specified test conditions.'
  item={'evidence_id':'fixture-evidence','article_id':'fixture-article','article_version':1,
        'evidence_excerpt':quote,'evidence_location':{'paragraph_id':'p1','character_start':0,
        'character_end':len(quote),'quote_sha256':hashlib.sha256(quote.encode()).hexdigest()},
        'source_url':'https://example.org/fixture','verification_status':'UNVERIFIED',
        'external_verification':[],'field_reviews':[]}
  projected=r._compact_evidence(item)
  self.assertEqual(projected['evidence_excerpt'],quote)
  self.assertEqual(projected['evidence_location']['quote_sha256'],item['evidence_location']['quote_sha256'])
  self.assertEqual(projected['verification_status'],'UNVERIFIED')
  self.assertNotIn('claim_text',projected);self.assertNotIn('original_evidence',projected)
  self.assertEqual(projected['details_mode'],'get_evidence')
 def test_compact_projection_does_not_leak_legacy_side_channels(self):
  item={'evidence_id':'fixture','evidence_excerpt':'Fixture exact source statement.',
   'source_url':'https://example.org/fixture','evidence_location':{'paragraph_id':'p1','quote':'SECRET'},
   'field_reviews':[],'external_verification':[],'verification_status':'UNVERIFIED','legacy':'SECRET'}
  self.assertNotIn('SECRET',str(r._compact_evidence(item)))


class QuerySQLIsolationTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  from tests.test_research_quality import ResearchQualityPGTests
  ResearchQualityPGTests.setUpClass.__func__(cls)
 @classmethod
 def tearDownClass(cls):
  from tests.test_research_quality import ResearchQualityPGTests
  ResearchQualityPGTests.tearDownClass.__func__(cls)
 def fixture(self,text):
  import uuid
  import wi_db as db
  import wi_industry_store as store
  from wi_reference_index import index_document
  assert db.SCHEMA.startswith('wi_test_')
  slug=uuid.uuid4().hex
  doc={'url':'https://synthetic.example.test/'+slug,'title':'Synthetic Fixture 融资记录',
       'publisher':'Synthetic Test Publisher','source_kind':'official','analysis_allowed':True,
       'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','paragraphs':[{'id':'p1','text':text}],
       'markdown':text+slug}
  article=db.save_article(doc);item=store._article_input(article,{'text_complete':True,'quality_level':3})
  with db.connection() as c:
   document=store.index_item(item,c)
   document=c.execute('SELECT id,source_hash,search_text FROM research_documents WHERE id=%s',(document['id'],)).fetchone()
   index_document(document,c)
  return document['id']
 def search(self,query,catalog=()):
  import wi_db as db
  assert db.SCHEMA.startswith('wi_test_')
  request=r._validate({'query':query})
  sql,args=r._candidate_sql(request,resolve_topics(query,entity_catalog=catalog))
  with db.connection() as c:return c.execute(sql,args).fetchall()
 def test_pg_decimal_and_attached_unit_exclude_same_split_numbers(self):
  good=self.fixture('Synthetic fixture 公司宣布融资0.5亿美元，用于AI技术开发。')
  bad=self.fixture('Synthetic fixture 公司融资0.5万美元，不同币种单位与统计口径。')
  split=self.fixture('Synthetic fixture 公司融资5亿美元，0个新增项目。')
  ids={row['id'] for row in self.search('0.5 亿美元 融资')}
  self.assertIn(good,ids);self.assertNotIn(bad,ids);self.assertNotIn(split,ids)
 def test_pg_alias_returns_chinese_name_without_english_text(self):
  good=self.fixture('Synthetic fixture 测试智研宣布融资0.5亿美元，用于AI技术开发。')
  bad=self.fixture('Synthetic fixture 另一家公司宣布融资0.5亿美元，用于AI技术开发。')
  catalog=[QueryPrecisionTests().entity()]
  ids={row['id'] for row in self.search('FixtureMind 融资',catalog)}
  self.assertIn(good,ids);self.assertNotIn(bad,ids)


 def test_compact_search_evidence_can_be_persisted_and_read_back(self):
  import wi_db as db
  import wi_reference_access as access
  assert db.SCHEMA.startswith('wi_test_')
  self.fixture('Synthetic fixture 测试智研宣布融资0.5亿美元，用于AI技术开发并扩充研究团队。相关数字仅用于隔离测试。')
  result=r.search_local({'query':'测试智研 融资','response_mode':'compact'})
  self.assertTrue(result['results'])
  row=next(x for x in result['results'] if x['evidence_items'])
  self.assertEqual(len(row['evidence_items']),1);self.assertEqual(row['key_findings'],[])
  self.assertNotIn('content',row)
  self.assertGreaterEqual(access.persist_evidence(None,[row]),1)
  item=row['evidence_items'][0]
  detail=r.get_evidence(item['evidence_id'])
  self.assertEqual(detail['evidence_excerpt'],item['evidence_excerpt'])
  self.assertEqual(detail['evidence_location'],item['evidence_location'])
  self.assertEqual(detail['verification_status'],'UNVERIFIED')

if __name__=='__main__':unittest.main()

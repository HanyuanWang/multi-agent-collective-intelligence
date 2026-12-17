import unittest,hashlib,json
from unittest.mock import patch
from wi_reference_topics import resolve_topics,DEFAULT_TOPICS
import wi_reference_retrieval as r

class ReferenceRetrievalTests(unittest.TestCase):
 def test_rsi_expands_technical_concepts(self):
  x=resolve_topics('RSI递归自我改进的验证器与Harness自进化')
  self.assertEqual(x['interpretation'],'Recursive Self-Improvement')
  self.assertIn('Verifier',x['terms']);self.assertIn('Harness',x['terms']);self.assertEqual(x['llm_calls'],0)
 def test_financial_rsi_is_not_self_improvement(self):
  x=resolve_topics('用模型分析股票RSI相对强弱指标与超买超卖')
  self.assertNotIn('rsi',[t['topic_id'] for t in x['resolved_topics']]);self.assertTrue(x['coverage_notes'])
 def test_heading_is_not_body_evidence(self):
  row,body,_=self._fixture();body['paragraphs']=[{'id':'h1','kind':'h1','text':'RSI recursive self improvement: a title listing future research questions with no article finding stated'}]
  self.assertEqual(r.extract_evidence(row,body,['RSI']),[])
 def test_background_synthetic_data_does_not_support_rsi(self):
  row,body,_=self._fixture();body['paragraphs']=[{'id':'p1','kind':'paragraph','text':'这是一篇普通预训练数据技术说明，使用合成数据可以增加训练文本覆盖范围，但本段没有讨论递归自我改进问题的技术证据。'}]
  # Avoid an explicit negated RSI phrase: this is purely unrelated pretraining context.
  body['paragraphs'][0]['text']='普通预训练过程通过合成数据增加样本覆盖，提高预训练数据规模，本文仅描述一般数据生成过程和模型预训练工作。'
  self.assertEqual(r.extract_evidence(row,body,resolve_topics('RSI evidence for recursive improvement gains')['terms']),[])
 def test_editable_dictionary_alias(self):
  custom={**DEFAULT_TOPICS[0],'aliases':['CustomRecursiveTechnology']}
  self.assertEqual(resolve_topics('CustomRecursiveTechnology',catalog=[custom])['resolved_topics'][0]['topic_id'],'rsi')
 def test_embodied_and_science(self):
  self.assertIn('embodied_ai',[x['topic_id'] for x in resolve_topics('具身智能VLA数据壁垒')['resolved_topics']])
  self.assertIn('ai_for_science',[x['topic_id'] for x in resolve_topics('AI for Science产业化')['resolved_topics']])
 def test_bm25_reads_body_not_only_title(self):
  rows=[{'id':'noise','title':'市场新闻','search_excerpt':'手机销量有所增加'}, {'id':'body','title':'路线比较','search_excerpt':'递归自我改进需要验证器设计，Harness自进化通过测试验证改动'}]
  ranked=r.rank_candidates(rows,'递归自我改进验证器',['Harness','验证器'])
  self.assertEqual(ranked[0]['id'],'body')
 def _fixture(self):
  text='This article discusses Harness self-improvement and verifier architecture, with measured results needing primary-source verification.'
  row={'source_article_id':'real-fixture-id','source_version':3,'url':'https://example.org/research','resolved_topics':[{'topic_id':'rsi'}]}
  body={'paragraphs':[{'id':'p9','text':text}],'content_hash':'h'}
  return row,body,text
 def test_excerpt_is_exact_with_hash_and_version(self):
  row,body,text=self._fixture();item=r.extract_evidence(row,body,['Harness'])[0];loc=item['evidence_location']
  self.assertEqual(text[loc['character_start']:loc['character_end']],item['evidence_excerpt'])
  self.assertEqual(loc['quote_sha256'],hashlib.sha256(item['evidence_excerpt'].encode()).hexdigest())
  self.assertEqual(item['article_version'],3);self.assertEqual(item['verification_status'],'UNVERIFIED')
 def test_quarantined_quote_cannot_reappear_as_paragraph(self):
  row,body,text=self._fixture();self.assertEqual(r.extract_evidence(row,body,['Harness'],veto=['verifier architecture']),[])
 def test_metadata_without_paragraphs_has_no_findings(self):
  row,_,_=self._fixture();self.assertEqual(r.extract_evidence(row,{'title':'Harness improves everything'},['Harness']),[])
 def test_invalid_claim_hash_does_not_inherit_verified(self):
  row,body,text=self._fixture()
  claim={'research_id':'q1','original_evidence':text,'evidence_location':{'paragraph_id':'p9','quote_sha256':'bad'},'verification_status':'PRIMARY_DISCLOSURE_CONFIRMED'}
  items=r.extract_evidence(row,body,['Harness'],[claim]);self.assertTrue(items);self.assertTrue(all(x['verification_status']=='UNVERIFIED' for x in items))
 def test_original_url_needs_observed_body_and_metadata(self):
  _,body,_=self._fixture();url='https://mp.weixin.qq.com/s/abc_123'
  self.assertEqual(r._direct_original(url,body),'')
  body['metadata']={'wechat_biz':'recorded'};self.assertEqual(r._direct_original(url,body),'')
  body['metadata'].update(provider='public_url',http_status=200,actual_response_url=url)
  self.assertEqual(r._direct_original(url,body),url)
  self.assertEqual(r._direct_original(url,body,'manual'),'')
  self.assertEqual(r._direct_original(url,body,'authorized_feed'),'')
  body['metadata']['actual_response_url']='https://example.org/archive';self.assertEqual(r._direct_original(url,body),'')
 def test_authorized_feed_attribution_is_not_original(self):
  row={'url':'https://mp.weixin.qq.com/s/example','source_kind':'authorized_feed','publisher':'Example'}
  self.assertEqual(r.resolve_attribution(row)['acquisition_source_type'],'AUTHORIZED_FEED')
 def test_search_redirect_cannot_be_original(self):
  _,body,_=self._fixture();body['metadata']={'wechat_biz':'recorded'}
  self.assertEqual(r._direct_original('https://weixin.sogou.com/link?url=https://mp.weixin.qq.com/s/abc',body),'')
  self.assertEqual(r._direct_original('https://mp.weixin.qq.com.evil.invalid/s/abc',body),'')
 def test_metadata_output_cannot_bypass_quote_controls(self):
  secret='REMOVED_LEGACY_QUOTE_MUST_NOT_ESCAPE'
  nested={'code':'RESEARCH','label':'行业研究','provisional':True,'evidence':[{'quote':secret}],'analysis':{'claim':secret}}
  row={'id':'d1','source_article_id':None,'source_version':None,'url':'https://example.org/research','source_kind':'official','publisher':'Example','title':'RSI研究','published_at':'2026-01-01','created_at':'2026-01-02','record_type':'ARTICLE_LEAD','article_types':[nested], 'topics':[{'label':'RSI','evidence':[{'quote':secret}]}],'technology_routes':[{'name':'Harness','evidence':[{'quote':secret}]}]}
  attr={'acquisition_source_type':'OFFICIAL_WEBSITE','actual_publisher':'Example','attribution_evidence':[{'kind':'explicit_reprint_statement','location':'p1','quote':secret,'analysis':nested,'value':nested}]}
  with patch.object(r,'_body',return_value={}),patch.object(r,'resolve_attribution',return_value=attr):
   for mode in ('compact','evidence'):
    out=r._result(None,row,resolve_topics('RSI'),([],[],[]),{'query':'RSI','response_mode':mode})
    serialized=json.dumps(out,ensure_ascii=False)
    self.assertNotIn(secret,serialized);self.assertNotIn('"quote":',serialized);self.assertNotIn('"analysis":',serialized)
    self.assertEqual(out['article_type'],[{'code':'RESEARCH','label':'行业研究','provisional':True}])
    self.assertEqual(out['topics'],['RSI']);self.assertEqual(out['related_technology_routes'],['Harness'])
    self.assertTrue(out['source_attribution']['attribution_evidence'][0]['quote_omitted'])
 def test_external_location_cannot_carry_legacy_quotes(self):
  location={'paragraph_id':'p2','page':3,'quote':'removed full paragraph','analysis':{'quote':'nested'},'section':{'quote':'nested again'}}
  self.assertEqual(r._public_location(location),{'paragraph_id':'p2','page':3})
 def test_persisted_evidence_is_reprojected_without_old_payload_quotes(self):
  row,body,_=self._fixture();item=r.extract_evidence(row,body,['Harness'])[0]
  item['analysis']={'quote':'OLD_SIDE_CHANNEL'};item['claim_text']='OLD_SIDE_CHANNEL'
  item['external_verification']=[{'source_url':'https://example.org/paper','quote':'OLD_SIDE_CHANNEL','location':{'paragraph_id':'p1','quote':'OLD_SIDE_CHANNEL'}}]
  out=r._public_evidence(item)
  self.assertNotIn('OLD_SIDE_CHANNEL',json.dumps(out));self.assertEqual(out['claim_text'],out['evidence_excerpt'])
  item['evidence_excerpt']='x'*401
  with self.assertRaises(LookupError):r._public_evidence(item)
 def test_string_labels_are_not_split_into_characters(self):
  self.assertEqual(r._label_list('RSI自进化'),['RSI自进化'])
  self.assertEqual(r._classification_labels('行业研究'),[{'label':'行业研究'}])
 def test_weread_body_disclosure_does_not_prove_original_http_read(self):
  row,body,_=self._fixture()
  row.update(id='d1',url='https://mp.weixin.qq.com/s/recorded_candidate',source_kind='wechat',publisher='Example',title='Harness技术研究',published_at='2026-01-01',created_at='2026-01-02',record_type='ARTICLE',article_integrity='FULL_VERIFIED',body_complete=True)
  body.update(provider='weread_authenticated',acquisition_method='weread_web_mp_content',metadata={'authenticated_read':True,'source_url_resolved':True,'wechat_biz':'recorded'})
  with patch.object(r,'_body',return_value=body),patch.object(r,'_claim_rows',return_value=([],[])):
   out=r._result(None,row,resolve_topics('RSI Harness'),([],[],[]),{'query':'RSI Harness','response_mode':'evidence'})
  self.assertEqual(out['source_type'],'WECHAT_AUTHENTICATED_READER')
  self.assertEqual(out['source_attribution']['acquisition_source_type'],'WECHAT_AUTHENTICATED_READER')
  self.assertEqual(out['provider'],'weread_authenticated');self.assertEqual(out['acquisition_method'],'weread_web_mp_content')
  self.assertIsNone(out['original_url']);self.assertEqual(out['candidate_original_url'],row['url'])
  self.assertIsNone(out['body_source_url']);self.assertEqual(out['body_source_url_basis'],'NOT_PRESERVED_IN_SOURCE_RECORD')
  self.assertNotEqual(out['evidence_level'],'A')
 def test_name_match_does_not_verify_publisher(self):
  trusted=[{'source_id':'s1','official_name':'知名媒体','account_identifier':'MP_1','identity_verified':True,'verified_profile':{'proof':'x'},'identity_evidence_url':'https://example.org/profile','source_tier':'B'}]
  self.assertFalse(r._authority({'wechat_account_name':'知名媒体'},trusted,[])['identity_verified'])
  self.assertTrue(r._authority({'account_stable_id':'MP_1'},trusted,[])['identity_verified'])
 def test_multiple_reprints_not_independent(self):
  edges=[{'case_outcome':'INDEPENDENTLY_CORROBORATED','relation':'SUPPORTS','independence_group':'same','source_type':'media'}]*2
  self.assertEqual(r._effective_verification({'verification_status':'INDEPENDENTLY_CORROBORATED','external_verification':edges})['verification_status'],'UNVERIFIED')
 def test_primary_confirmation_requires_primary_edge(self):
  e={'case_outcome':'PRIMARY_DISCLOSURE_CONFIRMED','relation':'SUPPORTS','source_type':'media'}
  self.assertEqual(r._effective_verification({'verification_status':'PRIMARY_DISCLOSURE_CONFIRMED','external_verification':[e]})['verification_status'],'UNVERIFIED')
 def test_latest_conflict_overrides_historical_confirmation(self):
  e={'case_outcome':'CONFLICT','relation':'REFUTES','source_type':'original_paper'}
  self.assertEqual(r._effective_verification({'verification_status':'PRIMARY_DISCLOSURE_CONFIRMED','external_verification':[e]})['verification_status'],'CONFLICT')
 def test_sql_preserves_article_and_document_eligibility(self):
  req=r._validate({'query':'机器人VLA数据壁垒'});sql,args=r._candidate_sql(req,resolve_topics(req['query']))
  self.assertIn('cq_active_documents',sql);self.assertIn("qa.record_type='ARTICLE'",sql);self.assertIn('a.version=current.source_version',sql)
  self.assertIn('body_complete DESC',sql);self.assertIn('a.version=r.source_version',sql);self.assertIn('JOIN chosen ON chosen.id=d.id',sql);self.assertNotIn('SELECT *',sql)
 def test_sql_values_parameterized(self):
  req=r._validate({'query':"a'; DROP TABLE articles; --"});sql,args=r._candidate_sql(req,resolve_topics(req['query']))
  self.assertNotIn('DROP TABLE',sql);self.assertTrue(args)
 def test_invalid_dates_and_pagination_rejected(self):
  for item in [{'query':'research','limit':21},{'query':'research','offset':201},{'query':'research','start_date':'notdate'},{'query':'research','start_date':'2026-01-01','end_date':'2025-01-01'}]:
   with self.assertRaises(ValueError):r._validate(item)

if __name__=='__main__':unittest.main()

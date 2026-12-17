"""Content regressions, including immutable local article snapshots; no live crawl."""
import hashlib,json,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
from contextlib import contextmanager
import wi_reference_retrieval as r
from wi_reference_topics import resolve_topics,DEFAULT_TOPICS

class ReferenceRelevanceTests(unittest.TestCase):
 def extract(self,query,body,title='Fixture article'):
  resolved=resolve_topics(query)
  row={'source_article_id':'fixture','source_version':1,'url':'https://example.org/fixture',
       'title':title,'resolved_topics':resolved['resolved_topics']}
  return r.extract_evidence(row,body,resolved['terms'],focus_terms=r._query_focus_terms(query),focus_query=query)
 def test_english_technical_body_keeps_exact_offsets(self):
  samples=json.loads((Path(__file__).parent/'fixtures/reference-english-body-samples.json').read_text(encoding='utf-8'))
  for sample in samples[:3]:
   query='RSI技术路线与模型自进化研究' if sample['id']=='0ad50f449650405091b37c451577710a' else 'AI for Science技术路线与产业化'
   items=self.extract(query,sample,sample['title'])
   self.assertTrue(items,sample['id'])
   for item in items:
    loc=item['evidence_location'];p=next(p for p in sample['paragraphs'] if p['id']==loc['paragraph_id'])
    self.assertEqual(p['text'][loc['character_start']:loc['character_end']],item['evidence_excerpt'])
    self.assertEqual(hashlib.sha256(p['text'].encode()).hexdigest(),loc['paragraph_sha256'])
    self.assertEqual(item['verification_status'],'UNVERIFIED')
 def test_english_opinion_and_career_bio_are_not_technical_route_quotes(self):
  samples=json.loads((Path(__file__).parent/'fixtures/reference-english-body-samples.json').read_text(encoding='utf-8'))
  for sample in samples[3:]:self.assertEqual(self.extract('AI for Science技术路线与产业化',sample,sample['title']),[],sample['id'])
 def test_real_rsi_directory_bio_and_jobs_not_used_for_technical_claims(self):
  samples=json.loads((Path(__file__).parent/'fixtures/reference-rsi-chrome-samples.json').read_text(encoding='utf-8'))
  bad={'c90fe0fb904944aca48aaa376f7b43f3':{'p80','p82'},'9df4bf877e6f41c289381765ed4dd4e0':{'p46','p6','p13','p14'},'796828932b5a4084add8f165fe716285':{'p20'}}
  for sample in samples:
   items=self.extract('RSI技术路线与模型自进化研究',sample,sample['title'])
   self.assertFalse(bad[sample['id']]&{v['evidence_location']['paragraph_id'] for v in items})
   if sample['id']=='9df4bf877e6f41c289381765ed4dd4e0':self.assertEqual(items,[])
   for item in items:
    p=next(p for p in sample['paragraphs'] if p['id']==item['evidence_location']['paragraph_id'])
    self.assertIsNone(r._technical_chrome_reason(p['text'],'RSI技术路线'))
 def test_people_and_team_queries_keep_biography_and_recruitment(self):
  text='某研究员博士毕业后担任科研负责人，研究聚焦模型自进化，个人主页介绍具体研究方向。'
  self.assertEqual(r._technical_chrome_reason(text,'RSI技术路线'),'SPEAKER_BIOGRAPHY')
  self.assertIsNone(r._technical_chrome_reason(text,'研究团队与人物履历'))
  self.assertIsNone(r._technical_chrome_reason('公司招聘核心成员，岗位涉及AI模型研究。','企业招聘团队'))
 def test_method_description_not_rejected_for_person_or_single_time(self):
  self.assertIsNone(r._technical_chrome_reason('教授介绍RSI模型的训练方法，演讲在12:30开始，随后说明验证器架构。','RSI技术路线'))
 def test_later_matching_window_not_discarded(self):
  text='RSI background '+('context '*80)+'RSI verifier architecture model training with explicitly described methods and limitations.'
  items=self.extract('RSI技术路线',{'paragraphs':[{'id':'p1','text':text}]})
  self.assertTrue(items);self.assertIn('architecture',items[0]['evidence_excerpt'])
  self.assertGreater(items[0]['evidence_location']['character_start'],0)
 def test_stock_margin_finance_is_not_venture_funding(self):
  body={'paragraphs':[{'id':'p1','text':'中国AI Agent概念股今日受到关注，沪深市场的融资余额持续变化，两融市场成交活跃，股票价格出现波动，机构关注大盘交易。'}]}
  self.assertEqual(self.extract('中国AI Agent初创企业融资',body),[])
 def test_us_funding_is_not_china_event(self):
  body={'paragraphs':[{'id':'p1','text':'美国AI Agent初创公司 Eudia 宣布融资2亿美元，本轮由多家投资机构参与，用于产品研发和扩充其市场销售团队。'}]}
  self.assertEqual(self.extract('中国AI Agent初创企业融资',body),[])
 def test_agent_financing_requires_agent_in_the_same_evidence(self):
  body={'paragraphs':[{'id':'p1','text':'中国一家普通食品企业宣布完成1亿元A轮融资，资金将用于扩大食品产能以及完善配送和销售体系。'}]}
  self.assertEqual(self.extract('中国AI Agent初创企业融资',body),[])
 def test_foreign_platform_and_british_startup_do_not_match_china(self):
  for text in ['2月13日，美国AI法律创企Eudia宣布在A轮融资中筹集1.05亿美元，该公司构建企业法律部门AI Agent。','1月9日，美国医疗云平台Innovaccer宣布获得2.75亿美元F轮融资，公司提供临床文档等智能体。',
               'Just weeks after a $50 million seed round, the British startup released its new AI Agent for science.']:
   self.assertEqual(self.extract('中国AI Agent初创企业融资',{'paragraphs':[{'id':'p1','text':text}]}),[])
 def test_reject_foreign_quote_but_keep_china_quote_in_same_article(self):
  body={'paragraphs':[{'id':'p1','text':'美国医疗云平台Innovaccer宣布获得2.75亿美元融资，打造医疗AI Agent客户服务平台。'},
    {'id':'p2','text':'中国某AI Agent公司宣布完成亿元A轮融资，资金将用于进一步研发智能体系统并完善客户交付。'}]}
  items=self.extract('中国AI Agent初创企业融资',body)
  self.assertTrue(items);self.assertEqual({x['evidence_location']['paragraph_id'] for x in items},{'p2'})
 def test_intelligent_framework_is_not_agent_but_agent_system_is_valid(self):
  query='中国AI Agent初创企业融资'
  bad='作为一家刚完成首轮融资的初创企业，我们正致力于将三方面能力整合为材料合成制备智能体系平台，为材料企业提供技术。'
  good='中国公司宣布完成首轮融资，我们正致力于将三方面能力整合为材料发现智能体系统平台，为材料企业提供技术。'
  self.assertEqual(self.extract(query,{'paragraphs':[{'id':'p1','text':bad}]}),[])
  self.assertTrue(self.extract(query,{'paragraphs':[{'id':'p1','text':good}]}))
  self.assertFalse(r._subject_contains('智能体系','智能体'))
  self.assertTrue(r._subject_contains('智能体系统','智能体'))
 def test_chinese_company_entering_foreign_market_is_not_foreign_subject(self):
  self.assertFalse(r._explicit_foreign_subject('中国公司在美国市场开始推出AI Agent产品，宣布本轮融资用途。'))
 def test_foreign_chinese_founders_are_not_domestic_companies(self):
  text='早在2024年1月，蓝驰便出手了Genspark天使轮融资。后者是一家在硅谷和新加坡的华人创业公司，由前高管创立并发布Super Agent。'
  self.assertTrue(r._explicit_foreign_subject(text))
  self.assertEqual(self.extract('中国AI Agent初创企业近两年融资情况',{'paragraphs':[{'id':'p1','text':text}]}),[])
  self.assertFalse(r._explicit_foreign_subject('中国公司在新加坡市场开展海外业务，资金用于AI Agent产品开发。'))
 def test_prior_funding_year_excluded_without_using_publication_date(self):
  window=r._funding_time_window({'query':'中国AI Agent近两年融资','start_date':'2025-01-01','end_date':'2026-11-12'})
  self.assertTrue(r._outside_funding_window('早在2024年1月，机构便出手了某AI Agent公司天使轮融资。',window))
  self.assertFalse(r._outside_funding_window('2025年7月，公司宣布完成AI Agent融资。',window))
  self.assertFalse(r._outside_funding_window('公司成立于2023年，近期完成AI Agent融资。',window))
  self.assertEqual(r._reported_funding_dates('7月16日，公司宣布完成融资。'),[])
  self.assertEqual(r._reported_funding_dates('2025年7月，公司宣布完成融资。')[0]['granularity'],'MONTH')
 def test_only_valid_dated_funding_passage_kept_in_retrospective_article(self):
  query='中国AI Agent近两年融资';resolved=resolve_topics(query)
  row={'source_article_id':'fixture','source_version':1,'title':'融资回顾','url':'https://example.org/x','resolved_topics':resolved['resolved_topics']}
  body={'paragraphs':[{'id':'old','text':'2024年1月，中国某AI Agent公司完成首轮融资，资金用于智能体技术研发与客户服务，这仅是早期历史背景。'},
   {'id':'current','text':'2025年7月，中国某AI Agent公司完成后续融资，资金用于智能体技术研发与客户服务，这是该年的公开报道。'}]}
  items=r.extract_evidence(row,body,resolved['terms'],focus_terms=r._query_focus_terms(query),focus_query=query,funding_window={'start':'2025-01-01','end':'2026-11-12'})
  self.assertEqual({e['evidence_location']['paragraph_id'] for e in items},{'current'})
 def test_funding_reference_explicitly_does_not_confirm_event_time(self):
  row={'id':'fixture','source_article_id':'fixture','source_version':1,'title':'中国AI Agent融资','url':'https://example.org/x',
   'publisher':'Fixture','source_kind':'official','published_at':'2026-02-01','created_at':'2026-02-01','body_complete':True,'article_integrity':'TEXT_COMPLETE_ASSETS_PARTIAL','record_type':'ARTICLE'}
  body={'paragraphs':[{'id':'p1','text':'中国AI Agent公司近日宣布完成亿元融资，资金主要用于核心技术研发以及产品开发，持续投入智能体系统建设。'}]}
  with patch.object(r,'_body',return_value=body),patch.object(r,'_claim_rows',return_value=([],[])):
   result=r._result(None,row,resolve_topics('中国AI Agent近两年融资'),([],[],[]),{'query':'中国AI Agent近两年融资','start_date':'2025-01-01','end_date':'2026-11-12','response_mode':'compact'})
  self.assertFalse(result['funding_event_scope']['publication_date_substituted'])
  self.assertEqual(result['funding_event_scope']['status'],'EVENT_TIME_NOT_INDEPENDENTLY_VERIFIED')
  self.assertEqual(result['funding_event_scope']['reported_dates'],[])
 def test_mixed_long_paragraph_can_keep_later_china_event_window(self):
  query='中国AI Agent近两年融资';resolved=resolve_topics(query)
  row={'source_article_id':'fixture','source_version':1,'title':'融资综述','url':'https://example.org/x','resolved_topics':resolved['resolved_topics']}
  text='2024年1月，美国AI Agent公司完成融资，这是历史背景。'+('背景信息不涉及具体事件。'*60)+'2025年7月，中国AI Agent公司完成亿元融资，本轮资金用于技术研发及智能体客户服务，披露了本年度商业计划。'
  items=r.extract_evidence(row,{'paragraphs':[{'id':'p1','text':text}]},resolved['terms'],focus_terms=r._query_focus_terms(query),focus_query=query,funding_window={'start':'2025-01-01','end':'2026-11-12'})
  self.assertTrue(items)
  self.assertTrue(all('2025年7月' in e['evidence_excerpt'] and '2024年1月' not in e['evidence_excerpt'] and '美国' not in e['evidence_excerpt'] for e in items))
 def test_actual_funding_expression_kept(self):
  body={'paragraphs':[{'id':'p1','text':'中国企业级AI Agent初创公司宣布完成1亿元A轮融资，由本地投资机构领投，本轮资金用于技术研发及客户服务。'}]}
  self.assertTrue(self.extract('中国AI Agent初创企业融资',body))
 def test_excluded_footer_cannot_reenter_search_quotes(self):
  body={'url':'https://finance.sina.com.cn/tech/x','paragraphs':[
    {'id':'p1','text':'本段介绍正常的产业资料，不包含目标检索关键词。'},
    {'id':'p2','text':'海量资讯、精准解读，尽在新浪财经APP'},
    {'id':'p3','text':'AI for Science 模型技术路线报告免费课程，推荐下载商业化研究培训资料，了解相关客户介绍。'}]}
  self.assertEqual(self.extract('AI for Science技术路线与产业化',body),[])
  self.assertEqual([p['id'] for p in r._paragraphs(body)],['p1'])
  self.assertEqual(r._paragraphs(body)[0]['index'],0)
 def test_footer_words_on_other_host_do_not_truncate_body(self):
  body={'url':'https://example.org/research','paragraphs':[
   {'id':'p1','text':'海量资讯、精准解读，尽在新浪财经APP'},
   {'id':'p2','text':'AI for Science 的模型架构研究采用明确技术方法，报告指出产业化仍然存在若干限制与适用条件。'}]}
  self.assertTrue(self.extract('AI for Science技术路线',body))
  self.assertEqual(r._paragraphs(body)[1]['id'],'p2')
  self.assertEqual(r._paragraphs(body)[1]['index'],1)
 def test_legacy_topic_dictionary_gets_language_equivalent_without_mutation(self):
  topic=next(t for t in DEFAULT_TOPICS if t['topic_id']=='ai_for_science');before=list(topic['english_terms'])
  resolved=resolve_topics('AI for Science技术路线',catalog=[topic])
  self.assertIn('world model of biology',resolved['resolved_topics'][0]['anchor_terms'])
  self.assertEqual(topic['english_terms'],before)
 def test_result_rejection_is_countable_on_candidate_row(self):
  row={'source_article_id':'fixture','source_version':1,'url':'https://example.org/x','source_kind':'official',
       'publisher':'Fixture','title':'Fixture','article_integrity':'TEXT_COMPLETE_ASSETS_PARTIAL'}
  body={'paragraphs':[{'id':'p1','text':'An unrelated ordinary biography with no relevant technical method or quantitative findings.'}]}
  with patch.object(r,'_body',return_value=body),patch.object(r,'_claim_rows',return_value=([],[])):
   self.assertIsNone(r._result(None,row,resolve_topics('AI for Science技术路线'),([],[],[]),{'query':'AI for Science技术路线'}))
  self.assertEqual(row['_reference_rejection'],'NO_DIRECT_PASSAGE_FOR_QUERY_FOCUS')
 def test_internal_archive_scope_metadata_is_read_but_never_projected(self):
  conn=MagicMock();conn.execute.return_value.fetchone.return_value={'content_hash':'hash',
   'document':{'metadata':{'public_response_path':'D:/SECRET/archive.html','response_sha256':'privatearchivehash','response_encoding':'utf-8'},
    'paragraphs':[{'id':'p1','text':'RSI技术路线使用模型架构与验证器闭环，文章明确介绍了技术设计方法及其适用限制。'}]}}
  row={'id':'fixture','source_article_id':'fixture','source_version':1,'url':'https://example.org/fixture',
       'source_kind':'official','publisher':'Fixture','title':'RSI研究','published_at':'2026-01-01',
       'created_at':'2026-01-02','article_integrity':'TEXT_COMPLETE_ASSETS_PARTIAL','body_complete':True,'record_type':'ARTICLE'}
  body=r._body(conn,row)
  sql=conn.execute.call_args[0][0]
  for key in ('public_response_path','response_sha256','response_encoding'):self.assertIn(key,sql)
  self.assertEqual(body['url'],row['url'])
  with patch.object(r,'_body',return_value=body),patch.object(r,'_claim_rows',return_value=([],[])):
   result=r._result(None,row,resolve_topics('RSI技术路线'),([],[],[]),{'query':'RSI技术路线','response_mode':'compact'})
  self.assertNotIn('SECRET',json.dumps(result));self.assertNotIn('privatearchivehash',json.dumps(result))
 def test_same_body_groups_sources_without_factual_upgrade(self):
  rows=[{'id':str(i),'source_article_id':str(i),'url':'https://example.org/'+str(i),'title':'RSI标题',
         'search_excerpt':'RSI architecture','body_complete':True,'content_hash':'same' if i<2 else 'different'} for i in range(3)]
  conn=MagicMock()
  def execute(sql,args=None):
   result=MagicMock()
   if 'FROM verified_entities' in sql:result.fetchall.return_value=[]
   else:result.fetchall.return_value=rows
   result.fetchone.return_value={'indexed_documents':3,'current_documents':3}
   return result
  conn.execute.side_effect=execute
  @contextmanager
  def read():yield conn
  def item(c,row,*args):return {'article_id':row['source_article_id'],'title':row['title'],'source_url':row['url'],
    'body_complete':True,'publisher':'Fixture','published_at':'2026-01-01','source_type':'OFFICIAL_WEBSITE'}
  with patch.object(r,'_read',read),patch.object(r,'list_topics',return_value=DEFAULT_TOPICS),patch.object(r,'_context',return_value=([],[],[])),patch.object(r,'_result',side_effect=item):
   result=r.search_local({'query':'RSI','limit':20})
  self.assertEqual(result['total_results'],2)
  first=result['results'][0]
  self.assertEqual(len(first['same_body_sources']),1)
  self.assertTrue(first['independent_evidence_not_implied'])
  self.assertEqual(first['same_title_group']['basis'],'NORMALIZED_TITLE_ONLY_NOT_PROOF_OF_SAME_ORIGIN')

if __name__=='__main__':unittest.main()

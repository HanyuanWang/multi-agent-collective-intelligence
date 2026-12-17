import unittest,copy
import corpus_review as r

class CorpusTests(unittest.TestCase):
 def setUp(self):
  self.inputs=[{'note':{'note_id':'test-only','body':'某企业完成一轮融资。'},'targets':[{'key':'a','kind':'technology','value':'测试'}]}]
  self.src={'s':{'id':'s','url':'https://www.chinaventure.com.cn/test','source_type':'corpus_public_html','content':'某企业宣布完成本轮融资并发布新产品。'}}
  self.out={'notes':[{'note_id':'test-only','body_completely_reviewed':True,'no_checkable_fact':False,'checks':[{'key':'a','verdict':'SUPPORTED','reason':'原文明确披露该项事实。','evidence':[{'source_id':'s','quote':'某企业宣布完成本轮融资'}]}],'unmodeled_claims':[],'explanation':'已比对正文与实际外部原文，其他字段没有扩展。'}]}
 def test_real_contiguous_source_required(self):
  self.out['notes'][0]['checks'][0]['evidence'][0]['quote']='模型凭记忆编造的来源文字'
  with self.assertRaisesRegex(ValueError,'SOURCE_QUOTE'):r.validate(self.out,self.inputs,self.src)
 def test_no_field_omissions(self):
  self.out['notes'][0]['checks']=[]
  with self.assertRaisesRegex(ValueError,'TARGET_COVERAGE'):r.validate(self.out,self.inputs,self.src)
 def test_no_false_full_body_completion(self):
  self.out['notes'][0]['body_completely_reviewed']=False
  with self.assertRaisesRegex(ValueError,'FULL_BODY_NOT'):r.validate(self.out,self.inputs,self.src)
 def test_quote_offsets_use_original_not_excerpt(self):
  originals=copy.deepcopy(self.src);originals['s']['content']='前文。'*50+self.src['s']['content']
  out=r.validate(self.out,self.inputs,self.src,originals)[0][0]
  self.assertEqual(out['checks'][0]['evidence'][0]['char_start'],150)
 def test_unknown_source_is_not_formal_verification(self):
  self.src['s']['url']='https://unconfirmed-source.example/test'
  out=r.validate(self.out,self.inputs,self.src)
  self.assertEqual(out[0][0]['checks'][0]['verdict'],'UNVERIFIED')
  self.assertEqual(out[0][1],'reviewed_with_gaps')
 def test_search_summary_without_fetched_source_rejected(self):
  with self.assertRaisesRegex(ValueError,'SOURCE_QUOTE'):r.validate(self.out,self.inputs,{})
 def test_no_source_means_gap_not_verified(self):
  field=self.out['notes'][0]['checks'][0];field['verdict']='UNVERIFIED';field['evidence']=[]
  self.assertEqual(r.validate(self.out,self.inputs,{})[0][1],'reviewed_with_gaps')
 def test_missing_claim_requires_original_note_span(self):
  self.out['notes'][0]['unmodeled_claims']=[{'note_quote':'编造的笔记原文'}]
  with self.assertRaisesRegex(ValueError,'NOTE_QUOTE'):r.validate(self.out,self.inputs,self.src)
 def test_valuation_is_not_funding_amount(self):
  self.inputs[0]['targets'][0].update(key='event:fake:amount_text',kind='funding',value='1亿美元')
  self.out['notes'][0]['checks'][0]['key']='event:fake:amount_text'
  self.src['s']['content']='某企业valuation $100M但未披露融资金额。'
  self.out['notes'][0]['checks'][0]['evidence'][0]['quote']=self.src['s']['content']
  self.assertEqual(r.validate(self.out,self.inputs,self.src)[0][0]['checks'][0]['verdict'],'UNVERIFIED')
 def test_completed_search_and_review_remain_different(self):
  self.assertNotIn('ready_review',r.TERMINAL)
  self.assertNotIn('fetch_sources',r.TERMINAL)
  self.assertNotIn('needs_attention',r.TERMINAL)
 def test_existing_open_amount_conflict_cannot_be_cleared_by_model(self):
  self.inputs[0]['targets'][0]['key']='research:claim'
  self.inputs[0]['existing_open_conflicts']=[{'id':'existing-case','claim_id':'claim'}]
  self.out['notes'][0]['checks'][0]['key']='research:claim'
  out=r.validate(self.out,self.inputs,self.src)
  self.assertEqual(out[0][1],'reviewed_conflicted')
  self.assertEqual(out[0][0]['checks'][0]['verdict'],'CONFLICTED')

class BatchAndScopeTests(unittest.TestCase):
 def test_subscription_usage_limit_stops_requests_without_blame_on_notes(self):
  self.assertTrue(r.rate_limited(ValueError('ChatGPT 未完成生成：subscription_sharing_usage_limit_exceeded')))
  self.assertTrue(r.rate_limited(ValueError('HTTP 429')))
  self.assertFalse(r.rate_limited(ValueError('INVENTED_OR_NONCONTIGUOUS_SOURCE_QUOTE')))
 def test_collect_small_ready_jobs_before_model_call(self):
  self.assertFalse(r.review_batch_ready(1,3,8,20))
  self.assertTrue(r.review_batch_ready(4,0,32,45))
 def test_large_note_or_bounded_wait_can_proceed(self):
  self.assertTrue(r.review_batch_ready(1,3,65,5))
  self.assertTrue(r.review_batch_ready(1,3,8,181))
  self.assertFalse(r.review_batch_ready(0,0,0,900))
 def test_registered_shareholder_is_not_funding_participant(self):
  t=CorpusTests();t.setUp()
  t.inputs[0]['targets'][0].update(key='event:test:investors',kind='funding',value=['王慧文'])
  t.out['notes'][0]['checks'][0]['key']='event:test:investors'
  quote='公司发生工商变更，新增股东王慧文，注册资本增至约121万元。'
  t.src['s']['content']=quote;t.out['notes'][0]['checks'][0]['evidence'][0]['quote']=quote
  self.assertEqual(r.validate(t.out,t.inputs,t.src)[0][0]['checks'][0]['verdict'],'UNVERIFIED')
 def test_explicit_funding_with_registry_news_is_not_suppressed(self):
  self.assertFalse(r.shareholder_only('公司宣布完成A轮融资，甲资本领投；另有工商变更。'))
 def test_false_extraction_targets_can_end_as_no_facts_after_full_review(self):
  t=CorpusTests();t.setUp();t.out['notes'][0]['no_checkable_fact']=True
  field=t.out['notes'][0]['checks'][0];field['verdict']='EXTRACTION_ERROR';field['evidence']=[]
  self.assertEqual(r.validate(t.out,t.inputs,{})[0][1],'reviewed_no_facts')
 def test_real_but_unverified_fact_cannot_be_hidden_as_no_facts(self):
  t=CorpusTests();t.setUp();t.out['notes'][0]['no_checkable_fact']=True
  field=t.out['notes'][0]['checks'][0];field['verdict']='UNVERIFIED';field['evidence']=[]
  with self.assertRaisesRegex(ValueError,'EXISTING_CHECKABLE_CLAIMS'):r.validate(t.out,t.inputs,{})
 def test_title_evidence_must_be_identified_as_title(self):
  t=CorpusTests();t.setUp();t.inputs[0]['note']['title']='某公司完成亿元融资'
  claim={'note_quote':'某公司完成亿元融资','note_locator':'title','statement':'标题融资候选','verdict':'UNVERIFIED','reason':'尚缺相同融资事件的可靠外部原文。','evidence':[]}
  t.out['notes'][0]['unmodeled_claims']=[claim]
  self.assertEqual(r.validate(t.out,t.inputs,t.src)[0][1],'reviewed_with_gaps')
  claim.pop('note_locator')
  with self.assertRaisesRegex(ValueError,'NOTE_QUOTE'):r.validate(t.out,t.inputs,t.src)
 def test_long_paper_keeps_late_benchmark_evidence(self):
  inputs=[{'events':[],'research':[{'statement':'SWE-bench Verified 78.5%'}]}]
  text='introduction '*3000+'SWE-bench Verified 78.5% on the held-out set. '+'discussion '*3000
  part=r.compact_source({'content':text},inputs)
  self.assertIn('SWE-bench Verified 78.5%',part)
  self.assertLessEqual(len(part),14000)
 def test_internal_unknown_is_not_a_source_conflict(self):
  t=CorpusTests();t.setUp();t.inputs[0]['targets'][0].update(key='event:test:status',kind='funding',value='unknown')
  t.out['notes'][0]['checks'][0].update(key='event:test:status',verdict='CONFLICTED')
  checked=r.validate(t.out,t.inputs,t.src)[0]
  self.assertEqual(checked[0]['checks'][0]['verdict'],'EXTRACTION_ERROR')
  self.assertNotEqual(checked[1],'reviewed_conflicted')
 def test_yuan_unit_does_not_establish_currency(self):
  t=CorpusTests();t.setUp();t.inputs[0]['targets'][0].update(key='event:test:currency',kind='funding',value='元')
  t.out['notes'][0]['checks'][0]['key']='event:test:currency'
  self.assertEqual(r.validate(t.out,t.inputs,t.src)[0][0]['checks'][0]['verdict'],'EXTRACTION_ERROR')
 def test_joined_excerpts_cannot_be_cited_as_one_original_span(self):
  t=CorpusTests();t.setUp();q='第一段真实原文。[非连续原文摘录分隔]第二段真实原文。'
  t.src['s']['content']=q;t.out['notes'][0]['checks'][0]['evidence'][0]['quote']=q
  with self.assertRaisesRegex(ValueError,'NONCONTIGUOUS_JOIN'):r.validate(t.out,t.inputs,t.src)
 def test_cross_language_investor_alias_needs_evidence(self):
  t=CorpusTests();t.setUp();t.inputs[0]['targets'][0].update(key='event:test:investors',kind='funding',value=['渶策资本'])
  t.out['notes'][0]['checks'][0]['key']='event:test:investors'
  q='INCE Capital continued to invest in this Series B financing.'
  t.src['s']['content']=q;t.out['notes'][0]['checks'][0]['evidence'][0]['quote']=q
  z=r.validate(t.out,t.inputs,t.src)[0][0]['checks'][0]
  self.assertEqual(z['verdict'],'UNVERIFIED')
  self.assertEqual(z['unresolved_investor_names'],['渶策资本'])
 def test_source_original_investor_name_is_preserved(self):
  t=CorpusTests();t.setUp();t.inputs[0]['targets'][0].update(key='event:test:investors',kind='funding',value=['INCE Capital'])
  t.out['notes'][0]['checks'][0]['key']='event:test:investors'
  t.src['s']['source_type']='investor_statement' # This case tests a primary announcement.
  q='INCE Capital continued to invest in this Series B financing.'
  t.src['s']['content']=q;t.out['notes'][0]['checks'][0]['evidence'][0]['quote']=q
  self.assertEqual(r.validate(t.out,t.inputs,t.src)[0][0]['checks'][0]['verdict'],'SUPPORTED')
 def test_orthographic_forms_do_not_require_invented_entity_alias(self):
  self.assertEqual(r.name_literal('啟賦資本'),r.name_literal('启赋资本'))
  self.assertNotEqual(r.name_literal('INCE Capital'),r.name_literal('启明创投'))

class PerNoteIsolationTests(unittest.TestCase):
 def setUp(self):
  t=CorpusTests();t.setUp();self.src=t.src
  self.inputs=[copy.deepcopy(t.inputs[0]),copy.deepcopy(t.inputs[0])]
  self.inputs[1]['note']['note_id']='test-only-two'
  self.answer={'notes':[copy.deepcopy(t.out['notes'][0]),copy.deepcopy(t.out['notes'][0])]}
  self.answer['notes'][1]['note_id']='test-only-two'
 def test_one_bad_quote_does_not_discard_other_complete_note(self):
  self.answer['notes'][1]['checks'][0]['evidence'][0]['quote']='不存在的引用，禁止根据记忆编造'
  valid,failed=r.validate_independently(self.answer,self.inputs,self.src,self.src)
  self.assertEqual([z[0]['note_id'] for z in valid],['test-only'])
  self.assertEqual(set(failed),{'test-only-two'})
  self.assertIn('SOURCE_QUOTE',failed['test-only-two'])
 def test_missing_or_duplicate_note_isolated(self):
  self.answer['notes'].append(copy.deepcopy(self.answer['notes'][1]))
  valid,failed=r.validate_independently(self.answer,self.inputs,self.src,self.src)
  self.assertEqual(len(valid),1);self.assertEqual(set(failed),{'test-only-two'})
 def test_original_response_stays_immutable_for_audit(self):
  before=copy.deepcopy(self.answer)
  r.validate_independently(self.answer,self.inputs,self.src,self.src)
  self.assertEqual(self.answer,before)
 def test_one_database_failure_keeps_other_committed_result(self):
  from unittest.mock import patch,MagicMock
  jobs=[{'note_id':x['note']['note_id'],'id':i,'input_snapshot':x} for i,x in enumerate(self.inputs)]
  fake=MagicMock();fake.__enter__.return_value=fake
  with patch.object(r.s,'db',return_value=fake),patch.object(r,'commit_review_result',side_effect=['persisted-real-result-id',RuntimeError('simulated test transaction failure')]) as commit:
   out=r.persist_review_response('test-attempt',jobs,{'answer':self.answer,'call_id':'test-only-call'},self.src,self.src)
  self.assertEqual(commit.call_count,2);self.assertEqual(out['notes'],1);self.assertEqual(out['failed_notes'],1)
  self.assertEqual(out['status'],'per_note_review_persisted_with_failures')

if __name__=='__main__':unittest.main()

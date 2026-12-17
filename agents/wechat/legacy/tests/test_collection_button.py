import unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
import wi_collection_ui as c
SAMPLE="共 1 条，当前第 1/1 页\n## 1. RSI综述：机制比较\n\n- id：sample-id\n- 公众号：测试账号\n- 发布时间：2026-01-02 12:00:00\n- 原文链接：https://mp.weixin.qq.com/s?__biz=sample&mid=1&idx=1&sn=a\n\n正文仅用于离线测试，不写入生产数据库。"
class CollectionTests(unittest.TestCase):
 def test_keyword_boundaries(self):
  self.assertFalse(c.keyword_matches('University研究','','RSI'))
  self.assertTrue(c.keyword_matches('Agent RSI综述','','RSI综述'))
  self.assertFalse(c.keyword_matches('RSI融资','','RSI综述'))
  self.assertTrue(c.keyword_matches('融资报道','RSI综述','RSI综述','body'))
  self.assertTrue(c.keyword_matches('自进化模型','','RSI、自进化模型'))
 def test_existing_hit_is_visible_without_overwrite(self):
  c.STOP.clear();updates=[]
  run={'id':'offline','payload':{'account_ids':['w'],'max_calls':1,'keyword':'RSI综述','match_scope':'title','start_date':'2026-01-01','end_date':'2026-01-03'},'checkpoint':{},'result':{}}
  ac={'matched_name':'测试账号','biz':'sample'}
  with tempfile.TemporaryDirectory() as tmp,patch.object(c.db,'ROOT',Path(tmp)),patch.object(c.db,'one',side_effect=[ac,None,{'id':'old','integrity_status':'FULL_VERIFIED'}]),patch.object(c.db,'save_article') as save,patch.object(c,'request',return_value=SAMPLE) as fetch,patch.object(c,'update',side_effect=lambda rid,**kw:updates.append(json.loads(json.dumps(kw)))):
   c.execute(run);save.assert_not_called();self.assertTrue(fetch.call_args.args[0]['excludeContent'])
  results=[x['result'] for x in updates if 'result' in x]
  self.assertTrue(any(x.get('progress',{}).get('phase')=='FETCHING' for x in results))
  last=results[-1];self.assertEqual(last['existing_articles'],1);self.assertEqual(last['new_articles'],0);self.assertEqual(last['hits'][0]['title'],'RSI综述：机制比较');self.assertTrue(any(x.get('status')=='COMPLETED' for x in updates))
 def test_unrelated_result_is_not_saved(self):
  c.STOP.clear();updates=[];run={'id':'offline-filter','payload':{'account_ids':['w'],'max_calls':1,'keyword':'另一主题','match_scope':'title','start_date':'2026-01-01','end_date':'2026-01-03'},'checkpoint':{},'result':{}}
  with tempfile.TemporaryDirectory() as tmp,patch.object(c.db,'ROOT',Path(tmp)),patch.object(c.db,'one',side_effect=[{'matched_name':'测试账号','biz':'sample'},None]),patch.object(c.db,'save_article') as save,patch.object(c,'request',return_value=SAMPLE),patch.object(c,'update',side_effect=lambda rid,**kw:updates.append(json.loads(json.dumps(kw)))):
   c.execute(run);save.assert_not_called()
  final=[x['result'] for x in updates if 'result' in x][-1];self.assertEqual(final['filtered'],1);self.assertEqual(final['matched'],0)

 def test_body_admission(self):
  for text in ('','RSI综述','暂无正文','https://example.com','摘要：这是摘要'):
   self.assertIsNotNone(c.body_admission_reason('RSI综述',text))
  self.assertIsNone(c.body_admission_reason('RSI综述','文章实际正文内容，完整性另行核验。'))
 def test_empty_body_skips_write_and_advances_checkpoint(self):
  c.STOP.clear();updates=[]
  run={'id':'offline-empty','payload':{'account_ids':['w'],'max_calls':1,'keyword':'RSI综述','match_scope':'title','start_date':'2026-01-01','end_date':'2026-01-03'},'checkpoint':{},'result':{}}
  sample=SAMPLE.split('正文仅用于')[0]
  with tempfile.TemporaryDirectory() as tmp,patch.object(c.db,'ROOT',Path(tmp)),patch.object(c.db,'one',side_effect=[{'matched_name':'测试账号','biz':'sample'},None]),patch.object(c.db,'save_article') as save,patch.object(c,'request',return_value=sample),patch.object(c,'update',side_effect=lambda rid,**kw:updates.append(json.loads(json.dumps(kw)))):
   c.execute(run);save.assert_not_called()
  final=[x['result'] for x in updates if 'result' in x][-1]
  self.assertEqual(final['skipped_no_body'],1);self.assertEqual(final['new_articles'],0)
  self.assertTrue(any(x.get('status')=='COMPLETED' for x in updates))

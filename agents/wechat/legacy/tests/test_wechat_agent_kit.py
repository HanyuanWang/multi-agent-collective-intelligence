import unittest
from unittest.mock import patch
import wi_wechat_agent_kit as kit
import wi_db as db
import wi_channels as ch

class KitTests(unittest.TestCase):
 def test_original_syntax_not_discovery_redirect(self):
  self.assertIsNone(kit.original_url_candidate('https://weixin.sogou.com/link?url=hello'))
  self.assertIsNone(kit.original_url_candidate('https://mp.weixin.qq.com.evil.test/s/abcdefgh'))
  self.assertIsNone(kit.original_url_candidate('https://user:secret@mp.weixin.qq.com/s/abcdefgh'))
  self.assertIsNone(kit.original_url_candidate('https://mp.weixin.qq.com/'))
  self.assertEqual(kit.original_url_candidate('https://mp.weixin.qq.com/s/abcdefgh?token=secret'),'https://mp.weixin.qq.com/s/abcdefgh')
 def test_search_is_metadata_even_contentavailable_flag(self):
  raw={'articles':[{'id':'1','title':'A','url':'https://mp.weixin.qq.com/s/abcdefgh','originalUrl':'https://mp.weixin.qq.com/s/abcdefgh','contentAvailable':True}]}
  rows=kit._normalize_search(raw)
  self.assertTrue(rows[0]['metadata_only']);self.assertFalse(rows[0]['body_complete'])
  self.assertEqual(rows[0]['original_url_status'],'UNFETCHED_CANDIDATE')
 def test_dedup_and_no_original_promotion(self):
  row={'title':'A','url':'https://weixin.sogou.com/link?a=1','originalUrl':'https://elsewhere.example/post'}
  rows=kit._normalize_search({'articles':[row,row]})
  self.assertEqual(len(rows),1);self.assertIsNone(rows[0]['original_url'])
 def test_local_never_consumes_network_budget(self):
  with patch.object(kit,'_admit') as admit,patch.object(kit,'_execute',return_value=({'success':True,'data':{'articles':[]}},{})):
   r=kit.search_wechat_articles('AI Agent',filters={'scope':'local'})
  admit.assert_not_called();self.assertFalse(r['network_requested'])
 def test_caps_query_never_calls_cli(self):
  with patch.object(kit,'_execute') as execute:
   with self.assertRaises(ValueError):kit.search_wechat_articles('AI',limit=101)
   with self.assertRaises(ValueError):kit.search_wechat_articles('--account evil')
  execute.assert_not_called()
 def test_cross_channel_host_pause_prevents_any_call(self):
  hold={'state':'AUTH_REQUIRED','reason':'captcha pending','retry_at':None,'evidence':{}}
  with patch.object(db,'rows',return_value=[hold]),patch.object(ch,'consume_request') as consume:
   with self.assertRaises(ch.ChannelBlocked):kit._admit('article_search','https://weixin.sogou.com/weixin')
  consume.assert_not_called()
 def test_soft_captcha_warning_is_not_success(self):
  p={'success':True,'data':{'articles':[],'warnings':['Global discovery degraded: Sogou requires browser verification.']}}
  with patch.object(ch,'set_state') as state:
   with self.assertRaises(ch.ChannelBlocked) as err:kit._observe(p,{'evidence_path':'D:/receipt.json'},'article_search','https://weixin.sogou.com/weixin')
  self.assertEqual(err.exception.channel_state,'AUTH_REQUIRED');self.assertEqual(state.call_args.kwargs['host'],'weixin.sogou.com')
 def test_429_no_invented_retry_after(self):
  with patch.object(ch,'set_state') as state:
   with self.assertRaises(ch.ChannelBlocked) as err:kit._observe({'success':False,'code':'SOURCE_UNAVAILABLE','error':'HTTP 429'},{},'article_search','https://weixin.sogou.com/weixin')
  self.assertEqual(err.exception.channel_state,'RATE_LIMITED');self.assertIsNone(err.exception.retry_at)
 def test_error_json_after_node_warning(self):
  result=kit._json_error('ExperimentalWarning: SQLite\n{"success":false,"code":"CAPTCHA_REQUIRED","error":"verify"}\n')
  self.assertEqual(result['code'],'CAPTCHA_REQUIRED')
 def test_beijing_calendar_bounds(self):
  values=kit._bounds({'start_date':'2026-08-01','end_date':'2026-08-15'})
  self.assertEqual(values,['--after','2026-08-01T00:00:00+08:00','--before','2026-08-15T23:59:59.999+08:00'])
  with self.assertRaises(ValueError):kit._bounds(('2026-09-01','2026-08-01'))
 def test_read_never_fetches_discovery_link(self):
  with patch.object(kit,'_admit') as admit:
   with self.assertRaises(ValueError):kit.read_wechat_article('https://weixin.sogou.com/link?id=1')
  admit.assert_not_called()
 def test_feed_requires_verified_existing_source(self):
  with patch.object(db,'one',return_value={'kind':'rss','capabilities':{}}),patch.object(kit,'_admit') as admit:
   with self.assertRaises(kit.KitError):kit.sync_authorized_feed('source-id')
  admit.assert_not_called()
 def test_private_urls_are_redacted(self):
  data=kit._clean({'cookie':'secret','url':'https://example.org/rss?token=SECRET&api_key=SECRET&auth=SECRET&year=2025','text':'Bearer SECRET'})
  self.assertNotIn('cookie',data);self.assertNotIn('SECRET',str(data));self.assertIn('year=2025',data['url'])

 def test_read_verification_error_freezes_channel(self):
  payload={'success':False,'code':'RATE_LIMITED','error':'WeChat returned a verification or rate-limit page','needsUserAction':True}
  with patch.object(kit,'_admit'),patch.object(kit,'_execute',return_value=(payload,{'evidence_path':'D:/fixture.json'})),patch.object(ch,'set_state') as state:
   with self.assertRaises(ch.ChannelBlocked) as err:kit.read_wechat_article('https://mp.weixin.qq.com/s/abcdefgh')
  self.assertEqual(err.exception.channel_state,'AUTH_REQUIRED')
  self.assertEqual(state.call_args.kwargs['host'],'mp.weixin.qq.com')
 def test_read_preserves_publisher_from_source_metadata(self):
  payload={'success':True,'data':{'article':{'id':'fixture-only','title':'Fixture','canonicalUrl':'https://mp.weixin.qq.com/s/abcdefgh','contentHtml':'<p>Fixture body</p>'},'sources':[{'metadata':{'accountName':'Fixture account'}}]}}
  with patch.object(kit,'_admit'),patch.object(kit,'_execute',return_value=(payload,{})):
   result=kit.read_wechat_article('https://mp.weixin.qq.com/s/abcdefgh')
  self.assertEqual(result['article']['publisher'],'Fixture account')
  self.assertFalse(result['article']['body_complete'])

if __name__=='__main__':unittest.main()

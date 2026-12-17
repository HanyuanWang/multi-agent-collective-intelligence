"""Isolated feed permission/quality boundaries; no production feed data."""
import unittest
from unittest.mock import patch
import wi_db as db
import wi_channels as channels
import wi_wechat_agent_kit as kit
import wi_reference_feed as feed

class FeedTests(unittest.TestCase):
 def source(self):
  return {'id':'fixture-only','name':'fixture feed','kind':'rss','url':'https://example.org/verified-feed','enabled':True,'store_content':True,
    'capabilities':{'feed_verified':True,'subscription_authorized':True,'content_storage_authorized':True,'content_storage_rights_basis':'unit fixture only'}}
 def test_unverified_source_is_rejected(self):
  source=self.source();source['capabilities']['feed_verified']=False
  with patch.object(db,'one',return_value=source):
   with self.assertRaises(feed.ReferenceError) as err:feed._source('fixture-only')
  self.assertEqual(err.exception.code,'FEED_AUTHORIZATION_REQUIRED')
 def test_missing_storage_authorization_never_queues(self):
  source=self.source();source['capabilities'].pop('content_storage_authorized')
  with patch.object(feed,'_source',return_value=source),patch.object(db,'connection') as connect:
   with self.assertRaises(feed.ReferenceError) as err:feed.enqueue_feed_sync({'client_id':'fixture','scopes':['refresh']},None,'fixture-only')
  connect.assert_not_called();self.assertEqual(err.exception.code,'FEED_STORAGE_AUTHORIZATION_REQUIRED')
 def test_missing_refresh_scope_never_queues(self):
  with patch.object(feed,'_source',return_value=self.source()),patch.object(db,'connection') as connect:
   with self.assertRaises(feed.ReferenceError) as err:feed.enqueue_feed_sync({'client_id':'fixture','scopes':['read']},None,'fixture-only')
  connect.assert_not_called();self.assertEqual(err.exception.code,'SCOPE_REQUIRED')
 def test_tool_cache_storage_also_requires_permission(self):
  source=self.source();source['capabilities'].pop('content_storage_rights_basis')
  with patch.object(db,'one',return_value=source),patch.object(kit,'_admit') as admit,patch.object(kit,'_execute') as execute:
   with self.assertRaises(kit.KitError) as err:kit.sync_authorized_feed('fixture-only')
  admit.assert_not_called();execute.assert_not_called();self.assertEqual(err.exception.code,'FEED_STORAGE_AUTHORIZATION_REQUIRED')
 def test_feed_body_is_partial_and_not_original(self):
  item={'id':'fixture-only','canonical_url':'https://mp.weixin.qq.com/s/Fixture12345','title':'Fixture only','content_html':'<p>First literal paragraph from a feed.</p><p>Second literal paragraph from a feed.</p>'}
  doc=feed._document(item,self.source(),{},True)
  self.assertEqual(doc['source_kind'],'authorized_feed');self.assertEqual(doc['integrity_status'],'PARTIAL_CONTENT')
  self.assertFalse(doc['analysis_allowed']);self.assertFalse(doc['metadata']['reference_body_read'])
  self.assertFalse(doc['metadata']['reference_export_allowed']);self.assertNotIn('wechat_biz',doc['metadata'])
 def test_feed_summary_never_becomes_body(self):
  item={'id':'fixture-only','canonical_url':'https://example.org/article','title':'Fixture only','summary':'This summary is not an article body.'}
  doc=feed._document(item,self.source(),{},True)
  self.assertEqual(doc['integrity_status'],'TITLE_ONLY');self.assertEqual(doc['paragraphs'],[])
  self.assertEqual(doc['markdown'],'')
 def test_source_id_is_not_a_submitted_url(self):
  with patch.object(db,'one',return_value=None):
   with self.assertRaises(feed.ReferenceError):feed._source('https://example.org/arbitrary-feed')

class RobotsGuardTests(unittest.TestCase):
 def test_robots_redirect_inherits_other_channel_hold(self):
  import wi_acquisition as acquire
  hold={'state':'AUTH_REQUIRED','reason':'held in another channel','retry_at':None,'evidence':{}}
  def robots(url,admission_check):admission_check('https://held.example/robots.txt')
  with patch.object(db,'rows',side_effect=[[],[hold]]),patch.object(channels,'consume_request') as consume,patch.object(acquire,'_check_robots',side_effect=robots):
   with self.assertRaises(channels.ChannelBlocked):kit._admit('article_search','https://allowed.example/search')
  consume.assert_not_called()
 def test_robots_disallow_has_receipt_and_no_target_debit(self):
  import wi_acquisition as acquire
  with patch.object(db,'rows',return_value=[]),patch.object(channels,'consume_request') as consume,patch.object(acquire,'_check_robots',side_effect=acquire.AccessRestricted('robots disallowed path')):
   with self.assertRaises(kit.KitError) as err:kit._admit('article_search','https://fixture.invalid/search')
  consume.assert_not_called();self.assertEqual(err.exception.code,'ROBOTS_DISALLOWED')
  self.assertFalse(err.exception.receipt['search_request_sent']);self.assertFalse(err.exception.receipt['cli_started'])

if __name__=='__main__':unittest.main()

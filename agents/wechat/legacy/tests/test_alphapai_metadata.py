"""Offline invariants only; no fixture is written to production tables."""
import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2]/'.local-deps')]
import wi_alphapai as a
class AlphaMetadataTests(unittest.TestCase):
    def setUp(self):
        gate=patch.object(a,'body_batch_gate',return_value=None)
        gate.start();self.addCleanup(gate.stop)
    def test_response_body_is_not_retained(self):
        sample="共 1 条，当前第 1/1 页\n## 1. test\n\n- id：RAR001\n- 公众号：机器之心\n- 发布时间：2026-01-03 12:00:00\n- 原文链接：https://mp.weixin.qq.com/s?__biz=abc&mid=1&idx=1&sn=z\n\nPRIVATE_BODY_NOT_TO_STORE"
        items,counts=a.metadata(sample)
        self.assertEqual(counts,[1,1,1])
        self.assertNotIn('PRIVATE_BODY',str(items))
        self.assertEqual(set(items[0]),{'provider_article_id','title','account_name','published_at','original_url'})
    def test_biz_and_host_scope(self):
        self.assertTrue(a.permitted('https://mp.weixin.qq.com/s?__biz=abc','abc'))
        self.assertFalse(a.permitted('https://mp.weixin.qq.com.evil.test/s?__biz=abc','abc'))
        self.assertFalse(a.permitted('https://mp.weixin.qq.com/s?__biz=other','abc'))
    def test_dedupe_transport_and_tracking(self):
        self.assertEqual(a.stable('http://mp.weixin.qq.com/s?__biz=abc&mid=1&idx=2&sn=z&scene=0'),a.stable('https://mp.weixin.qq.com/s?idx=2&mid=1&sn=z&__biz=abc'))
    def test_unknown_response_must_not_mark_completed(self):
        with self.assertRaises(ValueError):a.metadata('系统繁忙，请稍后重试')
    def test_existing_fulltext_skips_save(self):
        article={'id':'existing','analysis_allowed':True,'integrity_status':'FULL_VERIFIED'}
        account={'whitelist_id':'w','matched_name':'name','biz':'abc'}
        item={'title':'new title','published_at':'2026-01-03','provider_article_id':'p','original_url':'https://mp.weixin.qq.com/s?__biz=abc&mid=1'}
        with patch.object(a.db,'one',side_effect=[article,{'id':'link'}]),patch.object(a.db,'save_article') as save:
            inserted,new=a.save_link(item,account,{'id':'j'})
            save.assert_not_called();self.assertTrue(inserted);self.assertFalse(new)
    def test_empty_advertised_page_does_not_advance(self):
        job={'id':'j','payload':{'whitelist_id':'w','start_date':'2026-01-01','end_date':'2026-01-31','page':1}}
        account={'whitelist_id':'w','enabled':True,'identity_status':'MATCHED','matched_name':'name','biz':'abc'}
        window={'next_page':1,'state':'RUNNING'}
        with patch.object(a.db,'one',side_effect=[account,window,{'response_metadata':[[],[20,1,1]]}]),patch.object(a,'call') as external,patch.object(a,'queue_window') as queue:
            with self.assertRaises(ValueError):a.history_page(job)
            external.assert_not_called();queue.assert_not_called()
    def test_replay_of_saved_rows_does_not_stall(self):
        job={'id':'j','payload':{'whitelist_id':'w','start_date':'2026-01-01','end_date':'2026-01-31','page':2}}
        account={'whitelist_id':'w','enabled':True,'identity_status':'MATCHED','matched_name':'name','biz':'abc'}
        item={'provider_article_id':'p2','title':'test','account_name':'name','published_at':'2026-01-10','original_url':'https://mp.weixin.qq.com/s?__biz=abc&mid=1'}
        replies=[account,{'next_page':2,'state':'RUNNING'},{'response_metadata':[[item],[60,2,3]]},{'response_metadata':[[{'provider_article_id':'p1'}],[60,1,3]]},{'whitelist_id':'w'}]
        with patch.object(a.db,'one',side_effect=replies),patch.object(a,'save_link',return_value=(False,False)),patch.object(a,'call') as external,patch.object(a,'queue_window') as queue:
            result=a.history_page(job)
            self.assertEqual(result['coverage'],'RUNNING')
            external.assert_not_called();queue.assert_called_once_with(account,'2026-01-01','2026-01-31',3)
if __name__=='__main__':unittest.main()

"""Identity evidence never becomes an invented account or a WeChat fulltext."""
import base64
import copy
import json
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

PROJECT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(PROJECT/'.local-deps'),str(PROJECT/'wechat-intelligence')]
import wi_db as db
import wi_identity as identity
import wi_scope as scope
from wi_acquisition import AccessRestricted,AcquisitionError


def wx_url(identifier='123456',idx=1):
    biz=base64.b64encode(identifier.encode()).decode()
    return f'https://mp.weixin.qq.com/s?__biz={biz}&mid=123&idx={idx}&sn=public'


def member():
    return {'id':'fixture','scope_version':'synthetic','subject':'示例机构','account_name':'示例账号',
            'stable_id':'MP_WXS_123456','official_url':'https://example.org/',
            'snapshot':{'original_rows':[{'url':'https://example.org/','name':'示例机构'}]}}


class IdentityPureTests(unittest.TestCase):
    def test_decodes_only_observed_mp_biz_without_name_guess(self):
        self.assertEqual(identity.stable_id_from_url(wx_url()),'MP_WXS_123456')
        self.assertEqual(identity.stable_id_from_url('https://mp.weixin.qq.com/s/short-token'),'')
        self.assertEqual(identity.stable_id_from_url('https://mp.weixin.qq.com.attacker.example/s?__biz=MTIzNDU2'),'')
        self.assertEqual(identity.stable_id_from_url('https://mp.weixin.qq.com/s?__biz=invalid~'),'')

    def test_explicit_follow_corroborates_only_preexisting_id_on_whitelisted_domain(self):
        html=f'<p>关注微信公众号 <a href="{wx_url()}">示例账号</a></p>'
        result=identity.parse_official_page(html,'https://www.example.org/',member())
        self.assertEqual(result['state'],'CORROBORATED_EXISTING_IDENTITY')
        self.assertFalse(result['basis']['frozen_identity_modified'])
        self.assertTrue(result['observed_links'][0]['existing_stable_id_matches'])

    def test_citation_or_arbitrary_footer_does_not_establish_ownership(self):
        html=f'<footer>本文转载自<a href="{wx_url()}">示例账号</a></footer>'
        result=identity.parse_official_page(html,'https://example.org/',member())
        self.assertEqual(result['state'],'CANDIDATE_LINKS')
        self.assertFalse(result['observed_links'][0]['explicit_follow_or_menu'])

    def test_distant_follow_text_does_not_validate_article_citation(self):
        html='<div>关注官方微信公众号 示例如下</div>'+f'<p>引用 <a href="{wx_url()}">示例账号</a></p>'
        result=identity.parse_official_page(html,'https://example.org/',member())
        self.assertEqual(result['state'],'CANDIDATE_LINKS')

    def test_different_new_id_is_candidate_and_never_assigned(self):
        original=member();before=copy.deepcopy(original)
        result=identity.parse_official_page(f'<p>关注公众号<a href="{wx_url("999999")}">示例账号</a></p>',
                                            'https://example.org/',original)
        self.assertEqual(result['state'],'CANDIDATE_LINKS')
        self.assertEqual(result['observed_links'][0]['observed_stable_id'],'MP_WXS_999999')
        self.assertEqual(original,before)

    def test_unregistered_domain_and_unknown_id_cannot_confirm_identity(self):
        html=f'<p>关注公众号<a href="{wx_url()}">示例账号</a></p>'
        result=identity.parse_official_page(html,'https://another.example/',member())
        self.assertEqual(result['state'],'CANDIDATE_LINKS')
        unresolved=member();unresolved['stable_id']=''
        result=identity.parse_official_page(html,'https://example.org/',unresolved)
        self.assertEqual(result['state'],'CANDIDATE_LINKS')

    def test_qr_only_remains_unresolved_without_ocr(self):
        result=identity.parse_official_page('<p>微信扫码关注</p><img src="/qrcode.png" alt="官方公众号二维码">',
                                            'https://example.org/',member())
        self.assertEqual(result['state'],'QR_ONLY_UNRESOLVED')
        self.assertFalse(result['basis']['qr_decoded'])
        self.assertFalse(result['basis']['qr_observations'][0]['decoded'])

    def test_redirected_unregistered_domain_is_not_an_official_article_source(self):
        result=identity.parse_official_page('<a href="/news/1234.html">被跳转站点文章</a>',
                                            'https://another.example/',member())
        self.assertEqual(len(result['official_article_links']),1)
        self.assertFalse(result['official_article_links'][0]['eligible_for_official_acquisition'])
        self.assertFalse(result['basis']['official_whitelist_domain_matches'])

    def test_all_observed_same_domain_article_links_are_preserved_without_title_filter(self):
        html='<a href="/news/1234.html">年度活动</a><a href="/news/5678.html">访谈</a><a href="/news/1234.html">重复</a>'+\
             '<a href="https://another.example/news/9999.html">外部引用</a>'
        result=identity.parse_official_page(html,'https://example.org/',member())
        self.assertEqual(len(result['official_article_links']),2)
        self.assertTrue(all(row['source_kind']=='official' for row in result['official_article_links']))
        self.assertTrue(all(row['correspondence_to_wechat']=='NOT_ESTABLISHED' for row in result['official_article_links']))

    def test_malformed_link_cannot_poison_all_observations(self):
        html=f'<a href="https://[broken/">bad</a><p>关注公众号<a href="{wx_url()}">示例账号</a></p>'
        self.assertEqual(identity.parse_official_page(html,'https://example.org/',member())['state'],
                         'CORROBORATED_EXISTING_IDENTITY')


class IdentityDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous_schema=db.SCHEMA
        cls.schema='wi_test_'+uuid.uuid4().hex
        db.SCHEMA=cls.schema
        try:
            db.migrate();cls.frozen=scope.freeze_scope()
            cls.member=db.one('SELECT * FROM scope_members WHERE subject=%s',('极客公园',))
        except Exception:
            db.SCHEMA=cls.previous_schema
            raise

    @classmethod
    def tearDownClass(cls):db.SCHEMA=cls.previous_schema

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root_patch=patch.object(db,'ROOT',Path(self.temp.name));self.root_patch.start()
        self.wait_patch=patch.object(identity,'_wait_interval');self.wait_patch.start()
        self.addCleanup(self.root_patch.stop);self.addCleanup(self.wait_patch.stop);self.addCleanup(self.temp.cleanup)

    def job(self):
        return {'id':db.uid(),'payload':{'account_id':self.member['id'],'scope_version':self.frozen['version_id']}}

    def test_seeding_is_idempotent_and_keeps_missing_official_urls_visible(self):
        result=identity.seed_identity_jobs(self.frozen['version_id'])
        first=db.one("SELECT count(*) AS n FROM jobs WHERE kind='source_identity'")['n']
        identity.seed_identity_jobs(self.frozen['version_id'])
        self.assertEqual(first,db.one("SELECT count(*) AS n FROM jobs WHERE kind='source_identity'")['n'])
        self.assertEqual(first,result['website_jobs'])
        self.assertEqual(result['targets'],result['website_jobs']+result['without_official_url'])

    def test_job_saves_evidence_and_queues_official_articles_without_scope_assignment(self):
        page='<p>关注公众号<a href="'+wx_url('1304308441')+'">极客公园</a></p><a href="/news/1234.html">活动盘点</a>'
        response={'url':'https://www.geekpark.net/','body':page.encode(),'text':page,'status_code':200,'content_type':'text/html'}
        before=db.one('SELECT * FROM scope_members WHERE id=%s',(self.member['id'],))
        with patch.object(identity,'_reserve_host_budget'),patch.object(identity,'fetch_public',return_value=response) as fetch:
            result=identity.run_identity_job(self.job())
        fetch.assert_called_once_with(self.member['official_url'],respect_robots=True)
        self.assertEqual(result['delivery_status'],'PARTIAL')
        self.assertEqual(result['wechat_requests_sent'],0)
        self.assertEqual(result['identity_state'],'CORROBORATED_EXISTING_IDENTITY')
        observation=db.one('SELECT * FROM source_identity_observations WHERE id=%s',(result['observation_id'],))
        self.assertTrue(Path(observation['raw_evidence_path']).exists())
        self.assertEqual(observation['raw_evidence_hash'],identity._hash(response['body']))
        queued=db.one('SELECT * FROM jobs WHERE id=%s',(result['official_article_jobs'][0],))
        self.assertEqual(queued['payload']['source_kind'],'official')
        self.assertEqual(queued['payload']['wechat_correspondence'],'NOT_ESTABLISHED')
        after=db.one('SELECT * FROM scope_members WHERE id=%s',(self.member['id'],))
        self.assertEqual(before,after)

    def test_robots_or_access_restriction_is_retained_without_retries_or_fallback(self):
        with patch.object(identity,'_reserve_host_budget'),patch.object(identity,'fetch_public',side_effect=AccessRestricted('robots prohibits access')) as fetch:
            result=identity.run_identity_job(self.job())
        self.assertEqual(result['delivery_status'],'BLOCKED')
        self.assertEqual(result['wechat_requests_sent'],0)
        fetch.assert_called_once()
        observation=db.one('SELECT * FROM source_identity_observations WHERE id=%s',(result['observation_id'],))
        self.assertEqual(observation['state'],'ACCESS_RESTRICTED')
        self.assertFalse(observation['basis']['access_control_bypassed'])

    def test_budget_pause_retains_checkpoint_without_network_or_business_completion(self):
        from wi_runtime import BudgetPaused
        with patch.object(identity,'_reserve_host_budget',side_effect=BudgetPaused('resource limit')),patch.object(identity,'fetch_public') as fetch:
            result=identity.run_identity_job(self.job())
        self.assertEqual(result['delivery_status'],'PAUSED_BUDGET')
        self.assertEqual(result['checkpoint']['url'],self.member['official_url'])
        fetch.assert_not_called()

    def test_mismatched_scope_is_rejected_before_public_fetch(self):
        job=self.job();job['payload']['scope_version']='different-scope'
        with patch.object(identity,'fetch_public') as fetch:
            result=identity.run_identity_job(job)
        self.assertEqual(result['delivery_status'],'FAILED')
        fetch.assert_not_called()


if __name__=='__main__':unittest.main(verbosity=2)

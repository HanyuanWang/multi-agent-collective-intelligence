
"""Boundary checks for citation noise admission; no database or network."""
import copy
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from wi_citation_quality import CITATION_RULE_VERSION, classify_citation
from wi_industry_research import analyze_research, VERSION
from wi_citation_quality_v11 import CITATION_RULE_VERSION as EXTRACTION_CITATION_RULE_VERSION

def row(url,anchor='',quote=None,paragraph=None):
    return {'url':url,'data':{'url':url,'anchor_text':anchor,'quote':quote,'paragraph_id':paragraph,
        'relation':'ARTICLE_REFERENCE_CANDIDATE' if paragraph else 'UNLOCATED_ARTICLE_LINK_CANDIDATE'}}

class CitationQualityTests(unittest.TestCase):
    def test_certain_functional_links_are_removed(self):
        cases=[
            ('https://www.sina.com.cn/contactus.html','联系我们'),
            ('https://example.org/contact','Contact us'),
            ('https://example.org/about-us','About us'),
            ('https://example.org/careers','Careers'),
            ('https://login.sina.com.cn/','登录'),
            ('https://example.org/sign-up','Create account'),
            ('https://example.org/privacy-policy','Privacy policy'),
            ('https://example.org/terms-of-service','Terms of service'),
            ('https://example.org/cookie-policy','Cookie policy'),
            ('https://x.com/intent/tweet?text=example','X'),
            ('https://www.linkedin.com/sharing/share-offsite/?url=https://example.org','Share'),
            ('https://www.facebook.com/sharer/sharer.php?u=https://example.org','Facebook'),
            ('http://finance.sina.com.cn/futuremarket/spotprice.shtml#titlePos_4','现货报价'),
            ('http://vip.stock.finance.sina.com.cn/q/go.php/vInvestConsult/kind/dzjy/index.phtml','大宗交易'),
            ('http://stock.finance.sina.com.cn/option/quotes.html','ETF期权'),
            ('http://www.sina.com.cn/intro/copyright.shtml','版权所有'),
            ('http://corp.sina.com.cn/chn/sina_job.html','招聘信息'),
            ('http://help.sina.com.cn/','产品答疑'),
            ('http://finance.sina.com.cn/money/forex/hq/CFTCDINIW.shtml','CFTC持仓'),
            ('https://example.org/research','Research'),
            ('https://example.org/','Home'),
            ('https://x.com/OpenAI','X'),
            ('https://www.linkedin.com/company/anthropic/','LinkedIn'),
            ('https://www.youtube.com/@OpenAI/videos','YouTube'),
            ('https://blog.sina.com.cn/u/1282871591','花荣'),
            ('https://guba.sina.com.cn/u/7242761149','某用户'),
        ]
        for url,anchor in cases:
            with self.subTest(url=url):
                r=classify_citation(row(url,anchor))
                self.assertEqual(r['quality_status'],'REMOVED')
                self.assertFalse(r['checks']['supports_claim_verified'])

    def test_known_primary_pointers_remain_unverified_candidates(self):
        cases=[
            ('https://arxiv.org/abs/2506.13585','MiniMax-M1'),
            ('https://arxiv.org/pdf/2506.13585','PDF'),
            ('https://doi.org/10.1038/example','Scientific paper'),
            ('https://openreview.net/forum?id=abc','Results'),
            ('https://aclanthology.org/2025.acl-long.123/','Paper'),
            ('https://institution.example/report-2025.pdf','Annual report'),
            ('https://github.com/organization/model','Code'),
            ('https://official.example/ai-study','原始研究报告'),
        ]
        for url,anchor in cases:
            with self.subTest(url=url):
                r=classify_citation(row(url,anchor))
                self.assertEqual(r['quality_status'],'ACTIVE')
                self.assertFalse(r['checks']['independent_access_performed'])

    def test_specific_public_statements_are_not_profiles(self):
        cases=[
            'https://x.com/company/status/123456',
            'https://www.linkedin.com/posts/company_original-release-123',
            'https://www.linkedin.com/feed/update/urn:li:activity:123/',
            'https://weibo.com/123456/AbcDe',
            'https://www.youtube.com/watch?v=abc',
            'https://www.instagram.com/p/AB123/',
            'https://www.tiktok.com/@company/video/12345',
            'https://bsky.app/profile/company/post/abc',
        ]
        for url in cases:
            with self.subTest(url=url):
                r=classify_citation(row(url,'Public statement'))
                self.assertEqual(r['quality_status'],'ACTIVE')
                self.assertEqual(r['reason_code'],'SPECIFIC_PUBLIC_STATEMENT_CANDIDATE')

    def test_uncertain_article_or_homepage_is_quarantined(self):
        for url,anchor in [('https://example.org/story/123','Something happened'),
            ('https://example.org/','Example Company'),('https://unknown.social/post','View'),
            ('not a valid url','broken')]:
            with self.subTest(url=url):
                self.assertEqual(classify_citation(row(url,anchor))['quality_status'],'QUARANTINED')

    def test_body_context_protects_policy_profile_and_report_analysis(self):
        for url in ['https://example.org/privacy-policy','https://www.linkedin.com/in/founder',
                    'https://example.org/research']:
            with self.subTest(url=url):
                r=classify_citation(row(url,'Reference','The article discusses the evidence and cites this specific page in its research method.','p42'))
                self.assertEqual(r['quality_status'],'ACTIVE')
                self.assertEqual(r['reason_code'],'BODY_LOCATED_REFERENCE_CANDIDATE')

    def test_located_footer_button_is_still_noise(self):
        self.assertEqual(classify_citation(row('https://example.org/privacy-policy','Privacy policy','Privacy policy','p99'))['quality_status'],'REMOVED')

    def test_pure_classifier_does_not_mutate_original(self):
        original=row('https://example.org/article','Report')
        before=copy.deepcopy(original)
        r=classify_citation(original)
        self.assertEqual(original,before)
        self.assertEqual(set(r),{'quality_status','reason_code','reason','checks'})
        self.assertEqual(r['checks']['citation_rule_version'],CITATION_RULE_VERSION)

    def test_new_extractor_routes_noise_without_global_version_change(self):
        document={'title':'AI行业研究','url':'https://example.org/ai-research','analysis_allowed':True,
            'integrity_status':'FULL_VERIFIED','paragraphs':[{'id':'p1','text':'AI Agent的技术路线与模型评估。'}],
            'links':[{'url':'https://example.org/contact','text':'Contact us'},
                     {'url':'https://arxiv.org/abs/2506.13585','text':'论文'},
                     {'url':'https://example.org/unrelated-story','text':'推荐新闻'}]}
        before=copy.deepcopy(document)
        result=analyze_research(document)
        self.assertEqual(document,before)
        self.assertEqual(VERSION,'industry-evidence-rules-1.2')
        self.assertEqual(result['citation_rule_version'],EXTRACTION_CITATION_RULE_VERSION)
        self.assertEqual(len(result['citation_link_reviews']),3)
        self.assertNotIn('https://example.org/contact',{x['url'] for x in result['citation_candidates']})
        self.assertEqual({x['quality_status'] for x in result['citation_candidates']},{'ACTIVE','QUARANTINED'})
        self.assertEqual(result['citation_quality_counts']['REMOVED'],1)
        self.assertTrue(all(x['verification_status']=='UNVERIFIED' for x in result['citation_candidates']))

if __name__=='__main__':
    unittest.main()


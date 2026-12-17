
"""Future pricing boundary separate from immutable v1.0 supplement."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from wi_citation_quality_v11 import CITATION_RULE_VERSION,classify_citation
from wi_citation_quality import classify_citation as classify_v10

def row(url,anchor='Pricing',quote=None,paragraph=None):
    return {'url':url,'data':{'anchor_text':anchor,'quote':quote,'paragraph_id':paragraph}}

class CitationPricingTests(unittest.TestCase):
    def test_exact_pricing_menu_is_not_deleted(self):
        for url in ['https://official.example/pricing','https://official.example/en/pricing/',
                    'https://official.example/api/pricing.html','https://official.example/prices']:
            with self.subTest(url=url):
                decision=classify_citation(row(url))
                self.assertEqual(decision['quality_status'],'QUARANTINED')
                self.assertEqual(decision['checks']['citation_rule_version'],CITATION_RULE_VERSION)
    def test_real_deepseek_and_aws_forms_remain_candidates(self):
        for url,anchor in [('https://api-docs.deepseek.com/zh-cn/quick_start/pricing','定价页面 - API 文档'),
                           ('https://aws.amazon.com/bedrock/pricing','Amazon Bedrock pricing page')]:
            with self.subTest(url=url):
                self.assertEqual(classify_citation(row(url,anchor))['quality_status'],'QUARANTINED')
    def test_body_located_price_source_is_retained(self):
        r=classify_citation(row('https://official.example/pricing','Pricing',
            'The pricing page discloses USD 1 per million input tokens for this model.','p8'))
        self.assertEqual(r['quality_status'],'ACTIVE')
    def test_auth_or_share_mislabelled_pricing_stays_removed(self):
        for url in ['https://official.example/login','https://x.com/intent/tweet?text=Pricing']:
            self.assertEqual(classify_citation(row(url))['quality_status'],'REMOVED')
    def test_frozen_v10_behavior_is_unchanged(self):
        self.assertEqual(classify_v10(row('https://official.example/pricing'))['quality_status'],'REMOVED')
        self.assertEqual(classify_citation(row('https://official.example/pricing'))['quality_status'],'QUARANTINED')

if __name__=='__main__':
    unittest.main()


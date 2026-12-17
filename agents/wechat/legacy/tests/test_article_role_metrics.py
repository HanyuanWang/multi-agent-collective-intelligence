import copy,unittest
from unittest.mock import patch
import wi_article_quality as quality
from tests.test_article_quality import article

class ArticleRoleMetricTests(unittest.TestCase):
    def test_unknown_complete_body_is_retained_but_not_strict_fulltext(self):
        row=article('public_republication',url='https://media.example/article/1')
        before=copy.deepcopy(row)
        result=quality.summarize({'articles':[row]})
        self.assertEqual(result['metrics']['discovered_articles'],1)
        self.assertEqual(result['metrics']['structurally_readable_body_articles'],1)
        self.assertEqual(result['metrics']['body_role_pending_articles'],1)
        self.assertEqual(result['metrics']['full_text_available'],0)
        self.assertEqual(sum(m['text_complete'] for m in result['months']),0)
        self.assertEqual(row,before)

    def test_only_exact_version_and_quote_bound_role_admits_fulltext(self):
        row=article('public_republication',url='https://media.example/article/1')
        review={'id':'review','article_id':row['id'],'article_version':row['version'],
                'document_hash':quality.digest(row['document']),'article_eligible':True,'kind':'ARTICLE',
                'evidence_quotes':['Actual paragraph for isolated test.'],
                'reviewer_version':quality.eligibility_policy_version(),'reviewed_at':'2026-11-12'}
        result=quality.summarize({'articles':[row],'eligibility_reviews':[review]})
        self.assertEqual(result['metrics']['full_text_available'],1)
        self.assertEqual(result['metrics']['body_role_pending_articles'],0)
        for mutation in ({'article_version':2},{'document_hash':'wrong'},{'evidence_quotes':['invented quote']},{'evidence_quotes':[]}):
            result=quality.summarize({'articles':[row],'eligibility_reviews':[{**review,**mutation}]})
            self.assertEqual(result['metrics']['full_text_available'],0)

    def test_rejected_excerpt_is_preserved_only_as_excluded_material(self):
        row=article('public_republication',url='https://media.example/article/1')
        review={'article_id':row['id'],'article_version':1,'document_hash':quality.digest(row['document']),
                'article_eligible':False,'kind':'EXCERPT','evidence_quotes':['Second paragraph.'],
                'reviewer_version':quality.eligibility_policy_version(),'reviewed_at':'2026-11-12'}
        result=quality.summarize({'articles':[row],'eligibility_reviews':[review]})
        self.assertEqual(result['metrics']['full_text_available'],0)
        self.assertEqual(result['metrics']['excluded_materials_with_complete_text'],1)

if __name__=='__main__':unittest.main()

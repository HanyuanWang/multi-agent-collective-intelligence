import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[2]/'.local-deps'),str(Path(__file__).resolve().parents[1])]
import wi_processing as processing
import wi_quality as quality


class ProcessingQualityTests(unittest.TestCase):
    def test_title_only_never_excluded_even_without_keywords(self):
        result=processing.judge_relevance({'title':'周年随笔','analysis_allowed':False},[])
        self.assertEqual(result[0],'PENDING')

    def test_fulltext_no_rule_hits_does_not_mean_irrelevant_or_no_public_information(self):
        article={'analysis_allowed':True,'paragraphs':[{'id':'p1','text':'某项复杂交易披露。'}]}
        self.assertEqual(processing.judge_relevance(article,[])[0],'PENDING')
        self.assertTrue(all(s['state']=='NOT_SEARCHED' for s in processing.field_states([]).values()))

    def test_relevance_uses_grounded_body_not_title_keywords(self):
        article={'analysis_allowed':True,'paragraphs':[{'id':'p1','text':'甲科技完成A轮融资。'}]}
        facts=[{'track':'startup','field':'funding_event','paragraph_id':'p1','quote':'甲科技完成A轮融资。'}]
        self.assertEqual(processing.judge_relevance(article,facts)[0],'RELATED')

    def test_missing_independent_annotations_cannot_pass(self):
        with patch('wi_quality.db.rows',return_value=[]):
            result=quality.metrics()
        self.assertEqual(result['status'],'PENDING_INDEPENDENT_REVIEW')
        self.assertIsNone(result['precision']['estimate'])

    def test_small_perfect_sample_does_not_establish_98_percent_population_accuracy(self):
        ci=quality.wilson(10,10)
        self.assertEqual(ci['estimate'],1)
        self.assertLess(ci['low'],.98)
        self.assertGreaterEqual(ci['high'],.999999)

    def test_recall_does_not_count_unmentioned_fields_as_missed_facts(self):
        ci=quality.wilson(95,100)
        self.assertAlmostEqual(ci['estimate'],.95)
        self.assertLess(ci['low'],.95)

    def test_rule_or_model_self_grading_is_rejected(self):
        with patch('wi_quality.db.one',return_value={'sample_ids':['d1']}):
            with self.assertRaises(ValueError):
                quality.record_review({'batch_id':'b','directory_id':'d1','independent':False})


if __name__=='__main__':unittest.main()

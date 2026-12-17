"""Synthetic metadata tests; no claims of live-source semantic classification."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rt_agent.taxonomy import classify, taxonomy


class TaxonomyTests(unittest.TestCase):
    def test_all_requested_families_and_robotics_multiagent_core_are_present(self):
        config = taxonomy()
        self.assertEqual(8, len(config['families']))
        self.assertGreaterEqual(sum(len(f['children']) for f in config['families']), 60)
        self.assertIn('cs.RO', config['core_categories'])
        self.assertIn('cs.MA', config['core_categories'])

    def test_core_category_is_indexed_without_known_keywords(self):
        result = classify({'title':'SYNTHETIC arbitrary new terminology', 'categories':['cs.LG']})
        self.assertEqual('core_in_scope', result['relevance'])
        self.assertEqual([], result['labels'])
        self.assertFalse(result['scope_basis']['keyword_absence_is_exclusion'])

    def test_cross_category_unknown_is_not_rejected(self):
        result = classify({'title':'SYNTHETIC novel protocol', 'categories':['cs.DC']})
        self.assertEqual('undetermined', result['relevance'])
        self.assertIn('cs.DC', result['cross_categories'])

    def test_life_science_domain_alone_is_not_automatically_ai(self):
        result = classify({'title':'SYNTHETIC protein and molecular design study', 'categories':['q-bio.BM']})
        self.assertEqual('undetermined', result['relevance'])
        self.assertTrue(result['labels'])
        self.assertTrue(all(label['status']=='candidate_domain_match' for label in result['labels']))

    def test_explicit_ai_can_cross_tag_science_without_original_core_category(self):
        result = classify({'title':'SYNTHETIC deep learning for materials discovery and molecular design', 'categories':['cond-mat.mtrl-sci']})
        self.assertEqual('matched_ai', result['relevance'])
        self.assertTrue({'science.materials','science.molecules'} <= {label['id'] for label in result['labels']})

    def test_multiple_labels_keep_exact_literal_evidence_and_original_url(self):
        title = 'SYNTHETIC LLM agents with tool calling and long-term memory'
        result = classify({'title':title, 'url':'https://example.org/synthetic', 'metadata':{'categories':['cs.AI']}})
        ids = {label['id'] for label in result['labels']}
        self.assertTrue({'models.language','agents.tools','agents.memory'} <= ids)
        for label in result['labels']:
            proof = label['basis']
            self.assertEqual(proof['quote'], title[proof['char_start']:proof['char_end']])
            self.assertEqual('https://example.org/synthetic', proof['source_url'])
            self.assertEqual('author_metadata', proof['claim_type'])
            self.assertFalse(proof['fulltext_evidence'])
        self.assertFalse(result['analysis_complete'])

    def test_robotics_is_included_and_vla_has_evidence(self):
        result = classify({'title':'SYNTHETIC vision-language-action robot dataset', 'categories':['cs.RO']})
        self.assertEqual('core_in_scope', result['relevance'])
        self.assertTrue({'robotics.vla','robotics.data'} <= {label['id'] for label in result['labels']})
        self.assertTrue(result['robotics_included'])

    def test_agent_does_not_match_reagent(self):
        result = classify({'title':'SYNTHETIC reagent synthesis', 'categories':['physics.chem-ph']})
        self.assertEqual('undetermined', result['relevance'])
        self.assertNotIn('agents.general', {label['id'] for label in result['labels']})

    def test_rsi_context_does_not_classify_finance_without_ai(self):
        result = classify({'title':'SYNTHETIC RSI index dynamics', 'categories':['q-fin.ST']})
        self.assertEqual('undetermined', result['relevance'])
        self.assertEqual('candidate_domain_match', result['labels'][0]['status'])


if __name__ == '__main__':
    unittest.main()

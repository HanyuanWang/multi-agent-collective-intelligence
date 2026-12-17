"""Source-evidence safety checks; no production database or network access."""
import copy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT), str(ROOT / 'scripts')]
import ingest_gim_reviewed_experiments as reviewed


class ReviewedTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.review, cls.source, cls.raw = reviewed.load_audit()
        cls.document = {'artifact_key': reviewed.KEY, 'version': 'v4',
            'raw_sha256': cls.source['raw_sha256'], 'fetched_at': cls.source['original_source_checked_at'],
            'sections': reviewed.acquisition.parse_html(cls.raw, reviewed.SOURCE_URL, paper=True)['sections']}
        cls.original = {'findings': [{'kind': 'source_excerpt', 'quote': 'SYNTHETIC retained finding'}],
            'relations': [{'target': 'https://example.org/SYNTHETIC-retained-relation'}],
            'experiments': [], 'analysis_status': 'extractive_partial',
            'coverage': {'deep_analysis_complete': False}, 'extractor_version': 'SYNTHETIC-old-extractor'}

    def build(self, document=None, original=None, review=None, raw=None):
        return reviewed.build_extraction(document or copy.deepcopy(self.document),
            original or copy.deepcopy(self.original), review or copy.deepcopy(self.review), raw or self.raw)

    def test_132_cells_have_context_and_preserve_prior_document_findings_and_relations(self):
        document = copy.deepcopy(self.document); before = copy.deepcopy(document)
        original = copy.deepcopy(self.original); original_before = copy.deepcopy(original)
        result = self.build(document=document, original=original)
        self.assertEqual(132, len(result['experiments']))
        self.assertEqual(before, document); self.assertEqual(original_before, original)
        self.assertEqual(original['findings'], result['findings'])
        self.assertEqual(original['relations'], result['relations'])
        self.assertEqual('extractive_partial', result['analysis_status'])
        self.assertFalse(result['coverage']['deep_analysis_complete'])
        for cell in result['experiments']:
            self.assertEqual('author_reported', cell['result_origin']); self.assertFalse(cell['reproduced'])
            self.assertIn(cell['method'], cell['quote']); self.assertIn('CSI300 | 10 days', cell['quote'])
            self.assertIsNone(cell['uncertainty']['p_value'])
            if cell['method_category'] == 'CogAlpha':
                self.assertEqual(1, cell['uncertainty']['mining_rounds_as_reported'])
            else:
                self.assertIsNone(cell['uncertainty']['mining_rounds_as_reported'])
            self.assertIn('dataset_horizon_periods', cell['evaluation_setting']['condition_evidence'])

    def test_reviewed_numeric_value_cannot_override_original_source_cell(self):
        review = copy.deepcopy(self.review)
        review['main_experiment']['records'][0]['metrics']['IC']['value_as_reported'] = '999.0'
        with self.assertRaises(ValueError): self.build(review=review)

    def test_shifted_metric_coordinates_are_rejected(self):
        review = copy.deepcopy(self.review)
        review['main_experiment']['records'][0]['metrics']['RankIC']['column_index'] = 4
        with self.assertRaises(ValueError): self.build(review=review)

    def test_wrong_method_or_baseline_identity_is_rejected(self):
        review = copy.deepcopy(self.review)
        review['main_experiment']['records'][0]['method'] = 'SYNTHETIC false owner'
        with self.assertRaises(ValueError): self.build(review=review)

    def test_non_CSI300_or_non10day_protocol_cannot_receive_fixed_conditions(self):
        review = copy.deepcopy(self.review)
        raw = self.raw.replace(b'CSI300', b'CSI500')
        soup = reviewed.BeautifulSoup(raw, 'html.parser')
        review['sources'][0]['raw_sha256'] = reviewed.sha(raw)
        review['main_experiment']['table']['rows'] = reviewed.acquisition._table_rows(soup.find(id='S4.T1').find('table'))
        for row in review['main_experiment']['records']: row['dataset'] = 'CSI500'
        document = copy.deepcopy(self.document)
        document['raw_sha256'] = reviewed.sha(raw)
        document['sections'] = reviewed.acquisition.parse_html(raw, reviewed.SOURCE_URL, paper=True)['sections']
        with self.assertRaisesRegex(ValueError, 'only supports actual CSI300'):
            self.build(review=review, raw=raw, document=document)

    def test_tampered_raw_sha_is_rejected(self):
        with self.assertRaises(ValueError): self.build(raw=self.raw + b'\nSYNTHETIC corruption')

    def test_an_old_paper_body_cannot_use_a_new_version_label(self):
        document = copy.deepcopy(self.document); document['version'] = 'v5'
        with self.assertRaises(ValueError): self.build(document=document)

    def test_numerical_quote_without_exact_original_table_context_is_rejected(self):
        document = copy.deepcopy(self.document)
        table = next(section for section in document['sections']
            if section.get('locator', {}).get('table_id') == 'S4.T1.2.1')
        table['text'] = '0.0591'
        with self.assertRaises(ValueError): self.build(document=document)

    def test_replay_does_not_duplicate_reviewed_cells(self):
        once = self.build()
        twice = self.build(original=once)
        self.assertEqual(132, len(twice['experiments']))
        self.assertEqual(once, twice)

    def test_preexisting_reproduction_claim_requires_explicit_review(self):
        original = copy.deepcopy(self.original)
        original['experiments'] = [{'result_origin': 'platform_reproduced', 'reproduced': True}]
        with self.assertRaises(ValueError): self.build(original=original)


if __name__ == '__main__':
    unittest.main()

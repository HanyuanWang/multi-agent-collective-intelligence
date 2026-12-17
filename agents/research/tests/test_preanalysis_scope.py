"""Cohort metadata boundaries and compatibility, without DB/provider calls."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('scope_cli', ROOT/'scripts/preanalysis_batch.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


class ScopeTests(unittest.TestCase):
    def test_previous_default_scope_keeps_its_identity_input(self):
        items=[{'eligibility':{'lane':'confirmed_conference'}},{'eligibility':{'lane':'journal_if_ge_10'}}]
        self.assertEqual(cli.build_scope(items), {
            'target_start':'2024-11-03','target_end':'2026-11-02',
            'lanes':['confirmed_conference','journal_if_ge_10'],
            'selection':'explicit_manifest_eligibility_confirmed_and_pending_separate'})

    def test_inclusive_lower_and_exclusive_upper_boundary_are_explicit(self):
        scope=cli.build_scope([],label='IF 8–10 初读',jif_min=8,jif_max=10,jif_max_exclusive=True)
        self.assertEqual(scope['jif_min'],8)
        self.assertEqual(scope['jif_max'],10)
        self.assertTrue(scope['jif_max_exclusive'])
        self.assertFalse(scope['include_conferences'])
        self.assertTrue(scope['no_paid_models'])

    def test_inclusive_10_boundary_can_be_described_separately(self):
        scope=cli.build_scope([],jif_min=10,jif_max=10)
        self.assertFalse(scope['jif_max_exclusive'])

    def test_empty_or_nonfinite_intervals_are_rejected(self):
        for kwargs in [{'jif_min':10,'jif_max':8},{'jif_min':10,'jif_max':10,'jif_max_exclusive':True},
                       {'jif_min':float('nan')},{'jif_max':float('inf')},
                       {'jif_min':-1},{'jif_max_exclusive':True}]:
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):cli.build_scope([],**kwargs)
        with self.assertRaises(ValueError):cli.build_scope([],start='2026-11-02',end='2024-11-03')


if __name__=='__main__':unittest.main(verbosity=2)

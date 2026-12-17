"""Synthetic checks for selecting a complete current audit replay, not coverage."""
import importlib.util
from pathlib import Path
import unittest
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('current_strata_replays',ROOT/'scripts/verify_current_strata_replays.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
class AuditReplaySelectionTests(unittest.TestCase):
 def page(self,g,start,marker):return {'reference_generation':g,'coverage':{'page_start':start},'marker':marker}
 def test_latest_attempt_does_not_concatenate_old_complete_pages(self):
  a=[self.page(3,0,'old0'),self.page(3,100,'old100'),self.page(3,0,'new0'),self.page(3,100,'new100')]
  g,p=module.current_enumeration(a);self.assertEqual(3,g);self.assertEqual(['new0','new100'],[e['marker'] for e in p]);self.assertEqual(4,len(a))
 def test_interrupted_latest_attempt_does_not_fall_back(self):
  a=[self.page(2,0,'old0'),self.page(2,100,'old100'),self.page(3,0,'new0')]
  g,p=module.current_enumeration(a);self.assertEqual(3,g);self.assertEqual(['new0'],[e['marker'] for e in p])
 def test_missing_page_zero_is_not_filled_from_earlier_generation(self):
  g,p=module.current_enumeration([self.page(2,0,'old0'),self.page(3,100,'new100')]);self.assertEqual(3,g);self.assertEqual([],p)
 def test_no_evidence_cannot_prove_an_empty_source(self):
  self.assertEqual((None,[]),module.current_enumeration([]))
if __name__=='__main__':unittest.main()

import copy,unittest
from unittest.mock import patch
import wi_quantitative_transport as q

class PercentageArithmeticTests(unittest.TestCase):
 def fixture(self,op='ratio_percent'):
  if op=='ratio_percent':vals=['55','266'];result='20.7';value='20.7%';units=['clients','clients'];unit='%'
  else:vals=['115','10'];result='1150';value='1150亿元';units=['CNY亿元','%'];unit='CNY亿元'
  text='Original reported inputs '+vals[0]+' and '+vals[1]+' reported units.';review={'original_value':value,'full_context':text};c={'formula':str(op),'operation':op,'inputs':[{'literal':v,'source_quote':text} for v in vals],'units_compatible':True,'unit_basis':'Explicit equal period and semantic units; arithmetic only, inputs not independently verified.','input_units':units,'result_unit':unit,'rounding_places':1 if op=='ratio_percent' else 0,'result':result};return c,review,{'paragraphs':[]}
 def test_ratio_percent_reproduced_without_certifying_inputs(self):
  c,r,d=self.fixture();v=q.validate_calculation(c,r,d);self.assertTrue(v['computed_unrounded'].startswith('20.676'));self.assertFalse(v['verified_input_values']);self.assertFalse(v['independently_verified'])
 def test_divide_by_literal_percentage_without_transformed_fake_input(self):
  c,r,d=self.fixture('divide_by_percentage');v=q.validate_calculation(c,r,d);self.assertEqual(q.Decimal(v['computed_unrounded']),q.Decimal('1150'));self.assertEqual(v['inputs'][1]['literal'],'10')
 def test_percentage_unit_confusion_rejected(self):
  for op in ('ratio_percent','divide_by_percentage'):
   c,r,d=self.fixture(op);c['input_units']=['CNY','clients']
   with self.assertRaises(ValueError):q.validate_calculation(c,r,d)
 def test_missing_or_invalid_percent_units_rejected(self):
  for op in ('ratio_percent','divide_by_percentage'):
   for field,value in [('input_units',None),('input_units',['only-one']),('result_unit','wrong')]:
    c,r,d=self.fixture(op);c[field]=value
    with self.assertRaises(ValueError):q.validate_calculation(c,r,d)
 def test_zero_and_out_of_range_share_rejected(self):
  for number in ('0','101'):
   c,r,d=self.fixture('divide_by_percentage');text='Original 115 and '+number+' percent.';c['inputs'][0]['source_quote']=text;c['inputs'][1].update(literal=number,source_quote=text);r['full_context']=text
   with self.assertRaises(ValueError):q.validate_calculation(c,r,d)
 def test_no_unbound_literal_input_or_wrong_result(self):
  c,r,d=self.fixture();c['inputs'][1]['literal']='267'
  with self.assertRaises(ValueError):q.validate_calculation(c,r,d)
  c,r,d=self.fixture();c['result']='20.8'
  with self.assertRaises(ValueError):q.validate_calculation(c,r,d)
 def test_typed_external_location_passed_to_existing_strict_source_guard(self):
  c,r,d=self.fixture();loc={'segment_index':3,'text_start':10,'text_end':40};c['inputs'][0].update(source={'method':'runtime_http_html'},source_evidence_location=loc)
  def guard(source,evidence):
   self.assertEqual(evidence['location'],loc);return {'access_status':'READ'}
  with patch('wi_research_quality._source_proof',side_effect=guard) as m:q.validate_calculation(c,r,d)
  self.assertEqual(m.call_count,1)
 def test_legacy_bounded_arithmetic_unchanged(self):
  c,r,d=self.fixture();c.update(operation='add',result='321',rounding_places=0);r['original_value']='321';self.assertEqual(q.validate_calculation(c,r,d)['computed_unrounded'],'321')

if __name__=='__main__':unittest.main()

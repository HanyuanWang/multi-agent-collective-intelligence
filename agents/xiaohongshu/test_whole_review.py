import unittest,tempfile,json
from pathlib import Path
from unittest.mock import MagicMock,patch
from verification_engine import amount_check
class Tests(unittest.TestCase):
 def test_database_research_hold_preserves_existing_facts(self):
  import pg_store as s
  with s.db() as c:
   active=c.execute("SELECT 1 FROM external_review_batches WHERE publication_hold AND status='REVIEWING'").fetchone()
   if not active:self.skipTest('No active whole-text hold')
   before=c.execute('SELECT count(*) n FROM research_facts').fetchone()['n']
   r=c.execute('SELECT id FROM research_facts ORDER BY id LIMIT 1').fetchone()
   c.execute('INSERT INTO research_facts SELECT * FROM research_facts WHERE id=%s ON CONFLICT DO NOTHING',(r['id'],))
   self.assertEqual(c.execute('SELECT count(*) n FROM research_facts').fetchone()['n'],before)
   self.assertIsNotNone(c.execute("SELECT 1 FROM pending_formal_promotions WHERE kind='research_fact' AND entity_id=%s",(r['id'],)).fetchone())
   c.rollback() # The real-data replay and its held proposal are never committed.
 def test_new_source_requires_actual_reassessment(self):
  import verification_dispatch as d,verification_engine as v
  ev={'subject':'Test','kind':'funding','fields':{},'result_source_rules':[{'url':'old'}],'result_context':{'field_checker_version':'new'}}
  ev['result_fields_hash']=v.facts_hash(ev)
  self.assertFalse(d.can_reuse(ev,{'source_rules':[{'url':'new'}],'context':{'field_checker_version':'new'}}))
  self.assertFalse(d.can_reuse(ev,{'source_rules':[{'url':'old'}],'context':{'field_checker_version':'next'}}))
  self.assertTrue(d.can_reuse(ev,{'source_rules':[{'url':'old'}],'context':{'field_checker_version':'new'}}))
 def test_actual_dollar_amount_units(self):
  self.assertEqual(amount_check('1.3亿美元',"we've raised $130M, led by an investor")[0],'SUPPORTED')
  self.assertEqual(amount_check('2500万美元','announced $25 million Series A')[0],'SUPPORTED')
 def test_valuation_still_excluded(self):self.assertEqual(amount_check('1.3亿美元','valuation $130M')[0],'UNVERIFIED')
 def test_hold_preserves_proposal_without_formal_write(self):
  import formal_hold
  with tempfile.TemporaryDirectory() as d:
   (Path(d)/'pipeline-policy.json').write_text(json.dumps({'formal_publication_hold':True,'external_review_batch':'test'}))
   c=MagicMock()
   with patch.object(formal_hold.s,'ROOT',Path(d)):self.assertTrue(formal_hold.defer(c,'note','funding','event',{'checks':{}}))
   self.assertEqual(c.execute.call_count,1);self.assertIn('pending_formal_promotions',c.execute.call_args.args[0]);self.assertNotIn('investment_events',c.execute.call_args.args[0])

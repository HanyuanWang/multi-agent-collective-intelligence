import unittest
from decimal import Decimal
import pg_store as s
class ScopedResearchFacts(unittest.TestCase):
 def test_every_fact_retains_source_and_original_note(self):
  with s.db() as c:
   count=c.execute('SELECT count(*) n FROM research_facts').fetchone()['n'];self.assertGreater(count,0)
   for r in c.execute('SELECT f.*,v.content,n.note_id FROM research_facts f JOIN verification_sources v ON v.id=f.source_id JOIN research_claims rc ON rc.id=f.claim_id JOIN raw_notes n ON n.note_id=rc.note_id'):
    self.assertTrue(r['unit'] and r['period'] and r['scope'] and r['locator']);self.assertIn(r['quote'],r['content'])
    self.assertTrue(r['status'].startswith('VERIFIED_'))
 def test_financial_precision_is_not_lost(self):
  with s.db() as c:
   values=[Decimal(r['value']) for r in c.execute("SELECT value FROM research_facts WHERE unit='CNY' AND metric='营业收入' AND period='2026H1'")]
   self.assertIn(Decimal('1736309066.25'),values)
 def test_company_run_rate_prediction_not_formal_fact(self):
  with s.db() as c:self.assertEqual(c.execute("SELECT count(*) n FROM research_facts f JOIN research_claims rc ON rc.id=f.claim_id WHERE rc.id LIKE '2b655e24%%'").fetchone()['n'],0)

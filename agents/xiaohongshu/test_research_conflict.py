import unittest
from decimal import Decimal
import pg_store as s
class ConflictReview(unittest.TestCase):
 def test_rhodium_unit_and_period(self):
  with s.db() as c:
   r=c.execute("SELECT * FROM research_facts WHERE metric='Rhodium公布中国AI领域宣布股权投资'").fetchone()
   self.assertEqual(Decimal(r['value']),Decimal(282)*10);self.assertEqual(r['unit'],'亿元人民币');self.assertIn('2026-08-21',r['period']);self.assertIn('宣布投资不等于到账',r['scope'])
 def test_lightwheel_conflict_not_silently_promoted(self):
  with s.db() as c:
   self.assertEqual(c.execute("SELECT status FROM research_claims WHERE id LIKE '064f7f7d%%'").fetchone()['status'],'CONFLICTED')
   r=c.execute("SELECT * FROM research_conflicts WHERE claim_id LIKE '064f7f7d%%'").fetchone();self.assertEqual(r['status'],'OPEN_SCOPE_OR_AMOUNT_MISMATCH');self.assertNotEqual(r['left_source_id'],r['right_source_id'])

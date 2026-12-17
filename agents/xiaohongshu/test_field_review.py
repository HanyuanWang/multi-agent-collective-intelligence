import unittest
import pg_store as s
from pipeline_verify import relevant_results
class FieldReview(unittest.TestCase):
 def test_unrelated_successful_rss_response_cannot_pass(self):
  with self.assertRaisesRegex(RuntimeError,'RELEVANCE_FAILURE'):relevant_results('"地瓜机器人" C轮 融资',[{'title':'WhatsApp Web','snippet':'Sign in'}])
 def test_subject_match_is_only_a_search_lead(self):
  self.assertEqual(len(relevant_results('"地瓜机器人" C轮',[{'title':'地瓜机器人C轮','snippet':'报道'}])),1)
 def test_formal_fields_equal_admitted_observations(self):
  with s.db() as c:
   for r in c.execute('SELECT a.field_results,i.amount_text,i.currency,i.investors FROM financing_admission_reviews a JOIN investment_events i ON i.id=a.event_id'):
    f=r['field_results'];self.assertEqual(r['amount_text'],f.get('amount_text',{}).get('observed'))
    self.assertEqual(r['investors'],f.get('investors',{}).get('observed',[]))
    self.assertEqual(r['currency'],f.get('currency',{}).get('observed'))
 def test_duplicate_funding_preserves_original_note_evidence(self):
  with s.db() as c:
   for r in c.execute("SELECT id,substring(announcement_status from 14)::uuid canonical FROM investment_events WHERE announcement_status LIKE 'duplicate_of:%'"):
    original=c.execute('SELECT evidence_id FROM investment_events WHERE id=%s',(r['id'],)).fetchone()
    self.assertIsNotNone(c.execute('SELECT 1 FROM event_evidence WHERE event_id=%s AND evidence_id=%s',(r['canonical'],original['evidence_id'])).fetchone())

"""Real existing evidence replayed inside session-local TEMP tables. No production data insertion."""
import json,unittest
from unittest.mock import patch
import pg_store as s
import verification_engine as v
from psycopg.types.json import Jsonb

def clone(c,table):c.execute('CREATE TEMP TABLE '+table+' (LIKE xhs_venture.'+table+' INCLUDING ALL) ON COMMIT DROP')
def insert(c,table,row):
 keys=list(row);c.execute('INSERT INTO '+table+'('+','.join(keys)+') VALUES('+','.join(['%s']*len(keys))+')',[Jsonb(row[k]) if isinstance(row[k],(list,dict)) else row[k] for k in keys])

class RealEvidenceReplay(unittest.TestCase):
 def test_actual_shared_financing_paragraph_is_same_disclosure_not_guessed_date(self):
  with s.db() as c:
   left=c.execute("SELECT * FROM verification_sources WHERE url LIKE 'https://api3.cls.cn/share/article/2515704%%' ORDER BY collected_at DESC LIMIT 1").fetchone()
   right=c.execute("SELECT * FROM verification_sources WHERE url='https://www.36kr.com/p/4042095201620869' ORDER BY collected_at DESC LIMIT 1").fetchone()
   event=c.execute("SELECT * FROM candidate_events WHERE subject='今控科技' AND jsonb_array_length(coalesce(fields->'investors','[]'))>=2 LIMIT 1").fetchone()
   self.assertIsNotNone(left);self.assertIsNotNone(right);self.assertIsNotNone(event)
   proof=v.same_public_disclosure(event,left,right)
   self.assertIsNotNone(proof);self.assertEqual(proof['publication_day'],'2026-10-26')
   self.assertNotIn('event_date',proof)
 def test_duplicate_pending_work_is_preserved_without_second_execution(self):
  import verification_dispatch as d
  with s.db() as c:
   ev=c.execute("SELECT * FROM candidate_events ce WHERE ce.subject IS NOT NULL AND ce.verification_status<>'VERIFIED' AND NOT EXISTS(SELECT 1 FROM event_verification_results r WHERE r.event_id=ce.id) LIMIT 1").fetchone();self.assertIsNotNone(ev)
   for table in ('verification_work','verification_work_events','event_verification_results'):clone(c,table)
   c.execute('CREATE TEMP SEQUENCE isolated_verification_work_id')
   c.execute("ALTER TABLE pg_temp.verification_work ALTER COLUMN id SET DEFAULT nextval('pg_temp.isolated_verification_work_id')")
   first=v.register_event(c,ev)
   query=c.execute('SELECT search_query FROM verification_work WHERE id=%s',(first,)).fetchone()['search_query']
   second=c.execute("INSERT INTO verification_work(work_key,subject,kind,search_query) VALUES('old-key-for-same-real-claim',%s,%s,%s) RETURNING id",(ev['subject'],ev['kind'],query)).fetchone()['id']
   c.execute('INSERT INTO verification_work_events(work_id,event_id,fields_hash) VALUES(%s,%s,%s)',(second,ev['id'],v.facts_hash(ev)))
   self.assertEqual(d.supersede(c),1);self.assertEqual(d.supersede(c),0)
   saved=c.execute('SELECT status,attempts FROM verification_work WHERE id=%s',(second,)).fetchone()
   self.assertEqual(saved,{'status':'superseded','attempts':0})
   self.assertEqual(c.execute('SELECT count(*) n FROM verification_work').fetchone()['n'],2)
 def test_completed_result_is_idempotent_without_network(self):
  with s.db() as c:
   r=c.execute('SELECT * FROM event_verification_results ORDER BY id DESC LIMIT 1').fetchone();self.assertIsNotNone(r)
   ev=c.execute('SELECT * FROM candidate_events WHERE id=%s',(r['event_id'],)).fetchone();work=c.execute('SELECT * FROM verification_work WHERE id=%s',(r['work_id'],)).fetchone()
   self.assertEqual(v.facts_hash(ev),r['fields_hash'])
   clone(c,'event_verification_results');insert(c,'event_verification_results',r)
   self.assertEqual(v.assess_and_store(c,ev,work,[]),r['status'])
   self.assertEqual(c.execute('SELECT count(*) n FROM event_verification_results').fetchone()['n'],1)
 def test_candidate_upgrade_is_one_event_and_replay_is_one_anchor(self):
  with s.db() as c:
   r=c.execute("SELECT * FROM event_verification_results WHERE core_status='VERIFIED' ORDER BY id DESC LIMIT 1").fetchone();self.assertIsNotNone(r)
   ev=c.execute('SELECT ce.*,e.quote FROM candidate_events ce JOIN evidence_records e ON e.id=ce.evidence_id WHERE ce.id=%s',(r['event_id'],)).fetchone()
   original=c.execute('SELECT * FROM investment_events WHERE id=%s',(ev['investment_event_id'],)).fetchone()
   src=c.execute('SELECT * FROM verification_sources WHERE id=%s',(r['source_ids'][0],)).fetchone()
   for table in ('investment_events','financial_disclosure_anchors','event_evidence','candidate_events','strict_lead_candidates','lead_publications','note_admission','pipeline_changes'):clone(c,table)
   c.execute('CREATE TEMP SEQUENCE isolated_verification_change_id')
   c.execute("ALTER TABLE pg_temp.pipeline_changes ALTER COLUMN id SET DEFAULT nextval('pg_temp.isolated_verification_change_id')")
   insert(c,'investment_events',original)
   realcols={k:val for k,val in ev.items() if k!='quote'};insert(c,'candidate_events',realcols)
   c.execute("UPDATE investment_events SET verification_status='unverified',verification_scope='raw_author_claim_not_verified',round=NULL,amount_text=NULL WHERE id=%s",(original['id'],))
   c.execute('UPDATE candidate_events SET formal_event_id=NULL WHERE id=%s',(ev['id'],))
   ev=dict(ev,formal_event_id=None)
   sources=[(src,{'authority':'media_original'},r['field_results']['amount_text']['quote'])]
   # This test exercises the pre-existing isolated publish path; the hold has its own test.
   with patch('formal_hold.defer',return_value=False):
    one=v.publish_disclosure(c,ev,sources,r['field_results']);two=v.publish_disclosure(c,ev,sources,r['field_results'])
   self.assertEqual(one,two);self.assertEqual(one,original['id'])
   self.assertEqual(c.execute('SELECT count(*) n FROM investment_events').fetchone()['n'],1)
   self.assertEqual(c.execute('SELECT count(*) n FROM financial_disclosure_anchors').fetchone()['n'],1)
   saved=c.execute('SELECT round,amount_text,event_date FROM investment_events').fetchone()
   amount_check=r['field_results'].get('amount_text',{})
   self.assertEqual(saved['amount_text'],amount_check.get('observed') if amount_check.get('status','').startswith('SUPPORTED') else None)
   self.assertEqual(saved['round'],ev['fields'].get('round') if r['field_results'].get('round',{}).get('status')=='SUPPORTED' else None)

if __name__=='__main__':unittest.main()

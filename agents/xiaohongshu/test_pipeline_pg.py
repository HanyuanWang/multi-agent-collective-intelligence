"""Explicit integration check, real note fixture in PostgreSQL TEMP tables; no production writes."""
import contextlib,unittest
from unittest.mock import patch
import pg_store as s
from psycopg.types.json import Jsonb

class RealNoteUpgrade(unittest.TestCase):
 def test_fullwidth_brand_normalization_reuses_candidate(self):
  import unicodedata
  from durable_pipeline import candidate_company
  with s.db() as c:
   co=c.execute("SELECT * FROM companies WHERE name LIKE '%%（%%' AND merged_into IS NULL AND status='candidate' LIMIT 1").fetchone()
   self.assertIsNotNone(co)
   for table in ('companies','company_aliases'):
    c.execute('CREATE TEMP TABLE '+table+' (LIKE xhs_venture.'+table+' INCLUDING ALL) ON COMMIT DROP')
   c.execute("INSERT INTO companies(id,name,status) VALUES(%s,%s,'candidate')",(co['id'],co['name']))
   result=candidate_company(c,{'name':unicodedata.normalize('NFKC',co['name']),'entity_type':'unknown','sector':co['sector'],'note_id':'not_used'})
   self.assertEqual(result,co['id'])
   self.assertEqual(c.execute('SELECT count(*) n FROM companies').fetchone()['n'],1)

 def test_metadata_upgrades_and_versions_preserved(self):
  with s.db() as c:
   original=c.execute("SELECT * FROM raw_notes WHERE length(body)>100 ORDER BY collected_at LIMIT 1").fetchone()
   self.assertIsNotNone(original)
   for table in ('raw_notes','raw_note_versions','pipeline_tasks','pipeline_changes','research_articles','research_article_versions','research_jobs','research_topics','research_evidence','research_claims','technology_routes','market_data_points','industry_companies'):
    c.execute('CREATE TEMP TABLE '+table+' (LIKE xhs_venture.'+table+' INCLUDING ALL) ON COMMIT DROP')
   nid=original['note_id'];payload=original['payload'];payload['body']=original['body']
   c.execute("INSERT INTO raw_notes(note_id,original_url,body_status,media_status,payload,content_hash) VALUES(%s,%s,'missing','not_collected_text_only',%s,'metadata-test-version')",(nid,original['original_url'],Jsonb({'note_id':nid,'title':payload.get('title')})))
   @contextlib.contextmanager
   def connection():yield c
   with patch.object(s,'db',connection):
    result=s.store(payload)
    self.assertEqual(result['status'],'upgraded_from_metadata')
    self.assertEqual(c.execute('SELECT body FROM raw_notes WHERE note_id=%s',(nid,)).fetchone()['body'],original['body'])
    self.assertEqual(c.execute('SELECT count(*) n FROM raw_note_versions').fetchone()['n'],2)
    self.assertEqual(s.store(payload)['status'],'duplicate')
    self.assertEqual(c.execute('SELECT count(*) n FROM raw_notes').fetchone()['n'],1)
    self.assertEqual(c.execute("SELECT count(*) n FROM pipeline_tasks WHERE stage='EXTRACT'").fetchone()['n'],1)
    self.assertEqual(c.execute("SELECT count(*) n FROM pipeline_tasks WHERE stage='FETCH' AND status='succeeded'").fetchone()['n'],1)

if __name__=='__main__':unittest.main()

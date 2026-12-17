"""Persistent incremental dispatch against an isolated synthetic PostgreSQL schema."""
import copy
import sys
import unittest
import uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_quality_schedule as schedule


class ContextSignatureTests(unittest.TestCase):
    def test_new_version_changes_signature_but_page_operational_fields_do_not(self):
        context={'raw_company':{'id':'synthetic','name':'Synthetic','data':{}},'contexts':[
            {'fact_id':'f','article_id':'a','article_version':1,'field':'business','value':{},'quote':'reported business',
             'current_url':'https://example.test/old','title':'old page','links':[]}]}
        operational=copy.deepcopy(context);operational['contexts'][0].update(current_url='https://example.test/new',title='new page',links=['new nav'])
        self.assertEqual(schedule.context_signature('company',context),schedule.context_signature('company',operational))
        version=copy.deepcopy(context);version['contexts'][0]['article_version']=2
        self.assertNotEqual(schedule.context_signature('company',context),schedule.context_signature('company',version))


class PersistentScheduleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_schema=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema
        db.migrate()

    @classmethod
    def tearDownClass(cls):
        from psycopg import sql
        with db.connection() as conn:conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
        db.SCHEMA=cls.old_schema

    def test_only_new_or_changed_raw_records_dispatch_once_after_full_batch(self):
        original=db.one("INSERT INTO companies(id,name,data) VALUES('old-co','SyntheticOriginal',%s) RETURNING *",(db.Jsonb({'origin':'synthetic immutable input'}),))
        db.one("""INSERT INTO articles(id,identity_key,url,title,source_kind,integrity_status,content_hash,document)
            VALUES('a','synthetic-a','https://example.test/a','Synthetic','official','FULL_VERIFIED','h','{}') RETURNING id""")
        db.one("""INSERT INTO facts(id,article_id,article_version,track,category,entity_name,field,value,quote,paragraph_id,
            fact_type,verification_status,fingerprint,evidence_group,document)
            VALUES('f-old','a',1,'startup','business','SyntheticOriginal','business','{}','SyntheticOriginal develops software.',
            'p1','reported','source_reported','f-old','group-old','{}') RETURNING id""")
        root=db.one("""INSERT INTO quality_runs(id,agent_version,window_start,window_end,status,parameters)
            VALUES('full','synthetic','2025-01-01 00:00+08','2026-11-03 00:00+08','REVIEW_REQUIRED','{}') RETURNING *""")
        with db.connection() as conn:context={'raw_company':original,'contexts':schedule._contexts(conn,original['name'])}
        db.one("""INSERT INTO verification_claims(id,run_id,record_type,raw_record_id,field,context)
            VALUES('old-claim','full','company','old-co','identity',%s) RETURNING id""",(schedule._json(context),))
        self.assertEqual(schedule.schedule_quality_incremental()['queued'],0)
        # A newly extracted article version plus a new company and funding item
        # produce a small dispatch, never an automatic repeat of the full batch.
        db.one("INSERT INTO companies(id,name,data) VALUES('new-co','SyntheticFresh','{}') RETURNING id")
        db.one("""INSERT INTO facts(id,article_id,article_version,track,category,entity_name,field,value,quote,paragraph_id,
            fact_type,verification_status,fingerprint,evidence_group,document)
            VALUES('f-new','a',2,'startup','business','SyntheticOriginal','business','{}','SyntheticOriginal announced a new product.',
            'p2','reported','source_reported','f-new','group-new','{}') RETURNING id""")
        db.one("""INSERT INTO funding_events(id,event_key,company_name,round,amount_original,currency,data,evidence_group)
            VALUES('new-funding','new-funding','SyntheticFresh','Series A','US$5 million','USD',%s,'new-group') RETURNING id""",
               (db.Jsonb({'round':'Series A','amount_original':'US$5 million','event_date':'2025-02-03'}),))
        result=schedule.schedule_quality_incremental()
        self.assertEqual(result['queued'],3)
        self.assertEqual(set(result['company_ids']),{'old-co','new-co'})
        self.assertEqual(result['funding_ids'],['new-funding'])
        self.assertEqual(result['root_run_id'],'full')
        self.assertEqual(schedule.schedule_quality_incremental()['queued'],0)
        self.assertEqual(db.one('SELECT count(*) AS n FROM jobs')['n'],3)
        incremental=db.one('SELECT * FROM quality_runs WHERE id=%s',(result['run_id'],))
        self.assertEqual(incremental['window_start'],root['window_start'])
        self.assertEqual(incremental['parameters']['run_kind'],'INCREMENTAL')
        self.assertEqual(db.one("SELECT data FROM companies WHERE id='old-co'")['data'],original['data'])
        self.assertEqual(db.one("SELECT window_end FROM quality_runs WHERE id='full'")['window_end'],root['window_end'])
        db.one("UPDATE jobs SET status='partial' WHERE payload->>'run_id'=%s RETURNING id",(result['run_id'],))
        db.one("UPDATE quality_runs SET status='REVIEW_REQUIRED' WHERE id=%s RETURNING id",(result['run_id'],))
        self.assertEqual(schedule.schedule_quality_incremental()['queued'],0)
        self.assertEqual(db.one('SELECT count(*) AS n FROM quality_runs')['n'],2)


if __name__=='__main__':unittest.main()

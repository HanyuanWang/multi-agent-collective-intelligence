"""Actual PostgreSQL assertions in a new wi_test namespace; no production writes."""
import sys,unittest,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_fallback as f
import wi_industry_store as industry

class ProviderLeadPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous=db.SCHEMA;cls.schema='wi_test_'+uuid.uuid4().hex;db.SCHEMA=cls.schema;db.migrate()
        print('isolated_schema='+cls.schema)
        db.one("""INSERT INTO scope_versions(version_id,scope_hash,version_kind,historical_start,historical_end,
            incremental_start,registry_sha256,requirement_sha256,source_manifest)
            VALUES('scope','synthetic','FROZEN','2025-01-01Z','2026-01-01Z','2026-01-01Z','test','test','{}') RETURNING version_id""")
        cls.member=db.one("""INSERT INTO scope_members(id,scope_version,member_key,subject,subject_group,account_name,
            stable_id,applicability,identity_status,collection_channel,snapshot)
            VALUES('member','scope','member','Synthetic AI','test','Synthetic AI','','APPLICABLE','UNVERIFIED','manual_archive','{}') RETURNING *""")
        cls.batch=db.one("""INSERT INTO directory_batches(id,scope_version,account_id,provider,response,raw_hash)
            VALUES('batch','scope','member','synthetic_provider','{}','test') RETURNING *""")
    @classmethod
    def tearDownClass(cls):db.SCHEMA=cls.previous
    def entry(self,suffix='A',summary='AI Agent 技术路线研究，工具调用与推理成本分析。'):
        return f._normalize_archive_entry({'url':'https://mp.weixin.qq.com/s/SyntheticExample'+suffix,
            'title':'AI Agent 技术路线与推理成本研究','summary':summary,'publisher':'Observed publisher'})
    def test_01_unmapped_lead_without_fabricated_search_is_idempotent(self):
        a=f.save_lead(self.member,self.entry(),'manual_archive',self.batch,'No stable identity')
        b=f.save_lead(self.member,self.entry(),'manual_archive',self.batch,'No stable identity')
        self.assertEqual(a['id'],b['id']);self.assertEqual(a['provider_observation_id'],b['provider_observation_id'])
        self.assertTrue(a['inserted']);self.assertFalse(b['inserted'])
        row=db.one('SELECT * FROM article_leads WHERE id=%s',(a['id'],))
        self.assertIsNone(row['account_id']);self.assertEqual(row['attribution_status'],'UNVERIFIED')
        self.assertIsNone(row['first_observation_id']);self.assertIsNone(row['last_observation_id'])
        self.assertEqual(db.one('SELECT count(*) n FROM article_search_observations')['n'],0)
        self.assertEqual(db.one('SELECT count(*) n FROM article_search_shards')['n'],0)
        self.assertEqual(db.one('SELECT count(*) n FROM article_provider_observations')['n'],1)
    def test_02_index_keeps_provider_evidence_and_no_repeat_until_changed(self):
        a=f.save_lead(self.member,self.entry('B'),'manual_archive',self.batch,'No stable identity')
        job=db.one("SELECT * FROM jobs WHERE payload->>'lead_id'=%s",(a['id'],))
        result=industry.run_index(job)
        doc=db.one('SELECT * FROM research_documents WHERE id=%s',(result['document_id'],))
        self.assertEqual(doc['provenance']['provider_observation_id'],a['provider_observation_id'])
        self.assertEqual(doc['provenance']['provider_batch_id'],'batch')
        self.assertTrue(doc['metadata_only']);self.assertFalse(doc['body_complete'])
        # Complete all existing isolated lead jobs so incremental checks have no unrelated backlog.
        for j in db.rows("SELECT * FROM jobs WHERE kind='research_index'"):
            industry.run_index(j);db.one("UPDATE jobs SET status='completed' WHERE id=%s RETURNING id",(j['id'],))
        self.assertEqual(industry.schedule_incremental()['queued'],0)
        changed=f.save_lead(self.member,self.entry('B','AI Agent 新增技术证据；未推断正文。'),'manual_archive',self.batch,'No stable identity')
        self.assertNotEqual(changed['provider_observation_id'],a['provider_observation_id'])
        latest=db.one("SELECT * FROM jobs WHERE payload->>'provider_observation_id'=%s",(changed['provider_observation_id'],))
        self.assertIsNotNone(latest)
        result2=industry.run_index(latest)
        doc2=db.one('SELECT * FROM research_documents WHERE id=%s',(result2['document_id'],))
        self.assertEqual(doc2['provenance']['provider_observation_id'],changed['provider_observation_id'])
        self.assertEqual(industry.schedule_incremental()['queued'],0)
    def test_03_metadata_only_never_persists_or_queues_embedded_body(self):
        item={**self.entry('C'),'html':'<div id="js_content">not authorized to store</div>'}
        result=f._save_entries(self.member,[item],'manual_archive',self.batch,False,'metadata only')
        self.assertEqual(result['body_job_ids'],[])
        self.assertEqual(db.one("SELECT count(*) n FROM jobs WHERE kind IN ('document','acquire')")['n'],0)
        lead=db.one('SELECT * FROM article_leads WHERE id=%s',(result['lead_ids'][0],))
        self.assertNotIn('not authorized to store',str(lead))
        observation=db.one('SELECT * FROM article_provider_observations WHERE lead_id=%s',(lead['id'],))
        self.assertNotIn('not authorized to store',str(observation))
    def test_04_existing_verified_ownership_is_not_downgraded_by_conflict(self):
        a=f.save_lead(self.member,self.entry('D'),'manual_archive',self.batch,'unknown')
        db.one("UPDATE article_leads SET account_id='member',attribution_status='VERIFIED' WHERE id=%s RETURNING id",(a['id'],))
        f.save_lead(self.member,self.entry('D'),'manual_archive',self.batch,'conflicting provider ID')
        row=db.one('SELECT account_id,attribution_status FROM article_leads WHERE id=%s',(a['id'],))
        self.assertEqual(row,{'account_id':'member','attribution_status':'VERIFIED'})
    def test_05_observations_reject_rewrite_delete_and_truncate(self):
        for statement in ["UPDATE article_provider_observations SET identity_reason='rewritten'",
                          'DELETE FROM article_provider_observations','TRUNCATE article_provider_observations']:
            with self.assertRaises(Exception):
                with db.connection() as c:c.execute(statement)
        self.assertGreater(db.one('SELECT count(*) n FROM article_provider_observations')['n'],0)

if __name__=='__main__':unittest.main()

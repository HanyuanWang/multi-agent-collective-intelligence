"""Fresh snapshot batching must preserve every single-scope comparison barrier."""
import copy
from datetime import date
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import acquisition,monitor_store as ms,store,submission_census as census
from test_store import IsolatedPostgresTest
import test_submission_census as fixture_module


class CensusBatchTests(IsolatedPostgresTest):
    setUp=fixture_module.SubmissionCensusTests.setUp
    scope=fixture_module.SubmissionCensusTests.scope
    candidate=fixture_module.SubmissionCensusTests.candidate
    page=fixture_module.SubmissionCensusTests.page
    index=fixture_module.SubmissionCensusTests.index
    task=fixture_module.SubmissionCensusTests.task

    def record_scope(self,row,task,ids):
        with patch.object(census.arxiv_monitor,'discover',return_value=self.page(ids,len(ids))):
            census.process(task)
        return census._row(row['id'])

    def assert_equivalent(self,rows):
        old={row['id']:census._inspect_reference(row) for row in rows}
        new,policies=census._inspect_reference_batch(rows)
        self.assertEqual(old,new)
        self.assertTrue(all(policies.values()))
        return new

    def test_exact_missing_pending_weak_mismatched_and_cross_category_comparisons(self):
        row,task=self.scope();a,b,weak,wrong,pending,missing=['2501.71'+str(n).zfill(3) for n in range(6)]
        self.index([a,b]);self.index([weak],verified=False);self.index([wrong],first='2024-12-10')
        job=store.create_job('backfill',{'provider':'synthetic'},{'max_items':50,'max_seconds':30})
        ms.save_page(job,{'candidates':[self.candidate(pending)],'coverage':{'synthetic':True}})
        store.one("UPDATE research_candidates SET metadata=jsonb_set(metadata,'{categories}',%s) WHERE candidate_key=%s RETURNING id",
                  (Jsonb(['cs.AI','cs.LG']),'arxiv:'+b))
        first=self.record_scope(row,task,[a,b,weak,wrong,pending,missing])
        with store.connection() as conn:
            sid=census._create(conn,row['campaign_id'],'cs.LG',row['start_date'],row['end_date'])
        other_task=store.one("SELECT * FROM pipeline_queue WHERE identity_key=%s",('submission-census:'+sid,))
        second=self.record_scope(census._row(sid),other_task,[b])
        result=self.assert_equivalent([first,second])
        check=result[first['id']]
        self.assertEqual([missing],check['missing_ids']);self.assertEqual([pending],check['pending_normalization_ids'])
        self.assertEqual(sorted([pending,weak]),check['date_unverified_ids'])
        self.assertEqual([wrong],check['scope_mismatch_ids'])

    def test_two_way_known_v1_omission_and_later_update_stay_distinct(self):
        row,task=self.scope();a,b,c=['2501.72001','2501.72002','2501.72003'];self.index([a,b,c])
        store.one("UPDATE paper_index_state SET latest_version_at='2026-11-04T00:00:00Z' WHERE candidate_id=(SELECT id FROM research_candidates WHERE candidate_key=%s) RETURNING candidate_id",('arxiv:'+c,))
        row=self.record_scope(row,task,[a]);result=self.assert_equivalent([row])[row['id']]
        self.assertEqual([b],result['source_reference_missing_ids']);self.assertEqual([c],result['post_reference_update_ids'])

    def test_jsonb_category_scalar_equality_is_preserved_without_substring_matching(self):
        row,task=self.scope();a,b,c=['2501.73001','2501.73002','2501.73003'];self.index([a,b,c])
        for identifier,value in ((b,'cs.AIX'),(c,'cs.AI')):
            store.one("UPDATE research_candidates SET metadata=jsonb_set(metadata,'{categories}',%s) WHERE candidate_key=%s RETURNING id",(Jsonb(value),'arxiv:'+identifier))
        row=self.record_scope(row,task,[a]);result=self.assert_equivalent([row])[row['id']]
        self.assertEqual([c],result['source_reference_missing_ids'])

    def test_distinct_clipped_date_ranges_do_not_share_universe_rows(self):
        first,task=self.scope('2025-01-10','2025-01-10');a,b='2501.74001','2501.74002'
        self.index([a]);self.index([b],first='2025-01-11')
        first=self.record_scope(first,task,[a])
        with store.connection() as conn:
            sid=census._create(conn,first['campaign_id'],'cs.AI',date(2025,1,11),date(2025,1,11))
        other=store.one("SELECT * FROM pipeline_queue WHERE identity_key=%s",('submission-census:'+sid,))
        second=self.record_scope(census._row(sid),other,[b])
        result=self.assert_equivalent([first,second])
        self.assertEqual([],result[first['id']]['source_reference_missing_ids'])
        self.assertEqual([],result[second['id']]['source_reference_missing_ids'])

    def test_stale_input_generation_fails_closed_before_candidate_inspection(self):
        row,task=self.scope();row=self.record_scope(row,task,[])
        stale=copy.deepcopy(row);stale['generation']-=1
        with self.assertRaises(acquisition.AcquisitionError) as raised:
            census._inspect_reference_batch([stale])
        self.assertEqual('census_reference_changed_during_bulk_inspection',raised.exception.code)

    def test_old_policy_and_source_daily_clock_barriers_are_not_bypassed(self):
        row,task=self.scope();row=self.record_scope(row,task,[])
        store.one("UPDATE submission_census_pages SET coverage=coverage-'calendar_date_policy' WHERE scope_id=%s RETURNING id",(row['id'],))
        checks,policies=census._inspect_reference_batch([row]);self.assertFalse(policies[row['id']])
        self.assertEqual([],checks[row['id']]['missing_ids'])
        page=store.one('SELECT * FROM submission_census_pages WHERE scope_id=%s',(row['id'],))
        store.one("UPDATE submission_census_pages SET coverage=coverage||%s WHERE id=%s RETURNING id",(Jsonb({'feed_updated_at':'2026-11-03T00:00:00Z'}),page['id']))
        with store.connection() as conn:
            conn.execute('''INSERT INTO submission_census_pages(id,scope_id,generation,page_key,request_cursor,next_cursor,
              source_total,source_ids,raw_sha256,raw_path,source_url,coverage,unparsed,exhausted,checked_at)
              SELECT %s,scope_id,generation,%s,request_cursor,next_cursor,source_total,source_ids,raw_sha256,
                raw_path,source_url,coverage||%s,unparsed,exhausted,checked_at FROM submission_census_pages WHERE id=%s''',
              (store.identifier(),store.identifier(),Jsonb({'feed_updated_at':'2026-11-04T00:00:00Z'}),page['id']))
        with self.assertRaises(acquisition.AcquisitionError) as raised:census._inspect_reference_batch([row])
        self.assertEqual('source_index_snapshot_changed',raised.exception.code)

    def test_shared_inspection_connection_must_be_repeatable_read_and_read_only(self):
        row,task=self.scope();row=self.record_scope(row,task,[])
        with store.connection() as conn:
            with self.assertRaisesRegex(ValueError,'REPEATABLE READ READ ONLY'):
                census._inspect_reference_batch([row],connection=conn)
        with store.connection() as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            checks,policies=census._inspect_reference_batch([row],connection=conn)
            self.assertTrue(policies[row['id']]);self.assertEqual([],checks[row['id']]['missing_ids'])

    def test_configured_new_raw_volume_and_legacy_literal_digest_validation(self):
        import hashlib
        raw=b'<feed xmlns="http://www.w3.org/2005/Atom"><updated>2026-11-03T00:00:00-04:00</updated></feed>'
        with tempfile.TemporaryDirectory(prefix='synthetic-census-raw-') as folder:
            path=Path(folder)/'source.xml';path.write_bytes(raw)
            with patch.dict('os.environ',{'RT_RAW_DIR':folder}):
                coverage={'raw_path':str(path),'raw_sha256':hashlib.sha256(raw).hexdigest()}
                self.assertEqual('2026-11-03T04:00:00+00:00',census._index_clock(coverage).isoformat())
                self.assertIsNone(census._index_clock(dict(raw_path=str(path),raw_sha256='a'*64)))


if __name__=='__main__':
    import unittest
    unittest.main()

"""Synthetic ZIP fixtures and isolated PostgreSQL checkpoint tests.

No public archive is fetched and no production source records are altered.
"""
import copy
import gzip
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
import uuid
import zipfile
from contextlib import closing
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import acquisition,bulk_snapshot_scan as scan,history,store
from test_store import IsolatedPostgresTest


def record(identifier='2501.00001',first='Wed, 1 Jan 2025 12:00:00 GMT',categories='cs.AI',versions=None):
    return {'id':identifier,'title':'SYNTHETIC metadata fixture, not a real paper',
      'abstract':'SYNTHETIC: an algorithm with no topic-ranking keyword.',
      'authors':'Alice Example and Bob Test','authors_parsed':[['Example','Alice',''],['Test','Bob','Jr.']],
      'categories':categories,'versions':versions if versions is not None else [{'version':'v1','created':first}],
      'update_date':'2026-10-31','doi':None,'license':'https://arxiv.org/licenses/nonexclusive-distrib/1.0/'}


def converter_asset():
    return {'id':'synthetic-asset','archive_sha256':'a'*64,'member_name':'snapshot.json',
        'verified_at':'2026-11-03T00:00:00+00:00',
        'source_manifest':{'dataset':'Cornell-University/arxiv','dataset_version':310,
          'metadata_updated_at':'2026-10-31T23:52:22.713Z','license':'CC0-1.0 (metadata only)'}}


class SnapshotConverterTests(unittest.TestCase):
    def test_first_version_date_is_not_update_or_latest_date(self):
        value=record(versions=[{'version':'v2','created':'Fri, 31 Oct 2025 23:00:00 GMT'},
            {'version':'v1','created':'Sun, 3 Nov 2024 00:00:00 GMT'}])
        result=scan.convert_record(value,converter_asset(),18,101,'b'*64,302)
        meta=result['metadata']
        self.assertEqual('2024-11-03T00:00:00+00:00',meta['first_submitted_at'])
        self.assertEqual('2025-10-31T23:00:00+00:00',meta['latest_version_at'])
        self.assertEqual('2501.00001v2',meta['arxiv_id'])
        self.assertEqual('verified_snapshot_v1_history',meta['first_submission_status'])
        self.assertEqual(scan.SOURCE,meta['metadata_source'])
        self.assertEqual(18,meta['metadata_locator']['line_number'])
        self.assertEqual('b'*64,meta['metadata_locator']['raw_record_sha256'])
        self.assertEqual(['v1','v2'],[v['version'] for v in meta['version_history']])
        self.assertEqual('https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/310',meta['source_url'])

    def test_missing_v1_never_uses_latest_date_or_identifier_month(self):
        value=record(versions=[{'version':'v2','created':'Fri, 31 Oct 2025 23:00:00 GMT'}])
        meta=scan.convert_record(value,converter_asset(),1,0,'a'*64,300)['metadata']
        self.assertIsNone(meta['first_submitted_at'])
        self.assertEqual('unknown_date',meta['first_submission_status'])
        self.assertEqual('2026-10-31',meta['snapshot_source_update_date'])

    def test_author_names_preserve_components_without_affiliation_inference(self):
        meta=scan.convert_record(record(),converter_asset(),1,0,'a'*64,300)['metadata']
        self.assertEqual(['Alice Example','Bob Test Jr.'],[a['name'] for a in meta['authors']])
        self.assertEqual(['Test','Bob','Jr.'],meta['authors'][1]['source_components'])
        self.assertEqual([],meta['affiliations'])
        self.assertFalse(meta['fulltext_analyzed'])
        self.assertEqual('metadata_only',meta['content_status'])
        self.assertEqual('https://arxiv.org/licenses/nonexclusive-distrib/1.0/',meta['license'])

    def test_invalid_or_naive_v1_date_remains_unknown(self):
        for value in ('2025-01-01T00:00:00','not a timestamp','2025-02-30'):
            with self.subTest(value=value):
                meta=scan.convert_record(record(first=value),converter_asset(),1,0,'a'*64,300)['metadata']
                self.assertIsNone(meta['first_submitted_at'])
        self.assertEqual('2025-01-01T00:00:00+00:00',scan._date('2025-01-01T01:00:00+01:00'))


class SnapshotScanIntegrityTests(IsolatedPostgresTest):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory(prefix='rt-snapshot-synthetic-')
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(scan.close_all)
        self.environment_root=patch.dict(os.environ,{'RT_BULK_SNAPSHOT_DIR':self.directory.name})
        self.environment_root.start();self.addCleanup(self.environment_root.stop)

    def asset_task(self,records,batch_lines=2,categories=None):
        identifier='synthetic-'+uuid.uuid4().hex
        member='arxiv-metadata-oai-snapshot.json'
        raw=b''.join((item if isinstance(item,bytes) else (json.dumps(item)+'\n').encode('utf-8')) for item in records)
        path=Path(self.directory.name)/(identifier+'.zip')
        with zipfile.ZipFile(path,'x',compression=zipfile.ZIP_DEFLATED) as archive:archive.writestr(member,raw)
        with zipfile.ZipFile(path) as archive:info=archive.getinfo(member)
        sha=hashlib.sha256(path.read_bytes()).hexdigest()
        manifest={'dataset':'Cornell-University/arxiv','dataset_version':310,'expected_archive_bytes':path.stat().st_size,
          'expected_member_bytes':len(raw),'metadata_updated_at':'2026-10-31T23:52:22.713Z','synthetic':True}
        asset=store.one('''INSERT INTO bulk_snapshot_assets(id,source_manifest,archive_path,partial_path,archive_sha256,
          archive_bytes,member_name,member_uncompressed_bytes,member_crc32,state,verified_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'verified',now()) RETURNING *''',
          (identifier,Jsonb(manifest),str(path),str(path)+'.partial',sha,path.stat().st_size,member,len(raw),info.CRC))
        payload={'snapshot_id':identifier,'batch_lines':batch_lines,'start_date':'2024-11-03','end_date':'2026-11-02',
            'categories':categories or ['cs.AI','cs.CR'],'priority':'synthetic_test'}
        with store.connection() as conn:
            task_id=history.enqueue(conn,'historical','bulk_snapshot_scan','synthetic-scan:'+uuid.uuid4().hex,payload)
        return asset,store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,))

    def run_to_end(self,task):
        for _ in range(20):
            scan.process(task)
            status=store.one('SELECT * FROM bulk_snapshot_scans WHERE id=%s',(task['id'],))
            if status['state'].startswith('completed'):return status
        self.fail('Synthetic scanner did not reach source EOF')

    def packets(self,task):
        return store.rows("SELECT payload FROM pipeline_queue WHERE kind='bulk_metadata_page' AND payload->>'job_id'=%s ORDER BY created_at,id",(task['id'],))

    def candidates(self,task):
        result=[]
        for row in self.packets(task):
            payload=row['payload'];raw=Path(payload['candidate_path']).read_bytes()
            self.assertEqual(payload['candidate_sha256'],hashlib.sha256(raw).hexdigest())
            data=gzip.decompress(raw)
            self.assertEqual(payload['candidate_content_sha256'],hashlib.sha256(data).hexdigest())
            items=[json.loads(line) for line in data.splitlines()]
            self.assertEqual(payload['candidate_count'],len(items))
            self.assertEqual('jsonl-gzip-v1',payload['candidate_format'])
            self.assertNotIn('candidates',payload)
            self.assertEqual(len(items),len({item['candidate_key'] for item in items}))
            result.extend(items)
        return result

    def test_all_matches_unknown_dates_and_cross_categories_survive_multiple_batches(self):
        fixtures=[record('2501.00001'),record('2501.00002',categories='cs.CR'),
          record('2501.00003',versions=[]),record('2501.00004',first='Sat, 2 Nov 2024 00:00:00 GMT'),
          record('2501.00005',categories='math.AG'),record('2501.00006',first='Mon, 2 Nov 2026 23:59:59 GMT')]
        asset,task=self.asset_task(fixtures)
        result=self.run_to_end(task);candidates=self.candidates(task)
        self.assertEqual('completed',result['state'])
        self.assertEqual(6,result['total_records'])
        self.assertEqual(4,result['matched_records'])
        self.assertEqual(1,result['unknown_date_records'])
        self.assertEqual(3,result['batch_count'])
        self.assertEqual({'2501.00001','2501.00002','2501.00003','2501.00006'},
            {item['metadata']['canonical_arxiv_id'] for item in candidates})
        self.assertEqual(4,store.one('SELECT count(*) AS n FROM bulk_snapshot_record_ids WHERE snapshot_id=%s',(asset['id'],))['n'])
        with closing(sqlite3.connect(result['cursor']['audit_path'])) as audit:
            self.assertEqual(6,audit.execute('SELECT count(*) FROM source_ids').fetchone()[0])
            counts=json.loads(audit.execute("SELECT value FROM scan_meta WHERE key='source_identity_counts'").fetchone()[0])
            self.assertEqual(6,counts['source_unique_ids'])
            self.assertEqual(4,counts['selected_unique_ids'])
            self.assertEqual('true',audit.execute("SELECT value FROM scan_meta WHERE key='scan_complete'").fetchone()[0])
        self.assertTrue(all(not item['metadata']['fulltext_analyzed'] for item in candidates))

    def test_pg_rollback_then_retry_reuses_source_evidence_without_false_duplicates(self):
        asset,task=self.asset_task([record('2502.00001'),record('2502.00002'),record('2502.00003')])
        with patch.object(history,'enqueue',side_effect=RuntimeError('SYNTHETIC dispatch interruption')):
            with self.assertRaisesRegex(RuntimeError,'SYNTHETIC'):scan.process(task)
        checkpoint=store.one('SELECT * FROM bulk_snapshot_scans WHERE id=%s',(task['id'],))
        self.assertEqual(0,checkpoint['line_number'])
        self.assertEqual([],self.packets(task))
        result=self.run_to_end(task)
        self.assertEqual(3,result['total_records'])
        self.assertEqual(0,result['duplicate_records'])
        self.assertEqual(3,len(self.candidates(task)))

    def test_new_reader_resumes_at_exact_uncompressed_byte_and_line(self):
        asset,task=self.asset_task([record('2503.00001'),record('2503.00002'),record('2503.00003')])
        cursor=scan.process(task)
        self.assertEqual(2,cursor['line_number']);self.assertGreater(cursor['member_byte_offset'],0)
        scan.close_reader(task['id'])
        result=self.run_to_end(task)
        self.assertEqual(3,result['total_records'])
        self.assertEqual(0,result['duplicate_records'])
        self.assertEqual([1,2,3],sorted(item['metadata']['snapshot_line_number'] for item in self.candidates(task)))

    def test_duplicate_observations_are_kept_in_distinct_copy_packets_and_reported(self):
        asset,task=self.asset_task([record('2504.00001'),record('2504.00001'),record('2504.00002')],batch_lines=10)
        result=self.run_to_end(task)
        self.assertEqual('completed_with_gaps',result['state'])
        self.assertEqual(1,result['duplicate_records'])
        self.assertEqual(3,len(self.candidates(task)))
        self.assertEqual(2,len(self.packets(task)))
        self.assertEqual(2,store.one('SELECT count(*) AS n FROM bulk_snapshot_record_ids WHERE snapshot_id=%s',(asset['id'],))['n'])

    def test_bad_source_line_is_quarantined_with_locator_without_losing_other_matches(self):
        asset,task=self.asset_task([record('2505.00001'),b'{this is malformed JSON}\n',record('2505.00002')])
        result=self.run_to_end(task)
        self.assertEqual('completed_with_gaps',result['state'])
        self.assertEqual(1,result['unparsed_records'])
        self.assertEqual(2,len(self.candidates(task)))
        quarantine=store.one("SELECT payload FROM pipeline_queue WHERE kind='parse_quarantine' AND payload->'coverage'->>'snapshot_asset_id'=%s",(asset['id'],))
        self.assertEqual(2,quarantine['payload']['records'][0]['locator']['line_number'])
        self.assertEqual(asset['archive_sha256'],quarantine['payload']['records'][0]['locator']['archive_sha256'])

    def test_receipt_and_current_archive_integrity_are_required(self):
        for changed in ('state','sha','crc'):
            with self.subTest(changed=changed):
                asset,task=self.asset_task([record('2506.00001')])
                if changed=='state':store.one("UPDATE bulk_snapshot_assets SET state='downloaded' WHERE id=%s RETURNING id",(asset['id'],))
                elif changed=='sha':store.one('UPDATE bulk_snapshot_assets SET archive_sha256=%s WHERE id=%s RETURNING id',('b'*64,asset['id']))
                else:store.one('UPDATE bulk_snapshot_assets SET member_crc32=member_crc32+1 WHERE id=%s RETURNING id',(asset['id'],))
                with self.assertRaises(acquisition.AcquisitionError):scan.process(task)
                self.assertEqual([],self.packets(task))

    def test_completed_audit_receipt_can_be_repaired_after_interrupted_eof_handoff(self):
        asset,task=self.asset_task([record('2507.00001')])
        with patch.object(scan,'_finish_audit',side_effect=RuntimeError('SYNTHETIC EOF receipt failure')):
            with self.assertRaisesRegex(RuntimeError,'SYNTHETIC'):scan.process(task)
        self.assertEqual('completed',store.one('SELECT state FROM bulk_snapshot_scans WHERE id=%s',(task['id'],))['state'])
        result=scan.process(task)
        with closing(sqlite3.connect(result['audit_path'])) as audit:
            self.assertEqual('true',audit.execute("SELECT value FROM scan_meta WHERE key='scan_complete'").fetchone()[0])
        self.assertEqual(1,len(self.candidates(task)))

    def test_changing_scope_after_checkpoint_is_rejected_before_more_records(self):
        asset,task=self.asset_task([record('2508.00001'),record('2508.00002'),record('2508.00003')])
        scan.process(task)
        task['payload']['start_date']='2025-01-02'
        with self.assertRaises(acquisition.AcquisitionError):scan.process(task)
        self.assertEqual(2,store.one('SELECT line_number FROM bulk_snapshot_scans WHERE id=%s',(task['id'],))['line_number'])


if __name__=='__main__':unittest.main()

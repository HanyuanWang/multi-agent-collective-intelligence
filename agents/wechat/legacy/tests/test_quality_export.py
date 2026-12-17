"""Offline tests: no production DB reads, exports or HTTP calls."""
import copy
import csv
import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_quality_export as export


def synthetic_snapshot():
    now=datetime(2026,11,3,10,tzinfo=timezone.utc)
    data={name:[] for name in tuple(export.reports.TABLES)+export.EXTRA_TABLES}
    data.update(cutoff_at=now,schema='isolated_fixture',ready=True,selected_root_run_id='full',
      selected_campaign_run_ids=['full'],jobs=[],logs=[],articles=[],facts=[],account_request_batches=[])
    data['quality_runs']=[{'id':'full','status':'REVIEW_REQUIRED','agent_version':'synthetic',
      'window_start':datetime(2025,1,1,tzinfo=timezone.utc),'window_end':now,'started_at':now,
      'parameters':{'raw_company_ids':['co'],'raw_funding_event_ids':[]}}]
    data['companies']=[{'id':'co','name':'=可能被表格执行的文本,"原文"\n换行','data':{'cookie':'private-fixture-cookie'}}]
    data['verification_claims']=[{'id':'claim','run_id':'full','record_type':'company',
      'raw_record_id':'co','field':'identity','status':'INSUFFICIENT_EVIDENCE',
      'raw_value':'reported-name','proposed_value':None,'created_at':now,'updated_at':now,
      'reason':'仅原文披露','evidence_count':0,'context':{'authorization':'private-fixture-auth'}}]
    data['jobs']=[{'id':'j','payload':{'run_id':'full'},'kind':'quality_entity','status':'partial'}]
    return data


class SafeExportTests(unittest.TestCase):
    def test_secrets_removed_but_public_source_identity_not_rewritten(self):
        url='https://mp.weixin.qq.com/s?__biz=MzA%3D%3D&mid=1&sn=public-article'
        cleaned=export.safe({'url':url,'headers':{'Cookie':'session-one; other-two','Authorization':'Bearer three'},
          'DSN':'postgresql://user:password@localhost/db','error':'Cookie: wxsid=private; wrticket=private\nnext',
          'link':'https://person:private@example.test/a?token=private&mid=123','authorization_confirmed':False})
        text=json.dumps(cleaned)
        self.assertEqual(cleaned['url'],url)
        self.assertFalse(cleaned['authorization_confirmed'])
        for secret in ('session-one','other-two','Bearer three','user:password','wxsid=private','wrticket=private','token=private','person:private'):
            self.assertNotIn(secret,text)
        self.assertIn('mid=123',cleaned['link'])

    def test_pending_work_creates_no_package_or_false_final_result(self):
        data=synthetic_snapshot();data['jobs'][0]['status']='quota_exhausted'
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'exports'
            with self.assertRaises(export.CampaignNotFinished):export.export_snapshot(data,root)
            self.assertFalse(root.exists())
        data=synthetic_snapshot();data['quality_runs'][0]['status']='RUNNING'
        self.assertFalse(export.preflight(data)['ready_to_export'])

    def test_full_rows_manifest_integrity_csv_and_repeated_exports_append(self):
        data=synthetic_snapshot();original=copy.deepcopy(data)
        data['quality_corrections']=[{'id':'retracted','run_id':'full','record_type':'company',
          'raw_record_id':'co','field':'website','old_value':'original-raw-value','new_value':'withdrawn-proposal',
          'status':'RETRACTED','reason':'source validity withdrawn'},
          {'id':'superseded','run_id':'full','record_type':'company','raw_record_id':'co','field':'core_product',
          'old_value':None,'new_value':'obsolete-proposal','status':'SUPERSEDED_BY_VALIDITY_REVIEW','reason':'superseded'},
          {'id':'active','run_id':'full','record_type':'company','raw_record_id':'co','field':'canonical_name',
          'old_value':'raw','new_value':'confirmed','status':'APPLIED_TO_TRUSTED_LAYER','reason':'independent evidence'},
          {'id':'format-only','run_id':'full','record_type':'funding','raw_record_id':'event','field':'amount_original',
          'old_value':'7亿人民币','new_value':'7亿元','status':'NORMALIZATION_ONLY','reason':'same value and unit'}]
        with tempfile.TemporaryDirectory() as folder:
            first=Path(export.export_snapshot(data,folder)['package'])
            second=Path(export.export_snapshot(data,folder)['package'])
            self.assertNotEqual(first,second)
            self.assertTrue(first.exists() and second.exists())
            manifest=json.loads((first/'manifest.json').read_text('utf-8'))
            for item in manifest['files']:
                f=first/item['path']
                self.assertEqual(f.stat().st_size,item['bytes'])
                self.assertEqual(hashlib.sha256(f.read_bytes()).hexdigest(),item['sha256'])
            recorded=(first/'manifest.sha256').read_text('ascii').split()[0]
            self.assertEqual(recorded,hashlib.sha256((first/'manifest.json').read_bytes()).hexdigest())
            entities=json.loads((first/'entities.json').read_text('utf-8'))
            self.assertEqual(entities['total'],1)
            self.assertEqual(entities['items'][0]['identity_status'],'NOT_REVIEWED')
            self.assertEqual(entities['items'][0]['raw_data']['cookie'],'[REDACTED]')
            with (first/'entities.csv').open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
            self.assertEqual(rows[0]['raw_name'],"'"+original['companies'][0]['name'])
            self.assertEqual(json.loads((first/'field_claims.json').read_text('utf-8'))['total'],1)
            self.assertEqual(set(json.loads((first/'acceptance_index.json').read_text('utf-8'))['sections']),set('ABCDEFGH'))
            corrections=json.loads((first/'corrections.json').read_text('utf-8'))
            self.assertEqual(corrections['total'],4)
            self.assertEqual(corrections['items'][0]['old_value'],'original-raw-value')
            self.assertEqual(corrections['items'][0]['new_value'],'withdrawn-proposal')
            summary=json.loads((first/'summary.json').read_text('utf-8'))
            self.assertEqual(summary['corrections_completed_active'],1)
            self.assertEqual(summary['normalization_only_corrections'],1)
            self.assertEqual(summary['corrections_retracted_or_superseded'],2)
            inventory=json.loads((first/'source_inventory.json').read_text('utf-8'))
            expected={p.relative_to(ROOT).as_posix() for p in (ROOT/'migrations').glob('*.sql')}
            self.assertEqual({r['path'] for r in inventory if r['path'].startswith('migrations/')},expected)
            for migration in expected:self.assertTrue((first/'source'/migration).exists())
            self.assertEqual(data['companies'],original['companies'])

    def test_campaign_descendants_keep_original_full_campaign(self):
        data=synthetic_snapshot();root=data['quality_runs'][0]
        child={**root,'id':'child','parameters':{'parent_run_id':'full','root_run_id':'full'}}
        separate={**root,'id':'unrelated','parameters':{}}
        resolved,ids=export.campaign_ids([root,child,separate],'child')
        self.assertEqual(resolved['id'],'full');self.assertEqual(ids,{'full','child'})


if __name__=='__main__':unittest.main()

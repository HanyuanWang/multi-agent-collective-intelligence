"""Storage/content/budget correctness; synthetic sources, never corpus proof."""
import hashlib,os,sys,tempfile,unittest
from pathlib import Path
from datetime import date,timedelta
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import acquisition as a,fulltext_runtime as f,pipeline,store
from test_store import IsolatedPostgresTest

class RawStorageTests(unittest.TestCase):
    def test_new_volume_and_legacy_assets_are_both_resumable(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);data=root/'legacy';new=root/'new';(data/'raw').mkdir(parents=True)
            body=b'SYNTHETIC saved source';digest=hashlib.sha256(body).hexdigest()
            old=data/'raw'/digest;old.write_bytes(body)
            with patch.dict(os.environ,{'RT_DATA_DIR':str(data),'RT_RAW_DIR':str(new)}):
                self.assertEqual(old,fpath:=a.raw_asset(digest));self.assertTrue(a.allowed_raw_path(fpath))
                self.assertTrue(a.allowed_raw_path(new/digest));self.assertFalse(a.allowed_raw_path(root/'unrelated-secret'))
                self.assertEqual(new/('a'*64),a.raw_asset('a'*64));self.assertEqual(body,old.read_bytes())
                with self.assertRaises(a.AcquisitionError):a.raw_asset('../secret')
    def test_relative_new_storage_configuration_is_rejected(self):
        with patch.dict(os.environ,{'RT_RAW_DIR':'relative/path'}):
            with self.assertRaises(a.AcquisitionError):a.raw_dir()
    def test_content_identity_coalesces_metadata_not_paper_versions(self):
        self.assertEqual(f.content_identity('p',{'arxiv_id':'2501.12345v3'},'metadata-A'),f.content_identity('p',{'arxiv_id':'2501.12345v3'},'metadata-B'))
        self.assertNotEqual(f.content_identity('p',{'arxiv_id':'2501.12345v3'},'A'),f.content_identity('p',{'arxiv_id':'2501.12345v4'},'A'))
        self.assertNotEqual(f.content_identity('p',{},'A'),f.content_identity('p',{},'B'))
    def test_cached_content_requires_exact_version_and_original_raw_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);body=b'SYNTHETIC whole paper';digest=hashlib.sha256(body).hexdigest();path=root/digest;path.write_bytes(body)
            row={'artifact_id':'a','version_id':'v','version':'v2','raw_sha256':digest,'artifact_key':'arxiv:2501.12345','raw_path':str(path),'content_status':'fulltext_acquired','sections':10}
            with patch.dict(os.environ,{'RT_RAW_DIR':str(root)}),patch.object(store,'one',return_value=row):
                self.assertEqual(row,f.cached_content({'candidate_key':'arxiv:2501.12345'},{'arxiv_id':'2501.12345v2'}))
                self.assertIsNone(f.cached_content({'candidate_key':'arxiv:2501.12345'},{'arxiv_id':'2501.12345v3'}))
                path.write_bytes(b'CORRUPTED');self.assertIsNone(f.cached_content({'candidate_key':'arxiv:2501.12345'},{'arxiv_id':'2501.12345v2'}))

class FulltextBudgetTests(IsolatedPostgresTest):
    def setUp(self):
        store.one("INSERT INTO budget_windows(role,daily_limit,used) VALUES('fulltext',5,0) ON CONFLICT(role) DO UPDATE SET daily_limit=5,used=0,window_start=CURRENT_DATE RETURNING role")
    def test_busy_without_network_is_refunded_and_refund_is_idempotent(self):
        ticket={};self.assertTrue(pipeline.reserve_budget('fulltext',ticket)[0])
        self.assertTrue(f.refund_unstarted(ticket,a.AcquisitionError('busy',code='provider_busy')))
        self.assertFalse(f.refund_unstarted(ticket,a.AcquisitionError('busy',code='provider_busy')))
        self.assertEqual(0,store.one("SELECT used FROM budget_windows WHERE role='fulltext'")['used'])
    def test_http_failure_consumes_attempt_but_cooldown_does_not(self):
        ticket={};pipeline.reserve_budget('fulltext',ticket)
        self.assertFalse(f.refund_unstarted(ticket,a.AcquisitionError('HTTP429',code='rate_limited',request_started=True)))
        self.assertEqual(1,store.one("SELECT used FROM budget_windows WHERE role='fulltext'")['used'])
        self.assertTrue(f.refund_unstarted(ticket,a.AcquisitionError('cooldown',code='rate_limited',request_started=False)))
    def test_old_day_refund_cannot_decrement_new_day_budget(self):
        ticket={'role':'fulltext','window_start':date(2000,1,1)}
        self.assertFalse(f.refund_unstarted(ticket,a.AcquisitionError('busy',code='provider_busy')))
        self.assertEqual(0,store.one("SELECT used FROM budget_windows WHERE role='fulltext'")['used'])

if __name__=='__main__':unittest.main()

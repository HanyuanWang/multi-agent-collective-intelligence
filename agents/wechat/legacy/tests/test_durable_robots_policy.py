import sys,json,unittest,tempfile,hashlib,time
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_acquisition as a
class DurableRobotsPolicyGuards(unittest.TestCase):
 def setUp(self):
  out=ROOT/'acceptance/quantitative-all-5138-20261106/tests';out.mkdir(parents=True,exist_ok=True)
  self.tmp=tempfile.TemporaryDirectory(dir=out);self.p=patch.object(a,'PUBLIC_ROBOTS_ROOT',Path(self.tmp.name));self.p.start();self.old=dict(a._ROBOTS);a._ROBOTS.clear();self.origin='https://robots-policy.example.test'
 def tearDown(self):a._ROBOTS.clear();a._ROBOTS.update(self.old);self.p.stop();self.tmp.cleanup()
 def policy(self):return {'status_code':200,'transport_kind':'validated_public_http','text':'User-agent: *\nDisallow: /private\nCrawl-delay: 20'}
 def test_cross_process_reuse_preserves_disallow_and_crawl_delay(self):
  with patch.object(a,'fetch_public',return_value=self.policy()) as fetch:a._check_robots(self.origin+'/public');self.assertEqual(fetch.call_count,1)
  a._ROBOTS.clear()
  with patch.object(a,'fetch_public',side_effect=AssertionError('fresh cache must avoid a new robots GET')):
   a._check_robots(self.origin+'/public')
   with self.assertRaises(a.AccessRestricted):a._check_robots(self.origin+'/private')
  self.assertEqual(a._robots_interval(self.origin+'/public'),20)
 def test_stale_policy_requires_real_recheck(self):
  a._save_robots_policy_cache(self.origin,200,'User-agent: *\nDisallow: /')
  p=next(Path(self.tmp.name).glob('*.json'));r=json.loads(p.read_text('utf-8'));r['observed_at']=time.time()-3601;p.write_text(json.dumps(r),'utf-8')
  with patch.object(a,'fetch_public',return_value=self.policy()) as fetch:a._check_robots(self.origin+'/public');self.assertEqual(fetch.call_count,1)
 def test_corrupt_policy_cannot_silently_grant_access(self):
  a._save_robots_policy_cache(self.origin,200,'User-agent: *\nDisallow: /')
  p=next(Path(self.tmp.name).glob('*.json'));r=json.loads(p.read_text('utf-8'));r['text']='User-agent: *\nAllow: /';p.write_text(json.dumps(r),'utf-8')
  error=a.AccessRestricted('HTTP 403');error.status_code=403
  with patch.object(a,'fetch_public',side_effect=error):
   with self.assertRaises(a.AccessRestricted):a._check_robots(self.origin+'/public')
 def test_auth_failure_never_saved_as_allow_policy(self):
  error=a.AccessRestricted('HTTP 401');error.status_code=401
  with patch.object(a,'fetch_public',side_effect=error):
   with self.assertRaises(a.AccessRestricted):a._check_robots(self.origin+'/public')
  self.assertEqual(list(Path(self.tmp.name).glob('*.json')),[])
 def test_actual_404_policy_can_be_cached_but_not_authorization(self):
  error=a.AcquisitionError('HTTP 404');error.status_code=404
  with patch.object(a,'fetch_public',side_effect=error):a._check_robots(self.origin+'/public')
  a._ROBOTS.clear()
  with patch.object(a,'fetch_public',side_effect=AssertionError('no duplicate robots GET')):a._check_robots(self.origin+'/public')
  with self.assertRaises(ValueError):a._save_robots_policy_cache(self.origin,403,'')
if __name__=='__main__':unittest.main()

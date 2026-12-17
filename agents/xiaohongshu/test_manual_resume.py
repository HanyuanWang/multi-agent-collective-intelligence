import io,json,unittest
from unittest.mock import patch
from browser_cdp import probe_manual_resume

class ManualResumeTests(unittest.TestCase):
 def test_homepage_does_not_override_challenge(self):
  tabs=[{'type':'page','url':'https://www.xiaohongshu.com/explore'},
        {'type':'page','url':'https://www.xiaohongshu.com/website-login/captcha'}]
  with patch('browser_cdp.urllib.request.urlopen',return_value=io.BytesIO(json.dumps(tabs).encode())),patch('browser_cdp.probe') as home:
   self.assertEqual(probe_manual_resume()['status'],'blocked')
   home.assert_not_called()
 def test_completed_challenge_still_requires_login_check(self):
  tabs=[{'type':'page','url':'https://www.xiaohongshu.com/explore'}]
  with patch('browser_cdp.urllib.request.urlopen',return_value=io.BytesIO(json.dumps(tabs).encode())),patch('browser_cdp.probe',return_value={'status':'login_required'}) as home:
   self.assertEqual(probe_manual_resume()['status'],'login_required')
   home.assert_called_once()

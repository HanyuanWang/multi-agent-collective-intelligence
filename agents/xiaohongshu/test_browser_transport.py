import io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import MagicMock,patch
from browser_cdp import probe,BrowserBlocked

class ExistingTabTransportTests(unittest.TestCase):
 def pages(self):return [{'id':'one','type':'page','url':'https://www.xiaohongshu.com/explore'}, {'id':'two','type':'page','url':'https://www.xiaohongshu.com/livelist'}]
 def test_frozen_tab_can_use_same_session_existing_tab(self):
  first=MagicMock();first.evaluate.side_effect=TimeoutError()
  second=MagicMock();second.evaluate.return_value={'signed':True,'url':'https://www.xiaohongshu.com/livelist'}
  with tempfile.TemporaryDirectory() as tmp,patch('browser_cdp.HOME_FILE',Path(tmp)/'home.json'),patch('browser_cdp.urllib.request.urlopen',return_value=io.BytesIO(json.dumps(self.pages()).encode())),patch('browser_cdp.CDP',side_effect=[first,second]) as factory:
   self.assertEqual(probe()['status'],'ready')
   self.assertEqual(factory.call_count,2)
   second.call.assert_called_once_with('Page.bringToFront')
 def test_actual_restriction_never_tries_another_tab(self):
  first=MagicMock();first.evaluate.return_value={'signed':True}
  with tempfile.TemporaryDirectory() as tmp,patch('browser_cdp.HOME_FILE',Path(tmp)/'home.json'),patch('browser_cdp.urllib.request.urlopen',return_value=io.BytesIO(json.dumps(self.pages()).encode())),patch('browser_cdp.CDP',return_value=first) as factory:
   factory.check.side_effect=BrowserBlocked('ACCESS_RESTRICTED: platform check')
   self.assertEqual(probe()['status'],'blocked')
   self.assertEqual(factory.call_count,1)
 def test_any_visible_challenge_blocks_before_probe(self):
  tabs=self.pages()+[{'id':'challenge','type':'page','url':'https://www.xiaohongshu.com/website-login/captcha'}]
  with patch('browser_cdp.urllib.request.urlopen',return_value=io.BytesIO(json.dumps(tabs).encode())),patch('browser_cdp.CDP') as factory:
   self.assertEqual(probe()['status'],'blocked')
   factory.assert_not_called()
 def test_blank_navigation_does_not_claim_logout(self):
  first=MagicMock();first.evaluate.return_value={'signed':False,'login':False}
  with tempfile.TemporaryDirectory() as tmp,patch('browser_cdp.HOME_FILE',Path(tmp)/'home.json'),patch('browser_cdp.urllib.request.urlopen',return_value=io.BytesIO(json.dumps(self.pages()).encode())),patch('browser_cdp.CDP',return_value=first):
   self.assertEqual(probe()['status'],'disconnected')

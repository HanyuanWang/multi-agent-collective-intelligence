import datetime,unittest
from unittest.mock import MagicMock,patch
from worker import tick

class RecoveryCooldownTests(unittest.TestCase):
 def assert_no_navigation(self,state):
  lock=MagicMock();lock.execute.return_value.fetchone.return_value={'ok':True}
  state_db=MagicMock();state_db.execute.return_value.fetchone.return_value=state
  contexts=[]
  for conn in [lock,state_db]:
   ctx=MagicMock();ctx.__enter__.return_value=conn;contexts.append(ctx)
  with patch('worker.s.db',side_effect=contexts),patch('worker.probe') as probe:
   self.assertFalse(tick())
   probe.assert_not_called()
 def test_cooling_session_does_not_access_browser(self):
  self.assert_no_navigation({'status':'ready','next_allowed_at':datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(minutes=3)})
 def test_cooldown_expiry_does_not_override_captcha(self):
  self.assert_no_navigation({'status':'blocked','next_allowed_at':datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(minutes=1)})

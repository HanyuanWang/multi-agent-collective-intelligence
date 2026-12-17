import sys,unittest
from pathlib import Path
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_verification_net as net
import wi_channels as channels
class InheritedHoldConditionGuards(unittest.TestCase):
 def row(self,state,seconds=None):return {'state':state,'retry_at':datetime.now(timezone.utc)+timedelta(seconds=seconds) if seconds is not None else None,'next_allowed_condition':'Actual configured retry condition'}
 def test_expired_explicit_rate_time_allows_normal_admission_check(self):
  row=self.row('RATE_LIMITED',-10);before=dict(row)
  with patch.object(net.db,'rows',return_value=[row]):self.assertIsNone(net.inherited_hold('https://ordinary.example.test/report'))
  self.assertEqual(row,before)
 def test_auth_never_expires_by_time(self):
  with patch.object(net.db,'rows',return_value=[self.row('AUTH_REQUIRED',-10)]):
   with self.assertRaises(channels.ChannelBlocked):net.inherited_hold('https://ordinary.example.test/report')
 def test_future_and_unknown_rate_wait(self):
  for row in [self.row('RATE_LIMITED',60),self.row('RATE_LIMITED')]:
   with patch.object(net.db,'rows',return_value=[row]):
    with self.assertRaises(channels.ChannelBlocked):net.inherited_hold('https://ordinary.example.test/report')
 def test_expired_rate_does_not_hide_older_active_auth(self):
  with patch.object(net.db,'rows',return_value=[self.row('RATE_LIMITED',-10),self.row('AUTH_REQUIRED')]):
   with self.assertRaises(channels.ChannelBlocked):net.inherited_hold('https://ordinary.example.test/report')
 def test_malformed_rate_time_fails_closed(self):
  row=self.row('RATE_LIMITED');row['retry_at']='invalid'
  with patch.object(net.db,'rows',return_value=[row]):
   with self.assertRaises(channels.ChannelBlocked):net.inherited_hold('https://ordinary.example.test/report')
if __name__=='__main__':unittest.main()

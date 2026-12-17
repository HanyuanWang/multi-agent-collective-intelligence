import pg_store
import datetime,unittest
from contextlib import contextmanager
from unittest.mock import patch
import model_review as review

class DeepQueuePriorityTests(unittest.TestCase):
 def run_dispatch(self,pending,deep,age,calls=1):
  now=datetime.datetime.now(datetime.timezone.utc)
  answers=iter([{'n':pending,'oldest':now},{'n':deep,'oldest':now-datetime.timedelta(seconds=age)},{'n':calls}])
  class Cursor:
   def fetchone(self):return next(answers)
  class Connection:
   def execute(self,*args):return Cursor()
  @contextmanager
  def database():yield Connection()
  with patch.object(review.s,'db',database),patch.object(review,'run_extract_batch',return_value={'status':'extract'}),patch.object(review,'run_screen_batch',return_value={'status':'screen'}):return review.run_batch()['status']
 def test_specific_event_backlog_is_not_starved_by_more_screening(self):
  self.assertEqual(self.run_dispatch(100,47,10),'extract')
 def test_old_small_extraction_batch_is_processed(self):
  self.assertEqual(self.run_dispatch(100,2,200),'extract')
 def test_fresh_small_queue_can_keep_screening(self):
  self.assertEqual(self.run_dispatch(100,1,10),'screen')
 def test_daily_limit_still_stops_all_model_work(self):
  self.assertEqual(self.run_dispatch(100,47,200,100000),'daily_budget_pause')

 def test_timeout_is_identified_without_logging_message(self):
  self.assertEqual(review.model_failure_code(ValueError('ChatGPT 请求中断或超时，请检查网络后重试。')),'timeout_or_transport')
 def test_untrusted_error_text_is_not_a_log_code(self):
  self.assertEqual(review.model_failure_code(ValueError('secret-access-token=fixture')),'provider_or_validation_error')

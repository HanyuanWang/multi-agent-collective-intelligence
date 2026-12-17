"""Different upstreams progress independently; same upstream remains serialized."""
import os,tempfile,threading,unittest
from unittest.mock import patch
from rt_agent import acquisition

class ProviderParallelismTests(unittest.TestCase):
    def test_blocked_provider_does_not_hold_unrelated_provider(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'RT_DATA_DIR':folder}):
            entered=threading.Event();release=threading.Event();errors=[]
            def hold():
                try:
                    with acquisition._provider_lock('synthetic-a'):
                        entered.set();release.wait(5)
                except Exception as exc:errors.append(exc)
            thread=threading.Thread(target=hold);thread.start()
            try:
                self.assertTrue(entered.wait(2))
                with acquisition._provider_lock('synthetic-b'):
                    self.assertFalse(release.is_set())
                with self.assertRaises(acquisition.AcquisitionError) as error:
                    with acquisition._provider_lock('synthetic-a'):pass
                self.assertEqual('provider_busy',error.exception.code)
            finally:release.set();thread.join(3)
            self.assertFalse(thread.is_alive());self.assertFalse(errors)

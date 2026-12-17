"""Offline assertions for transport pause states and honest completion receipts."""
import sys
from contextlib import nullcontext
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime,timezone
sys.path[:0]=[str(Path(__file__).resolve().parents[2]/'.local-deps'),str(Path(__file__).resolve().parents[1])]
import wi_worker as worker
from wi_weread import WeReadUnavailable


class WorkerChannelTests(unittest.TestCase):
    def test_queued_navigation_is_retained_without_budget_or_network(self):
        for url in ('https://bair.berkeley.edu/blog/page2/','https://bair.berkeley.edu/blog/subscribe/'):
            with self.subTest(url=url),patch('wi_acquisition_lock.public_body_lock',return_value=nullcontext()),patch('wi_runtime.consume_public_request') as consume,\
                 patch('wi_acquisition.acquire_url') as fetch,patch.object(worker.db,'one'):
                result=worker.acquire({'id':'synthetic-navigation','payload':{
                    'url':url,'source_kind':'official','snapshot_provenance':{'kind':'article_snapshot'},
                    'directory_id':'synthetic-directory'}})
                consume.assert_not_called()
                fetch.assert_not_called()
                self.assertEqual(result['delivery_status'],'PARTIAL')
                self.assertFalse(result['request_sent'])
                self.assertFalse(result['text_complete'])

    def test_metadata_or_catalog_content_has_partial_business_receipt(self):
        for status in ('TITLE_ONLY','PARTIAL_CONTENT'):
            with self.subTest(status=status):
                document={'integrity_status':status,'analysis_allowed':False,'source_kind':'official'}
                with patch.object(worker.db,'save_article',return_value={'id':'article','analysis_allowed':False}),\
                     patch('wi_processing.record_processing',return_value={'template_status':'BLOCKED'}),\
                     patch('wi_article_quality.record_article_quality') as quality,\
                     patch('wi_article_quality.evaluate_eligibility',return_value={'article_eligible':None}) as eligibility,\
                     patch('wi_extract.extract') as extract,\
                     patch.object(worker.db,'save_extraction') as save_facts:
                    result=worker.save_and_extract(document,{'id':'job'})
                quality.assert_called_once_with('article',attempted_document=document,job_id='job',attempt_number=None)
                eligibility.assert_called_once_with({'id':'article','analysis_allowed':False})
                extract.assert_not_called();save_facts.assert_not_called()
                self.assertEqual(result['business_state'],'PARTIAL')
                self.assertFalse(result['text_complete'])
                self.assertFalse(result['full_content_verified'])
                self.assertEqual(result['facts_added'],0)

    def test_first_adapter_rate_error_is_persisted_as_rate_limited_not_generic_blocked(self):
        deadline=datetime.now(timezone.utc)
        error=WeReadUnavailable('rate_limited',diagnostic={'http_status':429},retry_at=deadline)
        with patch('wi_recovery.channel_guard',side_effect=error),\
             patch('wi_channels.mark_job_blocked') as save,\
             patch.object(worker.db,'log'),patch('wi_runtime.mark_monitor'):
            worker.run_job({'id':'job','kind':'weread_list','attempts':1,'max_attempts':3,'payload':{}})
        saved_error=save.call_args.args[1]
        self.assertEqual(saved_error.channel_state,'RATE_LIMITED')
        self.assertEqual(saved_error.retry_at,deadline)


if __name__=='__main__':unittest.main()

"""Only this run's explicitly verified offline articles can avoid a new GET."""
import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[2]/'.local-deps'),str(Path(__file__).resolve().parents[1])]
import wi_recovery as recovery
import wi_worker as worker


def job():
    return {'id':'synthetic-reuse-job','kind':'acquire','status':'quota_exhausted',
            'channel_id':'official_articles','payload':{
                'url':'https://www.accel.com/news/a-real-article','source_kind':'official',
                'snapshot_provenance':{'kind':'article_snapshot'},'store_content':True,
                'directory_id':'synthetic-directory'}}


def article():
    return {'id':'synthetic-existing-article','url':'https://www.accel.com/news/a-real-article',
            'source_kind':'official','analysis_allowed':True,'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL',
            'document':{'acquisition_method':'public_url','metadata':{
                'provider':'public_url','content_storage_allowed':True,'offline_snapshot_reparse':True}}}


class VerifiedOfflineSnapshotReuseTests(unittest.TestCase):
    def test_only_explicitly_verified_offline_article_routes_to_local_processing(self):
        with patch.object(recovery.db,'one',return_value=article()) as lookup:
            self.assertEqual(recovery.job_route(job()),('local_processing',''))
        self.assertEqual(lookup.call_args.args[1],('https://www.accel.com/news/a-real-article',))

    def test_refresh_unprovenance_other_sources_and_metadata_only_keep_original_route(self):
        cases=[('refresh',True),('snapshot_provenance',None),('source_kind','wechat'),('store_content',False)]
        for key,value in cases:
            current=job();current['payload'][key]=value
            with self.subTest(key=key),patch.object(recovery.db,'one') as lookup:
                channel,_=recovery.job_route(current)
                self.assertEqual(channel,'public_wechat' if key=='source_kind' else 'official_articles')
                lookup.assert_not_called()

    def test_unverified_or_unauthorized_cache_cannot_change_route(self):
        for key,value in [('analysis_allowed',False),('offline_snapshot_reparse',False),
                          ('offline_snapshot_reparse','true'),('content_storage_allowed',False)]:
            cached=article()
            if key=='analysis_allowed':cached[key]=value
            else:cached['document']['metadata'][key]=value
            with self.subTest(key=key,value=value),patch.object(recovery.db,'one',return_value=cached):
                self.assertEqual(recovery.job_route(job())[0],'official_articles')

    def test_worker_reuses_verified_article_and_links_directory_without_http_or_extraction(self):
        current=job();cached=article()
        with patch.object(worker.db,'one',return_value=cached),\
             patch('wi_runtime.consume_public_request') as consume,\
             patch('wi_acquisition.acquire_url') as fetch,\
             patch.object(worker.db,'save_article') as save,\
             patch('wi_extract.extract') as extract,\
             patch('wi_processing.record_processing',return_value={'template_status':'PARTIAL'}) as processing:
            result=worker.acquire(current)
        consume.assert_not_called();fetch.assert_not_called();save.assert_not_called();extract.assert_not_called()
        processing.assert_called_once_with(cached,current)
        self.assertEqual(result['article_id'],cached['id'])
        self.assertEqual(result['acquisition_method'],'public_url')
        self.assertTrue(result['cache_reused_before_request'])
        self.assertTrue(result['existing_article_reused'])
        self.assertFalse(result['new_article'])
        self.assertEqual(result['facts_added'],0)
        self.assertEqual(result['network_requests'],0)
        self.assertIsNone(result['transport_receipt']['http_status'])

    def test_worker_does_not_reuse_unverified_cache_or_explicit_refresh(self):
        cases=[('refresh',True),('snapshot_provenance',None),('store_content',False),
               ('offline_snapshot_reparse',False),('content_storage_allowed',False)]
        for key,value in cases:
            current=job();cached=article()
            if key in ('offline_snapshot_reparse','content_storage_allowed'):
                cached['document']['metadata'][key]=value
            else:current['payload'][key]=value
            with self.subTest(key=key),patch.object(worker.db,'one',return_value=cached),\
                 patch('wi_runtime.consume_public_request',side_effect=RuntimeError('synthetic budget boundary')) as consume,\
                 patch('wi_processing.record_processing') as processing:
                with self.assertRaisesRegex(RuntimeError,'synthetic budget boundary'):
                    worker.acquire(current)
            consume.assert_called_once();processing.assert_not_called()


if __name__=='__main__':unittest.main()

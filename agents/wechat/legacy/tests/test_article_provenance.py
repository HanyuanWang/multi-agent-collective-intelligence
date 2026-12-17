"""Immutable/archive evidence is required for offline dynamic-article metrics."""
import copy,hashlib,json,sys,tempfile,unittest,uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_article_quality as q
import wi_db as db


def fixture(folder,kind='public_media',url='https://media.example/detail?id=7'):
    archive=Path(folder)/'runtime'/'public-responses';archive.mkdir(parents=True,exist_ok=True)
    data=b'<html><article><p>Stored fixture source.</p></article></html>'
    sha=hashlib.sha256(data).hexdigest();path=archive/(sha+'.html');path.write_bytes(data)
    old={'url':url,'title':'Isolated source','source_kind':kind,'collected_at':'2026-11-03T01:00:00+00:00',
         'integrity_status':'PARTIAL_CONTENT','analysis_allowed':False,'markdown':'A partial old body.',
         'metadata':{'http_status':200,'content_storage_allowed':True,'response_sha256':sha,'public_response_path':str(path)}}
    version={'article_id':'test-article','version':1,'content_hash':hashlib.sha256(old['markdown'].encode()).hexdigest(),'document':old}
    doc={'url':url,'title':'Isolated source','source_kind':kind,'integrity_status':'FULL_VERIFIED','analysis_allowed':True,
         'markdown':'A complete saved paragraph.\n\nThe next paragraph has the rest.',
         'paragraphs':[{'id':'p1','text':'A complete saved paragraph.'},{'id':'p2','text':'The next paragraph has the rest.'}],
         'integrity_checks':{'body_locator':'article_container','not_directory_page':True},
         'acquisition_method':'public_snapshot_reparse',
         'metadata':{'http_status':None,'request_sent':False,'network_requests':0,'observed_at':'2026-11-04T02:00:00+00:00',
            'content_storage_allowed':True,'permission_state':'USER_AUTHORIZED_LOCAL_STORAGE','response_sha256':sha,'public_response_path':str(path),
            'original_http_evidence':{'url':url,'http_status':200,'response_sha256':sha,'response_observed_at':old['collected_at'],'response_archive_path':str(path)},
            'offline_reparse':{'source_article_id':'test-article','source_version':1,'source_content_hash':version['content_hash'],
                              'source_document_hash':q.digest(old)}}}
    row={'id':'test-article','version':2,'url':url,'title':doc['title'],'source_kind':kind,'integrity_status':doc['integrity_status'],
         'analysis_allowed':True,'document':doc,'duplicate_of':None}
    return row,[version],path


class OfflineResponseEvidenceTests(unittest.TestCase):
    def test_verified_history_can_promote_dynamic_body_without_a_new_http_request(self):
        with tempfile.TemporaryDirectory() as temp,patch.object(db,'ROOT',Path(temp)):
            row,versions,path=fixture(temp);proof=q.validate_offline_source_response(row,versions)
            self.assertTrue(proof['verified'])
            result=q.assess_article(row,source_response_provenance=proof)
            self.assertFalse(result['actual_successful_response']);self.assertTrue(result['source_response_provenance_verified'])
            self.assertIsNone(result['evidence']['http_status']);self.assertEqual(result['quality_level'],3)
            without=q.summarize({'articles':[row]});with_proof=q.summarize({'articles':[row],'source_versions':versions})
            self.assertEqual(without['metrics']['discovered_articles'],0)
            self.assertEqual(with_proof['metrics']['discovered_articles'],1)
            self.assertEqual(with_proof['metrics']['structurally_readable_body_articles'],1)

    def test_metadata_boolean_and_forged_source_hash_cannot_promote(self):
        with tempfile.TemporaryDirectory() as temp,patch.object(db,'ROOT',Path(temp)):
            row,versions,path=fixture(temp);row['document']['metadata']['source_response_provenance_verified']=True
            self.assertFalse(q.assess_article(row)['source_response_provenance_verified'])
            row['document']['metadata']['offline_reparse']['source_content_hash']='forged'
            self.assertFalse(q.validate_offline_source_response(row,versions)['verified'])
            self.assertEqual(q.summarize({'articles':[row],'source_versions':versions})['metrics']['discovered_articles'],0)

    def test_changed_archive_bytes_and_missing_old_time_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp,patch.object(db,'ROOT',Path(temp)):
            row,versions,path=fixture(temp);path.write_bytes(b'different actual stored bytes')
            self.assertEqual(q.validate_offline_source_response(row,versions)['reason'],'ACTUAL_ARCHIVE_BYTES_HASH_MISMATCH')
            row,versions,path=fixture(temp);row['document']['metadata']['original_http_evidence']['response_observed_at']=None
            self.assertEqual(q.validate_offline_source_response(row,versions)['reason'],'ORIGINAL_OBSERVATION_TIME_MISSING_OR_MISMATCH')

    def test_other_source_url_is_rejected_even_with_its_valid_immutable_hash(self):
        with tempfile.TemporaryDirectory() as temp,patch.object(db,'ROOT',Path(temp)):
            row,versions,path=fixture(temp);versions[0]['document']['url']='https://media.example/some-other-article'
            row['document']['metadata']['offline_reparse']['source_document_hash']=q.digest(versions[0]['document'])
            self.assertEqual(q.validate_offline_source_response(row,versions)['reason'],'SOURCE_URL_MISMATCH')

    def test_historical_proof_never_upgrades_wechat_or_reprints_to_level_one_or_two(self):
        with tempfile.TemporaryDirectory() as temp,patch.object(db,'ROOT',Path(temp)):
            wx='https://mp.weixin.qq.com/s/AbCdEfGhIjKlMnOpQrStUv'
            row,versions,path=fixture(temp,kind='wechat',url=wx);proof=q.validate_offline_source_response(row,versions)
            self.assertTrue(proof['verified']);self.assertEqual(q.assess_article(row,source_response_provenance=proof)['quality_level'],3)
            row,versions,path=fixture(temp,kind='public_republication')
            row['document']['original_url']=wx;row['document']['markdown']+='\n\n本文转载自测试原文。'
            proof=q.validate_offline_source_response(row,versions)
            result=q.assess_article(row,source_response_provenance=proof)
            self.assertTrue(result['source_response_provenance_verified']);self.assertEqual(result['quality_level'],3)

    def test_normal_live_document_does_not_query_source_versions(self):
        class NoQuery:
            def execute(self,*args,**kwargs):raise AssertionError('Live rows must not load history')
        self.assertEqual(q._load_source_versions([{'id':'live','document':{'metadata':{'http_status':200}}}],NoQuery()),[])


class OfflineAttemptPostgresTests(unittest.TestCase):
    def test_current_attempt_has_no_http_status_and_was_not_sent(self):
        previous=db.SCHEMA;db.SCHEMA='wi_test_'+uuid.uuid4().hex
        try:
            db.migrate()
            result=q.record_attempt({'url':'https://media.example/one','integrity_status':'FULL_VERIFIED','analysis_allowed':True,
                'acquisition_method':'public_snapshot_reparse','metadata':{'http_status':None,'request_sent':False,'network_requests':0,
                    'original_http_evidence':{'http_status':200},'content_storage_allowed':True}},job_id='isolated-offline')
            self.assertIs(result['actual_request_sent'],False);self.assertIsNone(result['http_status'])
            self.assertEqual(result['evidence']['request_send_state'],'CONFIRMED_NOT_SENT')
        finally:
            with db.connection() as conn:conn.execute('DROP SCHEMA '+db.SCHEMA+' CASCADE')
            db.SCHEMA=previous


if __name__=='__main__':unittest.main()


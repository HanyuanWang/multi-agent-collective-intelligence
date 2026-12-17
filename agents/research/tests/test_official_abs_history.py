"""Strict abs history boundaries and real isolated-PG normalizer integration.

All source fixtures are explicitly synthetic and no test uses the network.
"""
import copy,hashlib,os,tempfile,unittest,uuid
from pathlib import Path
from datetime import date
from unittest.mock import patch
from psycopg.types.json import Jsonb
from tests.test_store import IsolatedPostgresTest
from rt_agent import acquisition,official_abs_history as ah,record_repair,normalization,monitor_store as ms,history,store


def html(aid='2411.12345',rows=None,canonical=None,citation=None,extra=''):
    rows=rows if rows is not None else [('v1','Sun, 3 Nov 2024 10:00:00 UTC'),('v2','Tue, 3 Nov 2026 10:00:00 UTC')]
    version_html='<br/>'.join('<strong>['+v+']</strong> '+d+' (10kb)' for v,d in rows)
    return (f'<html><head><link rel="canonical" href="https://arxiv.org/abs/{canonical or aid}"><meta name="citation_arxiv_id" content="{citation or aid}"><meta name="citation_title" content="SYNTHETIC abs history test"><meta name="citation_date" content="2099/01/01"><meta name="citation_author" content="SYNTHETIC Test Author"></head><body><span class="arxivid">arXiv:{aid}</span><div class="subjects">Artificial Intelligence (cs.AI)</div><div class="dateline">Submitted on 4 Nov 2026</div><div class="submission-history"><h2>Submission history</h2><div>From: SYNTHETIC Test</div>{version_html}</div>{extra}</body></html>').encode()


class RawFixture:
    def __enter__(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='rt-synthetic-abs-');self.env=patch.dict(os.environ,{'RT_RAW_DIR':self.tmp.name});self.env.start();return self
    def __exit__(self,*args):self.env.stop();self.tmp.cleanup()
    def response(self,body=None,aid='2411.12345',**change):
        body=body if body is not None else html(aid);sha=hashlib.sha256(body).hexdigest();p=Path(self.tmp.name)/sha;p.write_bytes(body)
        return dict({'body':body,'url':'https://arxiv.org/abs/'+aid,'original_url':'https://arxiv.org/abs/'+aid,'raw_path':str(p),'raw_sha256':sha,'fetched_at':'2026-11-04T12:00:00Z'},**change)


class OfficialAbsHistoryParserTests(unittest.TestCase):
    def test_complete_explicit_history_not_top_date_and_exact_quotes(self):
        with RawFixture() as f:
            r=f.response();got=ah.parse(r,'2411.12345');m=got['candidate']['metadata']
            self.assertEqual('2024-11-03T10:00:00Z',m['first_submitted_at']);self.assertEqual('2026-11-03T10:00:00Z',m['version_at'])
            self.assertEqual('arxiv_official_abs_history',m['metadata_source']);self.assertEqual(['cs.AI'],m['categories'])
            self.assertEqual(2,len(m['version_history']));self.assertNotIn('oai_metadata_prefix',m)
            for v in m['version_history']:
                lo=v['locator'];self.assertEqual(v['quote'],m['submission_history_evidence']['quote'][lo['char_start']:lo['char_end']]);self.assertEqual(r['raw_sha256'],v['raw_sha256'])
            self.assertFalse(m['fulltext_analyzed']);self.assertEqual('verified_submission_history',m['first_submission_status'])
    def test_modern_and_legacy_exact_identity(self):
        with RawFixture() as f:
            got=ah.parse(f.response(aid='cs/9901001'),'cs/9901001');self.assertEqual('cs/9901001',got['candidate']['metadata']['canonical_arxiv_id'])
    def test_shared_fetch_exact_official_endpoint_no_custom_transport(self):
        with RawFixture() as f,patch.object(ah.acquisition,'fetch') as fetch:
            fetch.return_value=f.response();ah.fetch_record('2411.12345');fetch.assert_called_once_with('https://arxiv.org/abs/2411.12345',12_000_000)
    def test_wrong_response_canonical_citation_or_visible_id_rejected(self):
        for change in ['response','canonical','citation','visible','foreign','version']:
            with self.subTest(change=change),RawFixture() as f:
                body=html(canonical='2411.99999' if change=='canonical' else None,citation='2411.99999' if change=='citation' else '2411.12345v7' if change=='version' else None)
                if change=='visible':body=body.replace(b'arXiv:2411.12345',b'arXiv:2411.99999')
                r=f.response(body)
                if change=='response':r['url']='https://arxiv.org/abs/2411.99999'
                if change=='foreign':r['url']='https://arxiv.org.evil.example/abs/2411.12345'
                with self.assertRaises(acquisition.AcquisitionError):ah.parse(r,'2411.12345')
    def test_error_page_or_missing_identity_or_history_rejected(self):
        bodies=[b'<html><h1>Access denied</h1></html>',html().replace(b'citation_arxiv_id',b'unrelated').replace(b'arXiv:2411.12345',b'No id'),html().replace(b'Submission history',b'Updated date'),html().replace(b'submission-history',b'nonhistory')]
        for b in bodies:
            with self.subTest(body_sha=hashlib.sha256(b).hexdigest()),RawFixture() as f:
                with self.assertRaises(acquisition.AcquisitionError):ah.parse(f.response(b),'2411.12345')
    def test_missing_v1_gapped_duplicates_or_conflicts_rejected(self):
        rows=[ [('v2','Tue, 3 Nov 2026 10:00:00 UTC')], [('v1','Sun, 3 Nov 2024 10:00:00 UTC'),('v3','Tue, 3 Nov 2026 10:00:00 UTC')], [('v1','Sun, 3 Nov 2024 10:00:00 UTC')]*2, [('v1','Sun, 3 Nov 2024 10:00:00 UTC'),('v1','Tue, 3 Nov 2026 10:00:00 UTC')], [('v1','Sun, 3 Nov 2024 10:00:00 UTC'),('v2','Sun, 3 Nov 2024 09:00:00 UTC')], [('v1','Sun, 3 Nov 2024 10:00:00 UTC'),('v2','Sun, 3 Nov 2024 10:00:00 UTC')] ]
        for row in rows:
            with self.subTest(rows=row),RawFixture() as f:
                with self.assertRaises(acquisition.AcquisitionError):ah.parse(f.response(html(rows=row)),'2411.12345')
    def test_invalid_rfc_weekday_missing_seconds_timezone_and_future_rejected(self):
        for d in ['2024-11-03','Sun, 3 Nov 2024 10:00 UTC','Sun, 3 Nov 2024 10:00:00','Mon, 3 Nov 2024 10:00:00 UTC','Sun, 31 Nov 2024 10:00:00 UTC','Tue, 4 Nov 2031 10:00:00 UTC','Sun, 3 Nov 2024 10:00:00 UTC and Tue, 3 Nov 2026 10:00:00 UTC']:
            with self.subTest(date=d),RawFixture() as f:
                with self.assertRaises(acquisition.AcquisitionError):ah.parse(f.response(html(rows=[('v1',d)])),'2411.12345')
    def test_body_sha_or_preserved_raw_mismatch_rejected(self):
        with RawFixture() as f:
            r=f.response();r['raw_sha256']='a'*64
            with self.assertRaises(acquisition.AcquisitionError):ah.parse(r,'2411.12345')
            r=f.response();Path(r['raw_path']).write_bytes(b'SYNTHETIC changed evidence')
            with self.assertRaises(acquisition.AcquisitionError):ah.parse(r,'2411.12345')
    def test_only_real_network_dns_deadline_eligible_never_cooldown_or_http(self):
        for code in ['network_error','dns_failed','request_deadline_exceeded']:
            self.assertTrue(ah.eligible_transport_failure(acquisition.AcquisitionError('SYNTHETIC',code=code)))
            self.assertFalse(ah.eligible_transport_failure(acquisition.AcquisitionError('SYNTHETIC',code=code,request_started=False)))
        for code in ['provider_busy','rate_limited','http_403','http_429','http_503','oai_service_unavailable','oai_parse_failed','fetch_failed']:
            self.assertFalse(ah.eligible_transport_failure(acquisition.AcquisitionError('SYNTHETIC',code=code)))
        self.assertFalse(ah.eligible_transport_failure(RuntimeError('SYNTHETIC network_error')))


class OfficialAbsHistoryRepairPGTests(IsolatedPostgresTest):
    def task(self,allow=True):
        aid='2411.'+str(int(uuid.uuid4().hex[:8],16)%90000+10000)
        with store.connection() as c:
            tid=history.enqueue(c,'historical','arxiv_record_repair','SYNTHETIC-abs:'+uuid.uuid4().hex,{'ids':[aid],'force':True,'official_abs_history_fallback':allow})
        return aid,store.one('SELECT * FROM pipeline_queue WHERE id=%s',(tid,))
    def child(self,t):return store.one('SELECT * FROM pipeline_queue WHERE identity_key=%s',('record-repair:'+t['id']+':'+t['payload']['ids'][0],))
    def event(self,t):return store.rows("SELECT * FROM pipeline_events WHERE task_id=%s AND stage='original_submission_oai_transport_failure' ORDER BY id",(t['id'],))
    def fail(self):return acquisition.AcquisitionError('SYNTHETIC [WinError 10060] OAI connection failed',code='network_error')
    def test_actual_normalization_new_version_strong_date_and_source_evidence_preserve_old(self):
        aid,t=self.task();job=self.new_job();old={'kind':'paper','url':'https://arxiv.org/abs/'+aid+'v2','title':'SYNTHETIC weak prior', 'metadata':{'arxiv_id':aid+'v2','canonical_arxiv_id':aid,'arxiv_version':'v2','categories':['cs.AI'],'metadata_source':'arxiv_official_oai_pmh','oai_metadata_prefix':'arXiv','source_created_at':'2024-11-03','first_submitted_at':'2026-11-02','source_url':'https://oaipmh.arxiv.org/oai?SYNTHETIC','raw_sha256':'b'*64}}
        saved=ms.save_page(job,{'candidates':[old]})[0];normalization.save_classification(saved['candidate_id'],saved['version_id'],old)
        prior=store.one('SELECT * FROM candidate_versions WHERE id=%s',(saved['version_id'],))
        store.one('UPDATE pipeline_queue SET error=%s WHERE id=%s RETURNING id',(Jsonb({'code':'SYNTHETIC-prior-error','attempt':3}),t['id']))
        with RawFixture() as f,patch.object(record_repair.oai,'fetch_record',side_effect=self.fail()),patch.object(ah.acquisition,'fetch',return_value=f.response(aid=aid)):
            got=record_repair.process(t);self.assertEqual('waiting_children',got['state']);child=self.child(t)
            self.assertEqual('arxiv_official_abs_history',child['payload']['coverage']['provider']);self.assertEqual('network_error',child['payload']['coverage']['transport_fallback_from']['code'])
            self.assertNotEqual('verified_submission_history',store.one('SELECT submission_date_status FROM paper_index_state WHERE candidate_id=%s',(saved['candidate_id'],))['submission_date_status'])
            normalization.process(child)
            state=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(saved['candidate_id'],))
            self.assertEqual('verified_submission_history',state['submission_date_status']);self.assertEqual(date(2024,11,3),state['first_submitted_at'])
            self.assertEqual('https://arxiv.org/abs/'+aid,state['submission_date_evidence']['source_url']);self.assertIn('[v1]',state['submission_date_evidence']['version']['quote'])
            self.assertEqual(prior,store.one('SELECT * FROM candidate_versions WHERE id=%s',(saved['version_id'],)));self.assertEqual(2,store.one('SELECT count(*) n FROM candidate_versions WHERE candidate_id=%s',(saved['candidate_id'],))['n'])
            event=self.event(t);self.assertEqual(1,len(event));self.assertEqual(3,event[0]['details']['prior_queue_error']['attempt']);self.assertIn('metadataPrefix=arXivRaw',event[0]['details']['original_failure']['source_url'])
            with patch.object(record_repair.oai,'fetch_record',side_effect=AssertionError('Strong date must not refetch')):record_repair.process(store.one('SELECT * FROM pipeline_queue WHERE id=%s',(t['id'],)))
            self.assertEqual('completed',store.one('SELECT state FROM pipeline_queue WHERE id=%s',(t['id'],))['state'])
    def test_no_fallback_for_busy_cooldown_or_http429_403(self):
        for code in ['provider_busy','rate_limited','http_429','http_403','oai_parse_failed']:
            aid,t=self.task();error=acquisition.AcquisitionError('SYNTHETIC restricted',code=code,retry_after=90)
            with patch.object(record_repair.oai,'fetch_record',side_effect=error),patch.object(ah,'fetch_record') as fallback:
                with self.assertRaises(acquisition.AcquisitionError):record_repair.process(t)
                fallback.assert_not_called()
            self.assertEqual([],self.event(t));self.assertIsNone(self.child(t));self.assertEqual({},store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(t['id'],))['cursor'])
    def test_fallback429_does_not_clear_cooldown_and_original_failure_survives(self):
        aid,t=self.task();e=acquisition.AcquisitionError('SYNTHETIC shared cooldown',code='rate_limited',retry_after=120,request_started=False)
        with patch.object(record_repair.oai,'fetch_record',side_effect=self.fail()),patch.object(ah.acquisition,'fetch',side_effect=e) as fetch:
            with self.assertRaises(acquisition.AcquisitionError) as caught:record_repair.process(t)
        self.assertIs(caught.exception,e);self.assertEqual(1,fetch.call_count);self.assertEqual(1,len(self.event(t)));self.assertIsNone(self.child(t));self.assertEqual({},store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(t['id'],))['cursor'])
    def test_disabled_or_paused_tasks_do_not_fetch_fallback(self):
        aid,t=self.task(False)
        with patch.object(record_repair.oai,'fetch_record',side_effect=self.fail()),patch.object(ah,'fetch_record') as fallback:
            with self.assertRaises(acquisition.AcquisitionError):record_repair.process(t)
            fallback.assert_not_called()
        self.assertEqual([],self.event(t));aid,t=self.task()
        def pause(*args):
            store.one("UPDATE pipeline_queue SET state='paused' WHERE id=%s RETURNING id",(t['id'],));raise self.fail()
        with patch.object(record_repair.oai,'fetch_record',side_effect=pause),patch.object(ah,'fetch_record') as fallback:
            result=record_repair.process(t);fallback.assert_not_called()
        self.assertEqual('paused',result['state']);self.assertEqual([],self.event(t));self.assertIsNone(self.child(t))
    def test_invalid_fallback_cannot_create_handoff_but_keeps_oai_failure(self):
        aid,t=self.task()
        with RawFixture() as f,patch.object(record_repair.oai,'fetch_record',side_effect=self.fail()),patch.object(ah.acquisition,'fetch',return_value=f.response(html(aid,citation='2411.99999'),aid=aid)):
            with self.assertRaises(acquisition.AcquisitionError):record_repair.process(t)
        self.assertEqual(1,len(self.event(t)));self.assertIsNone(self.child(t));self.assertEqual({},store.one('SELECT cursor FROM pipeline_queue WHERE id=%s',(t['id'],))['cursor'])

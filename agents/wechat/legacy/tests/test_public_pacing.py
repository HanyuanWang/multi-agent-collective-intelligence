"""Offline frequency-control checks; all clocks, state and HTTP are isolated."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.robotparser import RobotFileParser

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_acquisition as acquisition
import wi_body_recovery as recovery
import wi_channels as channels


class Clock:
    def __init__(self,value=100.):self.value=value;self.waits=[]
    def now(self):return self.value
    def sleep(self,seconds):self.waits.append(seconds);self.value+=seconds


class PublicPacingTests(unittest.TestCase):
    def slot(self,url,root,clock,**kwargs):
        return acquisition._public_request_slot(url,state_root=root,clock=clock.now,sleeper=clock.sleep,**kwargs)

    def state(self,root,host='publisher.example'):
        return Path(root)/(hashlib.sha256(host.encode()).hexdigest()+'.json')

    def test_same_domain_waits_from_previous_completion_including_robots(self):
        clock=Clock()
        with tempfile.TemporaryDirectory(dir=ROOT/'tests') as root:
            with self.slot('https://publisher.example/robots.txt',root,clock) as first:
                self.assertEqual(first['started_at'],100.)
                clock.value+=3
            with self.slot('https://publisher.example/article',root,clock) as second:
                self.assertEqual(second['started_at'],105.)
            self.assertEqual(clock.waits,[2.])
            self.assertEqual(json.loads(self.state(root).read_text())['last_completed_at'],105.)

    def test_http_failure_still_obeys_next_interval(self):
        clock=Clock()
        with tempfile.TemporaryDirectory(dir=ROOT/'tests') as root:
            with self.assertRaisesRegex(RuntimeError,'upstream test failure'):
                with self.slot('https://publisher.example/one',root,clock):
                    clock.value+=1
                    raise RuntimeError('upstream test failure')
            with self.slot('https://publisher.example/two',root,clock):self.assertEqual(clock.value,103.)
            self.assertEqual(clock.waits,[2.])

    def test_domain_state_is_independent_of_other_hosts_and_schemes(self):
        clock=Clock()
        with tempfile.TemporaryDirectory(dir=ROOT/'tests') as root:
            with self.slot('https://publisher.example/a',root,clock):pass
            with self.slot('https://other.example/b',root,clock):pass
            self.assertEqual(clock.waits,[])
            with self.slot('http://publisher.example/c',root,clock):pass
            self.assertEqual(clock.waits,[2.])

    def test_cached_robots_delay_and_request_rate_are_respected_without_http(self):
        parser=RobotFileParser()
        parser.parse(['User-agent: *','Crawl-delay: 9','Request-rate: 1/12','Allow: /'])
        with patch.dict(acquisition._ROBOTS,{'https://publisher.example':(0,parser)},clear=True),\
             patch.object(acquisition,'fetch_public') as fetch:
            self.assertEqual(acquisition._robots_interval('https://publisher.example/a'),12.)
            self.assertEqual(acquisition._robots_interval('https://other.example/a'),0.)
        fetch.assert_not_called()

    def test_long_robots_wait_defers_without_future_reservation_or_fake_http(self):
        clock=Clock()
        with tempfile.TemporaryDirectory(dir=ROOT/'tests') as root:
            with self.slot('https://publisher.example/robots.txt',root,clock):pass
            previous=self.state(root).read_text()
            with self.assertRaises(channels.ChannelBlocked) as caught:
                with self.slot('https://publisher.example/a?token=private',root,clock,crawl_delay=90):
                    self.fail('The delayed article request must not execute')
            error=caught.exception
            self.assertEqual(error.channel_state,'RATE_LIMITED')
            self.assertEqual(error.host,'publisher.example')
            self.assertEqual(error.limiter_origin,'LOCAL_PACING')
            self.assertIsNone(error.http_status)
            self.assertFalse(error.actual_request_sent)
            self.assertTrue(error.admission_blocked)
            self.assertEqual(error.retry_at.timestamp(),190.)
            self.assertEqual(error.diagnostic['request_scope'],'current_url')
            self.assertNotIn('private',json.dumps(error.diagnostic))
            self.assertEqual(self.state(root).read_text(),previous)
            self.assertEqual(clock.waits,[])
            clock.value=190.
            with self.slot('https://publisher.example/a',root,clock,crawl_delay=90):pass
            self.assertEqual(clock.waits,[])

    def test_corrupt_state_is_repaired_once_then_resumes_at_checkpoint(self):
        clock=Clock()
        with tempfile.TemporaryDirectory(dir=ROOT/'tests') as root:
            self.state(root).write_text('{incomplete',encoding='utf-8')
            with self.assertRaises(channels.ChannelBlocked):
                with self.slot('https://publisher.example/a',root,clock,crawl_delay=90):self.fail('corrupt state must fail closed')
            self.assertEqual(json.loads(self.state(root).read_text())['last_completed_at'],100.)
            clock.value=190.
            with self.slot('https://publisher.example/a',root,clock,crawl_delay=90):pass
            self.assertEqual(json.loads(self.state(root).read_text())['last_completed_at'],190.)

    def test_other_process_completion_is_read_and_atomically_retained(self):
        # The child uses an injected clock and temp state; no sockets or real sleeps.
        with tempfile.TemporaryDirectory(dir=ROOT/'tests') as root:
            code='''import sys
from pathlib import Path
sys.path[:0]=[sys.argv[1],sys.argv[2]]
import wi_acquisition as acquisition
with acquisition._public_request_slot('https://publisher.example/a',state_root=sys.argv[3],clock=lambda:100.,sleeper=lambda delay:None):pass
'''
            child=subprocess.run([sys.executable,'-X','utf8','-c',code,str(ROOT.parent/'.local-deps'),str(ROOT),root],capture_output=True,text=True,timeout=15)
            self.assertEqual(child.returncode,0,child.stderr)
            clock=Clock()
            with self.slot('https://publisher.example/b',root,clock):self.assertEqual(clock.value,102.)
            self.assertEqual(clock.waits,[2.])
            self.assertFalse(list(Path(root).glob('*.tmp')))

    def test_file_lock_contention_defers_current_domain_and_other_domain_runs(self):
        clock=Clock()
        with tempfile.TemporaryDirectory(dir=ROOT/'tests') as root:
            with patch.object(acquisition,'_try_pacing_file_lock',return_value=False):
                with self.assertRaises(channels.ChannelBlocked) as caught:
                    with self.slot('https://publisher.example/a',root,clock,max_wait=.1):self.fail('lock is owned elsewhere')
            self.assertEqual(caught.exception.limiter_origin,'LOCAL_PACING')
            with self.slot('https://other.example/a',root,clock):pass
            # Once the owner releases the lock, the original domain is resumable.
            with self.slot('https://publisher.example/a',root,clock):pass

    def test_local_deferral_passes_through_article_search_and_pdf_adapters(self):
        try:acquisition._pacing_deferred('https://publisher.example/a',190.,'offline long wait')
        except channels.ChannelBlocked as exc:error=exc
        with patch.object(acquisition,'fetch_public',side_effect=error):
            with self.assertRaises(channels.ChannelBlocked):acquisition.acquire_url('https://publisher.example/a','official')
            with self.assertRaises(channels.ChannelBlocked):acquisition.discover('AI startups')
        article={'url':'https://publisher.example/a','title':'Research','source_kind':'official',
                 'metadata':{'content_storage_allowed':True},'integrity_status':'PARTIAL_CONTENT',
                 'integrity_checks':{'not_unread_document_placeholder':False},
                 'assets':[{'type':'pdf_document','url':'https://publisher.example/report.pdf'}]}
        with self.assertRaises(channels.ChannelBlocked):
            recovery.recover_embedded_pdf(article,admit=lambda *a,**k:None,fetcher=lambda *a,**k:(_ for _ in ()).throw(error))


if __name__=='__main__':unittest.main()


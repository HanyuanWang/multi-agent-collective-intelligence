"""Offline discovery and real isolated-PostgreSQL continuation invariants."""
import copy
import hashlib
import json
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_scope as scope
import wi_identity as identity
import wi_official_fallback as fallback
from wi_acquisition import parse_document


def member():
    return {'id':'synthetic','scope_version':'scope','snapshot':{'original_rows':[{'url':'https://example.test/'}]}}


BOUNDS={'historical_start':'2024-11-03T00:00:00+08:00','historical_end':'2026-11-03T00:00:00+08:00'}


class OfficialSnapshotParserTests(unittest.TestCase):
    def test_same_origin_links_only_and_nonarticle_navigation_excluded(self):
        html=''.join('<a href="'+link+'">观察文章</a>' for link in (
            '/stories/new-product/','/stories/','/category/ai/','/news/portfolio','/news/podcasts',
            '/blog/archive/','/blog/page/2/','/blog/page2/','/blog/page-3/','/blog/subscribe/',
            '/blog/about/','/blog/contact/','https://external.test/news/detail/',
            'https://mp.weixin.qq.com/s/link','https://example.test.evil.test/news/detail/',
            'http://example.test/news/downgrade/','https://user:secret@example.test/news/credentials/'))
        result=fallback.parse_snapshot_links(html,'https://example.test/',member(),BOUNDS)
        self.assertEqual([r['url'] for r in result],['https://example.test/stories/new-product/'])

    def test_old_queued_navigation_candidate_is_refused_before_network(self):
        for path in ('/blog/page2/','/blog/page23/','/blog/subscribe/','/news/about/','/blog/contact/'):
            with self.subTest(path=path):self.assertFalse(fallback.is_article_candidate('https://example.test'+path))
        self.assertTrue(fallback.is_article_candidate('https://example.test/blog/2025/07/01/peva/'))
        self.assertTrue(fallback.is_article_candidate('https://example.test/news/about-quantum-computing/'))

    def test_known_resource_types_are_not_single_article_candidates(self):
        for kind in ('lab','people','person','group','research-area','project','publication','video','quarterly-brief'):
            with self.subTest(kind=kind):
                self.assertFalse(fallback.is_article_candidate('https://www.microsoft.com/en-us/research/'+kind+'/example-resource/'))
        for slug in ('fellowship-programs','grant-programs','become-hai-affiliated-faculty'):
            with self.subTest(slug=slug):
                self.assertFalse(fallback.is_article_candidate('https://hai.stanford.edu/research/'+slug))
        for url in ('https://example.test/insights/podcasts/', 'https://example.test/blog/subscribe/'):
            with self.subTest(url=url):self.assertFalse(fallback.is_article_candidate(url))

    def test_resource_exclusions_do_not_filter_article_topics_or_other_hosts(self):
        urls=(
            'https://www.microsoft.com/en-us/research/blog/a-new-research-lab-dream/',
            'https://www.microsoft.com/en-us/research/story/how-a-person-built-a-video-model/',
            'https://hai.stanford.edu/news/new-fellowship-programs-enable-research/',
            'https://example.test/stories/ai-lab-dream/',
            'https://example.test/research/publication/a-real-article/',
        )
        for url in urls:
            with self.subTest(url=url):self.assertTrue(fallback.is_article_candidate(url))

    def test_unregistered_origin_cannot_seed_frozen_institution_articles(self):
        self.assertEqual(fallback.parse_snapshot_links('<a href="/news/detail/">x</a>',
            'https://unregistered.test/',member(),BOUNDS),[])

    def test_bair_dated_paths_are_provisional_and_publication_time_stays_unknown(self):
        html='<a href="/blog/2025/07/01/peva/">普通访谈</a><a href="/blog/2021/01/01/old/">旧文章</a>'
        result=fallback.parse_snapshot_links(html,'https://example.test/blog/archive/',member(),BOUNDS)
        self.assertEqual(result[0]['historical_window_hint'],'INSIDE_WINDOW_CANDIDATE')
        self.assertEqual(result[1]['historical_window_hint'],'OUTSIDE_WINDOW_CANDIDATE')
        self.assertIsNone(result[0]['published_at'])
        self.assertEqual(result[0]['date_basis'],'url_path_hint')
        self.assertTrue(result[0]['date_provisional'])

    def test_incremental_url_date_candidate_is_not_lost(self):
        result=fallback.parse_snapshot_links('<a href="/blog/2026/11/04/new/">x</a>',
            'https://example.test/',member(),BOUNDS)
        self.assertEqual(result[0]['historical_window_hint'],'INCREMENTAL_CANDIDATE')
        self.assertIsNone(result[0]['published_at'])

    def test_malformed_or_credential_query_link_cannot_poison_rest_of_snapshot(self):
        html='<a href="https://[bad/">bad</a><a href="javascript:alert(1)">js</a>'\
             '<a href="/news/detail/?access_token=do-not-retain">bad query</a>'\
             '<a href="/news/real/?utm_source=old">good</a><a href="/news/real/">duplicate</a>'
        result=fallback.parse_snapshot_links(html,'https://example.test/',member(),BOUNDS)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['url'],'https://example.test/news/real/')


class OfficialSnapshotDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous=db.SCHEMA;db.SCHEMA='wi_test_'+uuid.uuid4().hex
        try:
            db.migrate()
            fixture_source=db.uid()
            db.one('''INSERT INTO sources(id,registry_key,name,kind,url,store_content,enabled)
                VALUES(%s,%s,'合成官网权限样例','official','https://www.geekpark.net/',true,false) RETURNING id''',
                (fixture_source,'account:极客公园'))
            cls.frozen=scope.freeze_scope()
            cls.member=db.one('SELECT * FROM scope_members WHERE subject=%s LIMIT 1',('极客公园',))
        except Exception:
            db.SCHEMA=cls.previous;raise

    @classmethod
    def tearDownClass(cls):db.SCHEMA=cls.previous

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(patch.stopall)
        patch.object(db,'ROOT',Path(self.temp.name)).start()
        # Any accidental network call fails these tests immediately.
        patch('wi_acquisition.fetch_public',side_effect=AssertionError('network forbidden')).start()
        self.tag=uuid.uuid4().hex[:10]

    def snapshot(self,html):
        folder=db.ROOT/'runtime'/'identity'/self.member['id'];folder.mkdir(parents=True,exist_ok=True)
        path=folder/(self.tag+'.html');raw=html.encode();path.write_bytes(raw)
        return identity._observe(self.member,'NO_ACCOUNT_LINK_OBSERVED',
            request_url='https://www.geekpark.net/',actual_url='https://www.geekpark.net/',
            basis={'http_status':200},path=str(path),digest=hashlib.sha256(raw).hexdigest(),request_sent=True)

    def seed(self,html):
        observed=self.snapshot(html)
        result=fallback.seed_snapshot_jobs(self.frozen['version_id'])
        rows=db.rows("SELECT * FROM jobs WHERE kind='official_snapshot_discover' AND payload->'snapshot'->>'id'=%s",(observed['id'],))
        self.assertEqual(len(rows),1)
        return rows[0],result

    def test_snapshot_seed_is_idempotent_and_does_not_enable_source(self):
        before=db.one('SELECT enabled FROM sources WHERE id=%s',(self.member['source_id'],))
        job,_=self.seed('<a href="/news/'+self.tag+'/">正文线索</a>')
        result=fallback.seed_snapshot_jobs(self.frozen['version_id'])
        self.assertNotIn(job['id'],result['job_ids'])
        self.assertEqual(db.one('SELECT enabled FROM sources WHERE id=%s',(self.member['source_id'],)),before)
        self.assertEqual(job['payload']['channel_id'],'local_processing')

    def test_twenty_item_batches_keep_immutable_root_candidates_and_continue(self):
        html=''.join('<a href="/news/'+self.tag+'-'+str(n)+'/">主题'+str(n)+'</a>' for n in range(23))
        job,_=self.seed(html);original=copy.deepcopy(job['payload'])
        first=fallback.run_snapshot_job(job)
        self.assertEqual(len(first['directory_ids']),20)
        self.assertEqual(first['checkpoint']['offset'],20)
        continuation=db.one('SELECT * FROM jobs WHERE id=%s',(first['continuation_job_id'],))
        self.assertEqual(continuation['payload']['snapshot_job_id'],job['id'])
        second=fallback.run_snapshot_job(continuation)
        self.assertEqual(len(second['directory_ids']),3)
        self.assertNotIn('continuation_job_id',second)
        self.assertEqual(db.one('SELECT payload FROM jobs WHERE id=%s',(job['id'],))['payload'],original)
        self.assertFalse(first['directory_complete']);self.assertFalse(second['directory_complete'])
        body=db.one('SELECT * FROM jobs WHERE id=%s',(first['body_job_ids'][0],))
        self.assertEqual(body['payload']['source_kind'],'official')
        self.assertEqual(body['payload']['wechat_correspondence'],'NOT_ESTABLISHED')

    def test_known_full_body_is_reused_and_old_url_hint_is_retained_without_http(self):
        url='https://www.geekpark.net/news/'+self.tag+'-known/'
        doc=parse_document('<h1>现存正文</h1><article><p>'+('企业完成公开测试，详细记录产品验证结果。'*20)+'</p><p>后续仍待独立核验。</p></article>',url,'official')
        doc['metadata']['content_storage_allowed']=True
        row=db.save_article(doc)
        self.assertTrue(row['analysis_allowed'])
        job,_=self.seed('<a href="'+url+'">现存正文</a><a href="/blog/2021/01/01/'+self.tag+'/">早期材料</a>')
        before=db.rows('SELECT account_id,month,status,discovered_count FROM history_coverage WHERE account_id=%s ORDER BY month',(self.member['id'],))
        result=fallback.run_snapshot_job(job)
        self.assertEqual(result['existing_text_reused'],1)
        self.assertEqual(result['deferred_outside_window_or_permission'],1)
        self.assertEqual(result['body_job_ids'],[])
        self.assertEqual(len(result['directory_ids']),2)
        self.assertEqual(db.rows('SELECT account_id,month,status,discovered_count FROM history_coverage WHERE account_id=%s ORDER BY month',(self.member['id'],)),before)

    def test_tampered_candidate_list_stops_before_directory_or_body_queue(self):
        job,_=self.seed('<a href="/news/'+self.tag+'/">x</a>')
        job['payload']['candidates'][0]['url']='https://external.test/news/changed/'
        with self.assertRaisesRegex(ValueError,'候选快照已变化'):fallback.run_snapshot_job(job)

    def test_new_guard_skips_navigation_in_immutable_old_snapshot_without_starving_articles(self):
        job,_=self.seed('<a href="/news/'+self.tag+'/">实际文章</a>')
        job['payload']['candidates'].insert(0,{'url':'https://www.geekpark.net/blog/page2/','title':'下一页',
            'published_at':None,'historical_window_hint':'UNKNOWN'})
        job['payload']['candidate_list_sha256']=fallback._digest(job['payload']['candidates'])
        original=copy.deepcopy(job['payload'])
        result=fallback.run_snapshot_job(job)
        self.assertEqual(len(result['body_job_ids']),1)
        self.assertEqual(len(result['directory_ids']),1)
        self.assertEqual(len(result['rejected_candidates']),1)
        self.assertEqual(result['rejected_candidates'][0]['reason'],'NAVIGATION_OR_DIRECTORY')
        self.assertEqual(result['checkpoint']['offset'],2)
        self.assertEqual(job['payload'],original)
        batch=db.one('SELECT details FROM directory_batches WHERE id=%s',(result['batch_id'],))
        self.assertTrue(batch['details']['candidate_snapshot_unchanged'])

    def test_cross_origin_candidate_with_valid_hash_is_hard_rejected(self):
        job,_=self.seed('<a href="/news/'+self.tag+'/">x</a>')
        job['payload']['candidates'][0]['url']='https://external.test/news/detail/'
        job['payload']['candidate_list_sha256']=fallback._digest(job['payload']['candidates'])
        with self.assertRaisesRegex(ValueError,'越界域名'):fallback.run_snapshot_job(job)

    def test_unknown_source_storage_permission_retains_directory_without_body_task(self):
        job,_=self.seed('<a href="/news/'+self.tag+'/">未知权限</a>')
        job['payload']['storage_authorized']=False
        result=fallback.run_snapshot_job(job)
        self.assertEqual(len(result['directory_ids']),1)
        self.assertEqual(result['body_job_ids'],[])
        directory=db.one('SELECT * FROM directory_articles WHERE id=%s',(result['directory_ids'][0],))
        self.assertFalse(directory['storage_authorized']);self.assertEqual(directory['content_status'],'TITLE_ONLY')

    def test_catalog_refresh_waits_twelve_hours_and_preserves_source_switch(self):
        url='https://www.geekpark.net/category/'+self.tag+'/'
        doc=parse_document('<h1>文章目录</h1><main><a href="/news/'+self.tag+'/">候选文章</a></main>',url,'official')
        doc['metadata']['content_storage_allowed']=True
        doc['integrity_checks']['not_directory_page']=False
        row=db.save_article(doc)
        fresh=fallback.seed_catalog_refresh_jobs()
        self.assertFalse(any((db.one('SELECT payload FROM jobs WHERE id=%s',(jid,)) or {}).get('payload',{}).get('url')==url for jid in fresh['job_ids']))
        db.one("UPDATE articles SET last_checked_at=now()-interval '13 hours' WHERE id=%s RETURNING id",(row['id'],))
        before=db.one('SELECT enabled FROM sources WHERE id=%s',(self.member['source_id'],))
        due=fallback.seed_catalog_refresh_jobs()
        jobs=[db.one('SELECT * FROM jobs WHERE id=%s',(jid,)) for jid in due['job_ids']]
        found=[j for j in jobs if j['payload']['url']==url]
        self.assertEqual(len(found),1)
        self.assertTrue(found[0]['payload']['official_catalog_refresh'])
        self.assertEqual(db.one('SELECT enabled FROM sources WHERE id=%s',(self.member['source_id'],)),before)


if __name__=='__main__':unittest.main(verbosity=2)

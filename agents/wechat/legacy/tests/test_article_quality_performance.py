"""Performance caches must preserve evidence and respond to changed inputs."""
import copy,sys,tempfile,unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_article_quality as q
import wi_db as db
from tests.test_article_provenance import fixture
from tests.test_article_quality import article,WX


class QualityPerformanceTests(unittest.TestCase):
    def setUp(self):
        q._CREDIT_CACHE.clear();q._wechat_link_key.cache_clear();q._url_key.cache_clear();q._discovery_role.cache_clear();q._archive_sha256.cache_clear()

    def test_same_credit_html_is_parsed_once_and_returned_dict_is_isolated(self):
        doc={'html':'<p>本文转载自<a href="'+WX+'">原文</a></p>','markdown':'body'}
        with patch.object(q,'BeautifulSoup',wraps=q.BeautifulSoup) as parser:
            first=q._original_credit(doc);first[1]['quote']='mutated result'
            second=q._original_credit(copy.deepcopy(doc))
        self.assertEqual(parser.call_count,1);self.assertNotEqual(second[1]['quote'],'mutated result')
        self.assertEqual(second[0],q.wechat_link_key(WX))

    def test_same_document_id_changed_html_or_text_cannot_reuse_credit(self):
        row=article('public_republication',url='https://media.example/news/one')
        row['document']['html']='<p>本文转载自<a href="'+WX+'">原文</a></p>'
        self.assertEqual(q.assess_article(row)['quality_level'],2)
        row['document']['html']='<p>相关阅读<a href="'+WX+'">原文</a></p>'
        self.assertEqual(q.assess_article(row)['quality_level'],3)
        row['document'].update(original_url=WX,markdown='本文转载自原文')
        self.assertEqual(q.assess_article(row)['quality_level'],2)
        row['document']['markdown']='unrelated body'
        self.assertEqual(q.assess_article(row)['quality_level'],3)

    def test_changed_original_url_and_permissions_invalidate_quality(self):
        row=article('public_republication',url='https://media.example/news/one')
        row['document'].update(original_url=WX,markdown='本文转载自原文')
        self.assertEqual(q.assess_article(row)['quality_level'],2)
        row['document']['original_url']='https://mp.weixin.qq.com/s/AnotherValidArticleID'
        self.assertIn('AnotherValidArticleID',q.assess_article(row)['original_wechat_url'])
        row['document']['metadata']['content_storage_allowed']=False
        self.assertFalse(q.assess_article(row)['text_complete']);self.assertEqual(q.assess_article(row)['quality_level'],3)

    def test_credit_cache_is_bounded_and_keeps_no_original_html(self):
        with patch.object(q,'_CREDIT_CACHE_LIMIT',2):
            for n in range(3):q._original_credit({'markdown':'本文转载自'+str(n),'original_url':WX})
        self.assertEqual(len(q._CREDIT_CACHE),2)
        self.assertTrue(all(isinstance(key[1],bytes) and isinstance(key[2],bytes) for key in q._CREDIT_CACHE))

    def test_url_and_role_caches_are_keyed_by_actual_inputs(self):
        import wi_article_search as search
        with patch.object(search,'normalize_result',wraps=search.normalize_result) as normalize:
            self.assertTrue(q.wechat_link_key(WX));self.assertTrue(q.wechat_link_key(WX))
            self.assertEqual(normalize.call_count,1)
            self.assertEqual(q.wechat_link_key('https://mp.weixin.qq.com/s/ValidShortId invalid prose'),'')
            q._discovery_role('https://example.com/news/one','title')
            q._discovery_role('https://example.com/news/one','title')
            self.assertEqual(normalize.call_count,3)
            q._discovery_role('https://example.com/news/one','changed title')
            self.assertEqual(normalize.call_count,4)

    def test_non_wechat_hosts_do_not_run_article_role_classifiers(self):
        import wi_article_search as search
        with patch.object(search,'normalize_result',side_effect=AssertionError('unrelated host classified')):
            for url in ('https://official.example/news/one','https://mp.weixin.qq.com.attacker.example/s/ValidShortId','bad URL',None):
                self.assertEqual(q.wechat_link_key(url),'')

    def test_no_wechat_host_avoids_tree_but_entity_encoded_hosts_keep_original_validation(self):
        with patch.object(q,'BeautifulSoup',side_effect=AssertionError('irrelevant HTML parsed')):
            self.assertEqual(q._original_credit({'html':'<p>来源：<a href="https://official.example/report">报告</a></p>'}),('',{}))
        for host in ('mp.weixin.qq.com','MP.WEIXIN.QQ.COM','mp&#46;weixin.qq.com','&#109;p.weixin.qq.com','mp.wei&#10;xin.qq.com'):
            html='<p>本文转载自<a href="https://'+host+'/s/ValidWeChatShortId">原文</a></p>'
            result=q._original_credit({'html':html})
            self.assertEqual(result[0],'https://mp.weixin.qq.com/s/ValidWeChatShortId')
            self.assertEqual(result[1]['method'],'same_paragraph_explicit_credit_link')
        unrelated='<div><p>来源：公开研究</p><aside><a href="https://mp.weixin.qq.com/s/ValidWeChatShortId">相关阅读</a></aside></div>'
        self.assertEqual(q._original_credit({'html':unrelated}),('',{}))

    def test_parallel_provenance_matches_sequential_and_rechecks_changed_archive(self):
        with tempfile.TemporaryDirectory() as temp,patch.object(db,'ROOT',Path(temp)):
            first,versions,path=fixture(temp);second=copy.deepcopy(first);second['id']='second'
            second['document']['metadata']['offline_reparse']['source_article_id']='second'
            version=copy.deepcopy(versions[0]);version['article_id']='second';versions.append(version)
            rows=[first,second]
            expected={row['id']:q.validate_offline_source_response(row,versions) for row in rows}
            self.assertEqual(q._offline_provenances(rows,versions),expected)
            self.assertTrue(all(value['verified'] for value in expected.values()))
            path.write_bytes(b'changed archive bytes must invalidate cached verification')
            actual=q._offline_provenances(rows,versions)
            self.assertTrue(all(value['reason']=='ACTUAL_ARCHIVE_BYTES_HASH_MISMATCH' for value in actual.values()))



class OverviewSnapshotCacheTests(unittest.TestCase):
    def setUp(self):q._OVERVIEW_CACHE=None
    def tearDown(self):q._OVERVIEW_CACHE=None

    def test_concurrent_readers_share_one_database_snapshot_and_computation(self):
        entered=Event();release=Event()
        def snapshot():
            entered.set();self.assertTrue(release.wait(5))
            return {'articles':[],'observed_at':'2026-11-12T00:00:00+08:00'}
        with patch.object(q,'load_snapshot',side_effect=snapshot) as load,patch.object(q,'summarize',wraps=q.summarize) as compute:
            with ThreadPoolExecutor(max_workers=3) as pool:
                first=pool.submit(q.overview);self.assertTrue(entered.wait(5))
                second=pool.submit(q.overview);third=pool.submit(q.overview);release.set()
                results=[future.result(timeout=5) for future in (first,second,third)]
        self.assertEqual(load.call_count,1);self.assertEqual(compute.call_count,1)
        self.assertEqual(results[0],results[1]);self.assertEqual(results[1],results[2])
        self.assertEqual(results[0]['snapshot_cache']['snapshot_at'],results[0]['observed_at'])
        self.assertEqual(results[0]['snapshot_cache']['ttl_seconds'],15.0)
        results[0]['metrics']['discovered_articles']=999
        self.assertEqual(results[1]['metrics']['discovered_articles'],0)
        self.assertEqual(q.overview()['metrics']['discovered_articles'],0)

    def test_expiry_and_force_refresh_reread_and_failed_refresh_never_returns_stale(self):
        data={'articles':[],'observed_at':'2026-11-12T00:00:00+08:00'}
        with patch.object(q,'load_snapshot',side_effect=[data,data,RuntimeError('snapshot unavailable'),data]) as load:
            first=q.overview();q.overview();self.assertEqual(load.call_count,1)
            q.overview(force_refresh=True);self.assertEqual(load.call_count,2)
            with patch.object(q,'monotonic',return_value=q._OVERVIEW_CACHE[1]+1):
                with self.assertRaisesRegex(RuntimeError,'snapshot unavailable'):q.overview()
                q.overview()
            self.assertEqual(load.call_count,4)

    def test_database_identity_change_invalidates_cache(self):
        with patch.object(q,'load_snapshot',return_value={'articles':[]}) as load:
            q.overview()
            with patch.object(db,'SCHEMA',db.SCHEMA+'_isolated_cache_test'):q.overview()
        self.assertEqual(load.call_count,2)

    def test_archive_evidence_is_rechecked_after_expiry(self):
        with tempfile.TemporaryDirectory() as temp,patch.object(db,'ROOT',Path(temp)):
            row,versions,path=fixture(temp)
            data={'articles':[row],'source_versions':versions,'observed_at':'2026-11-12T00:00:00+08:00'}
            with patch.object(q,'load_snapshot',return_value=data) as load:
                first=q.overview();self.assertEqual(first['metrics']['discovered_articles'],1)
                path.write_bytes(b'changed archive bytes')
                self.assertEqual(q.overview()['metrics']['discovered_articles'],1)
                with patch.object(q,'monotonic',return_value=q._OVERVIEW_CACHE[1]+1):
                    refreshed=q.overview()
                self.assertEqual(refreshed['metrics']['discovered_articles'],0)
                self.assertEqual(load.call_count,2)


if __name__=='__main__':unittest.main()

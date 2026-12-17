"""Frozen-window, identity and completeness regressions; isolated DB only."""
import copy
import json
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(PROJECT/'.local-deps'),str(PROJECT/'wechat-intelligence')]
import wi_scope as scope
import wi_db as db


class ScopePureTests(unittest.TestCase):
    def test_fixed_window_is_half_open_and_collection_time_is_irrelevant(self):
        self.assertEqual(scope.temporal_class('2024-11-02T23:59:59+08:00'),'OUTSIDE')
        self.assertEqual(scope.temporal_class('2024-11-03T00:00:00+08:00'),'HISTORICAL')
        self.assertEqual(scope.temporal_class('2026-11-02T23:59:59+08:00'),'HISTORICAL')
        self.assertEqual(scope.temporal_class('2026-11-03T00:00:00+08:00'),'INCREMENTAL')
        self.assertEqual(scope.temporal_class(None),'UNKNOWN')
        self.assertEqual(scope.temporal_class('2025-02-03'),'UNKNOWN')
        self.assertEqual(scope.temporal_class('2026-11-02T16:00:00Z'),'INCREMENTAL')

    def test_month_slices_include_both_partial_boundary_months_without_gaps(self):
        rows=scope.month_windows()
        self.assertEqual(len(rows),25)
        self.assertEqual(rows[0]['month'],'2024-11')
        self.assertEqual(rows[0]['range_start'],scope.HISTORICAL_START)
        self.assertEqual(rows[-1]['month'],'2026-11')
        self.assertEqual(rows[-1]['range_end'],scope.HISTORICAL_END)
        self.assertEqual(rows[-1]['range_start'].day,1)
        for left,right in zip(rows,rows[1:]):self.assertEqual(left['range_end'],right['range_start'])
        duration=sum((row['range_end']-row['range_start']).total_seconds() for row in rows)
        self.assertEqual(duration,(scope.HISTORICAL_END-scope.HISTORICAL_START).total_seconds())

    def test_timezone_conversion_keeps_window_boundaries(self):
        rows=scope.month_windows(scope.HISTORICAL_START.astimezone(timezone.utc),scope.HISTORICAL_END.astimezone(timezone.utc))
        self.assertEqual(rows[0]['range_start'],scope.HISTORICAL_START)
        self.assertEqual(rows[-1]['range_end'],scope.HISTORICAL_END)

    def test_unknown_or_naive_publication_is_not_guessed(self):
        self.assertIsNone(scope.parse_timestamp('not-a-date'))
        self.assertIsNone(scope.parse_timestamp(datetime(2025,1,1)))
        self.assertEqual(scope.parse_timestamp(1730563200000),datetime.fromtimestamp(1730563200,timezone.utc))

    def test_same_push_subarticles_keep_distinct_identity(self):
        base='https://mp.weixin.qq.com/s?__biz=example&mid=123&idx='
        first=scope.article_identity({'url':base+'1&sn=abc'})
        self.assertEqual(first,scope.article_identity({'url':base+'1&sn=changed&scene=3'}))
        self.assertNotEqual(first,scope.article_identity({'url':base+'2&sn=abc'}))
        with self.assertRaises(ValueError):scope.article_identity({'title':'a title is not identity'})

    def test_required_subjects_are_never_dropped_or_given_invented_accounts(self):
        rows=scope.build_members([],[])
        expected={name for names in scope.REQUIRED_GROUPS.values() for name in names}
        self.assertEqual(len(expected),39)
        self.assertEqual({row['subject'] for row in rows},expected)
        self.assertTrue(all(not row['stable_id'] for row in rows))
        self.assertTrue(all(row['identity_status']=='UNCONFIRMED' for row in rows))

    def test_name_match_alone_does_not_confirm_official_identity(self):
        original=[{'name':'量子位','url':'https://qbitai.example/','priority':'P0','category':'media','access':'open'}]
        accounts=[{'name':'量子位','book_id':'MP_WXS_123456','identity_verification':'historical account lookup'}]
        row=next(row for row in scope.build_members(original,accounts) if row['subject']=='量子位')
        self.assertEqual(row['stable_id'],'MP_WXS_123456')
        self.assertEqual(row['identity_status'],'ACCOUNT_ID_KNOWN_OFFICIAL_RELATION_PENDING')
        self.assertFalse(row['identity_evidence']['current_official_identity_verified'])

    def test_multiple_accounts_are_independent_members_not_name_merged(self):
        accounts=[{'name':'锦秋集','book_id':'MP_WXS_123456','identity_verification':'basis'},
                  {'name':'锦秋基金','book_id':'MP_WXS_789012','identity_verification':'second basis'}]
        rows=[row for row in scope.build_members([],accounts) if row['subject']=='锦秋基金']
        self.assertEqual(len(rows),2)
        self.assertEqual(len({row['member_key'] for row in rows}),2)

    def test_infoq_topic_is_not_silently_mapped_to_generic_infoq(self):
        accounts=[{'name':'InfoQ','book_id':'MP_WXS_123456','identity_verification':'basis'}]
        rows=scope.build_members([],accounts)
        self.assertFalse(next(row for row in rows if row['subject']=='InfoQ AI')['stable_id'])
        self.assertEqual(next(row for row in rows if row['subject']=='InfoQ')['stable_id'],'MP_WXS_123456')

    def test_original_archive_all_rows_and_priorities_are_retained(self):
        registry,accounts=scope._load_inputs()
        rows=scope.build_members(registry['sources'],accounts)
        retained={json.dumps(original,sort_keys=True,ensure_ascii=False) for row in rows for original in row['snapshot']['original_rows']}
        expected={json.dumps(original,sort_keys=True,ensure_ascii=False) for original in registry['sources']}
        self.assertEqual(retained,expected)
        self.assertEqual(len(registry['sources']),148)
        self.assertEqual({row['stable_id'] for row in rows if row['stable_id']},{a['book_id'] for a in accounts})
        self.assertTrue(any(row['priority']=='P1' for row in rows))


class ScopeDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous_schema=db.SCHEMA
        cls.schema='wi_test_'+uuid.uuid4().hex
        db.SCHEMA=cls.schema
        try:
            db.migrate()
            cls.frozen=scope.freeze_scope()
            cls.member=next(row for row in scope.scope_rows() if row['stable_id'])
        except Exception:
            db.SCHEMA=cls.previous_schema
            raise

    @classmethod
    def tearDownClass(cls):
        db.SCHEMA=cls.previous_schema

    def test_restart_reuses_original_scope_and_window(self):
        again=scope.freeze_scope()
        self.assertEqual(again['version_id'],self.frozen['version_id'])
        self.assertEqual(again['historical_start'],scope.HISTORICAL_START)
        self.assertEqual(again['historical_end'],scope.HISTORICAL_END)
        self.assertEqual(db.one('SELECT count(*) AS n FROM scope_versions')['n'],1)

    def test_all_members_have_twenty_five_months_including_unconfirmed_subjects(self):
        rows=db.rows('SELECT account_id,count(*) AS n FROM history_coverage GROUP BY account_id')
        self.assertTrue(rows)
        self.assertTrue(all(row['n']==25 for row in rows))
        target=db.one('SELECT * FROM scope_members WHERE subject=%s',('IT桔子',))
        self.assertFalse(target['stable_id'])
        self.assertEqual(db.one('SELECT count(*) AS n FROM history_coverage WHERE account_id=%s',(target['id'],))['n'],25)

    def test_scope_manifest_and_member_identity_cannot_be_rewritten(self):
        with self.assertRaises(Exception):
            db.one('UPDATE scope_versions SET historical_start=now() WHERE version_id=%s RETURNING version_id',(self.frozen['version_id'],))
        with self.assertRaises(Exception):
            db.one("UPDATE scope_members SET stable_id='invented' WHERE id=%s RETURNING id",(self.member['id'],))
        self.assertEqual(db.one('SELECT stable_id FROM scope_members WHERE id=%s',(self.member['id'],))['stable_id'],self.member['stable_id'])

    def test_directory_preserves_subarticles_batches_and_accounting(self):
        account=self.member['id']; push=uuid.uuid4().hex
        articles=[{'url':f'https://mp.weixin.qq.com/s?__biz=synthetic&mid={push}&idx={i}',
                   'title':'Synthetic independent subarticle','published_at':'2025-06-15T10:00:00+08:00'} for i in (1,2)]
        batch=scope.record_batch(account,'offline_fixture',{'offset':0},{'articles':articles},0,1,end_basis='none')
        inserted=[scope.record_directory_entry(account,row,batch['id']) for row in articles]
        again=scope.record_directory_entry(account,articles[0],batch['id'])
        self.assertEqual(inserted[0]['id'],again['id'])
        self.assertNotEqual(inserted[0]['id'],inserted[1]['id'])
        self.assertEqual(again['relevance'],'PENDING')
        self.assertEqual(again['temporal_class'],'HISTORICAL')
        balance=scope.directory_balance()
        self.assertTrue(balance['balanced'])
        self.assertFalse(balance['proves_directory_completeness'])
        month=db.one('SELECT * FROM history_coverage WHERE account_id=%s AND month=%s',(account,'2025-06'))
        self.assertEqual(month['status'],'PARTIAL')
        self.assertIsNone(month['published_total'])

    def test_later_permalink_enriches_review_entry_without_duplicate(self):
        account=self.member['id']; review='review-'+uuid.uuid4().hex
        first=scope.record_directory_entry(account,{'review_id':review,'title':'Known only from list'})
        second=scope.record_directory_entry(account,{'review_id':review,'url':'https://mp.weixin.qq.com/s?__biz=abc&mid='+uuid.uuid4().hex+'&idx=1',
                                                  'published_at':'2025-07-01T09:00:00+08:00'})
        self.assertEqual(first['id'],second['id'])
        self.assertEqual(second['temporal_class'],'HISTORICAL')
        self.assertEqual(second['first_discovered_at'],first['first_discovered_at'])
        self.assertEqual(db.one('SELECT count(*) AS n FROM directory_article_observations WHERE directory_article_id=%s',(first['id'],))['n'],2)

    def test_title_only_cannot_exclude_and_unknown_date_remains_unknown(self):
        with self.assertRaises(ValueError):
            scope.record_directory_entry(self.member['id'],{'review_id':'negative-'+uuid.uuid4().hex,'title':'年会活动','relevance':'UNRELATED'})
        row=scope.record_directory_entry(self.member['id'],{'review_id':'unknown-'+uuid.uuid4().hex,'title':'融资快讯'})
        self.assertEqual(row['relevance'],'PENDING')
        self.assertEqual(row['temporal_class'],'UNKNOWN')

    def test_zero_search_result_does_not_prove_month_complete(self):
        with self.assertRaises(ValueError):
            scope.set_month_coverage(self.member['id'],'2025-02','VERIFIABLE_COMPLETE',{'search_empty':True},published_total=0)
        row=scope.set_month_coverage(self.member['id'],'2025-02','TOTAL_UNKNOWN',{'search_empty':True})
        self.assertEqual(row['status'],'TOTAL_UNKNOWN')
        self.assertIsNone(row['published_total'])

    def test_coverage_proof_must_cover_exact_target_interval(self):
        proof={'independent_directory_evidence':'independent signed fixture manifest',
               'pagination_end_evidence':'explicit complete catalog export',
               'crosscheck_evidence':'separate fixture cross-check','provider_guarantees_complete':True,
               'interval_coverage':{'start':'2025-02-15T00:00:00+08:00','end':'2025-03-01T00:00:00+08:00'}}
        with self.assertRaises(ValueError):
            scope.set_month_coverage(self.member['id'],'2025-02','VERIFIABLE_COMPLETE',proof,published_total=0)
        proof['interval_coverage']['start']='2025-02-01T00:00:00+08:00'
        row=scope.set_month_coverage(self.member['id'],'2025-02','VERIFIABLE_COMPLETE',proof,published_total=0)
        self.assertEqual(row['status'],'VERIFIABLE_COMPLETE')


if __name__=='__main__':unittest.main(verbosity=2)

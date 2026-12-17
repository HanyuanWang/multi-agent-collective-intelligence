"""Delivery metrics must preserve unknown denominators, scope and raw evidence."""
import copy
import csv
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

PROJECT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(PROJECT/'.local-deps'),str(PROJECT/'wechat-intelligence')]
import wi_delivery as delivery


def fixture():
    doc={'url':'https://mp.weixin.qq.com/s/example','title':'年度访谈','source_kind':'wechat',
         'markdown':'甲科技于2023年完成融资。','html':'<article><p>甲科技于2023年完成融资。</p></article>',
         'paragraphs':[{'id':'p1','kind':'p','text':'甲科技于2023年完成融资。'}],
         'integrity_status':'TEXT_COMPLETE_ASSETS_PARTIAL','analysis_allowed':True,
         'metadata':{'weread_book_id':'MP_WXS_123456','content_storage_allowed':True}}
    article={'id':'a1','url':doc['url'],'title':doc['title'],'source_kind':'wechat','document':doc,
             'publisher':'真实候选账号','published_at':'2026-10-01T12:00:00+08:00',
             'integrity_status':doc['integrity_status'],'analysis_allowed':True,'version':1,
             'collected_at':'2026-11-03T04:00:00+00:00','content_hash':'bodyhash','duplicate_of':None}
    return {'cutoff_at':datetime(2026,11,3,4,0,tzinfo=timezone.utc),'database_schema':'test',
      'scope_versions':[{'version_id':'v1','version_kind':'FROZEN','frozen_at':'2026-11-03T03:00:00+00:00'}],
      'scope_members':[{'id':'m1','scope_version':'v1','subject':'甲机构','stable_id':'MP_WXS_123456',
                        'identity_status':'historical_evidence','snapshot':{},'priority':'P1'},
                       {'id':'m2','scope_version':'v1','subject':'乙机构','stable_id':'','snapshot':{},'blocking_reason':'身份待核'}],
      'history_coverage':[{'id':'c1','scope_version':'v1','account_id':'m1','month':'2024-11',
                          'range_start':'2024-11-03T00:00:00+08:00','range_end':'2024-12-01T00:00:00+08:00',
                          'status':'TOTAL_UNKNOWN','published_total':None,'proof':{}},
                         {'id':'c2','scope_version':'v1','account_id':'m2','month':'2024-11','status':'UNPROCESSED','proof':{}}],
      'directory_articles':[{'id':'d1','scope_version':'v1','account_id':'m1','article_key':'wx:123:456:1',
                             'article_id':'a1','title':'年度访谈','published_at':article['published_at'],
                             'relevance':'RELATED','relevance_reason':'正文明确披露融资事件','storage_authorized':True}],
      'articles':[article],'article_versions':[{'id':'av1','article_id':'a1','version':1,'document':copy.deepcopy(doc)}],
      'facts':[{'id':'f1','article_id':'a1','article_version':1,'track':'startup','category':'funding',
                'field':'funding_event','entity_name':'甲科技','value':{'event_date':'2023年','amount_original':'近亿元'},
                'paragraph_id':'p1','quote':'甲科技于2023年完成融资。','active':True,'evidence_group':'g1'}],
      'extraction_runs':[{'id':'x1','article_id':'a1','article_version':1,'result':{'facts':[]}}],
      'sources':[],'jobs':[],'logs':[],'directory_batches':[],'weread_status':{'ready':True,'paused':False}}


class DeliveryTests(unittest.TestCase):
    def test_fixed_window_half_open_and_unknown_time_not_replaced(self):
        self.assertEqual(delivery.window_for('2024-11-03T00:00:00+08:00'),'HISTORICAL')
        self.assertEqual(delivery.window_for('2024-11-02T23:59:59+08:00'),'OUTSIDE_WINDOW')
        self.assertEqual(delivery.window_for('2026-11-03T00:00:00+08:00'),'INCREMENTAL')
        self.assertEqual(delivery.window_for(None),'DATE_UNKNOWN')
        self.assertEqual(delivery.window_for('2026-11-03 00:00:00'),'DATE_UNKNOWN')

    def test_unknown_total_never_uses_discovered_count_as_denominator(self):
        c=delivery.compile_snapshot(fixture());o=c['overview']
        self.assertIsNone(o['metrics']['directory_discovery_rate']['denominator'])
        self.assertIsNone(o['metrics']['directory_discovery_rate']['value'])
        self.assertTrue(o['ledger']['balanced'])
        self.assertFalse(o['ledger']['proves_publication_completeness'])
        self.assertEqual(o['status'],'PARTIAL')

    def test_text_and_whole_article_original_ratios_are_distinct(self):
        m=delivery.compile_snapshot(fixture())['overview']['metrics']
        self.assertEqual(m['wechat_original_fulltext']['numerator'],0)
        self.assertEqual(m['wechat_text_complete_assets_pending']['numerator'],1)

    def test_title_only_cannot_be_silently_marked_irrelevant(self):
        d=fixture();d['directory_articles'][0].update(article_id=None,relevance='PENDING',title='活动花絮')
        d['articles']=[];d['facts']=[]
        o=delivery.compile_snapshot(d)['overview']
        self.assertEqual(o['ledger']['pending'],1)
        self.assertEqual(o['ledger']['unrelated'],0)

    def test_unresolved_institution_remains_in_exceptions_and_scope(self):
        c=delivery.compile_snapshot(fixture())
        self.assertEqual(c['overview']['stats']['subjects'],2)
        self.assertEqual(c['overview']['stats']['unresolved_subjects'],1)
        self.assertTrue(any(e['kind']=='ACCOUNT_IDENTITY' and e['account_id']=='m2' for e in c['exceptions']))

    def test_extension_does_not_silently_expand_original_frozen_scope(self):
        d=fixture();d['scope_versions'].append({'version_id':'v2','version_kind':'EXTENSION','frozen_at':'2026-11-04T00:00:00Z'})
        d['scope_members'].append({'id':'new','scope_version':'v2','subject':'新账号'})
        self.assertEqual(delivery.compile_snapshot(d)['overview']['scope_version'],'v1')
        self.assertEqual(len(delivery.compile_snapshot(d)['scope']),2)

    def test_article_publication_time_does_not_change_financing_event_year(self):
        c=delivery.compile_snapshot(fixture())
        self.assertEqual(c['facts'][0]['window'],'HISTORICAL')
        self.assertEqual(c['facts'][0]['value']['event_date'],'2023年')

    def test_evidence_is_checked_against_exact_referenced_version(self):
        d=fixture();d['article_versions'][0]['document']['paragraphs'][0]['text']='另一个版本的正文。'
        c=delivery.compile_snapshot(d)
        self.assertFalse(c['evidence'][0]['quote_matches_version'])
        self.assertEqual(c['overview']['metrics']['evidence_coverage']['numerator'],0)
        self.assertTrue(any(e['kind']=='EVIDENCE' for e in c['exceptions']))

    def test_official_complement_requires_explicit_correspondence(self):
        d=fixture();d['articles'][0]['source_kind']='official'
        c=delivery.compile_snapshot(d)
        self.assertEqual(c['overview']['metrics']['content_available_with_verified_official_complements']['numerator'],0)
        d['articles'][0]['document']['metadata']['wechat_correspondence']={'verified':True,'wechat_url':'https://mp.weixin.qq.com/s/confirmed'}
        self.assertEqual(delivery.compile_snapshot(d)['overview']['metrics']['content_available_with_verified_official_complements']['numerator'],1)

    def test_scope_unmatched_supplement_never_improves_frozen_scope_coverage(self):
        d=fixture();a=copy.deepcopy(d['articles'][0]);a.update(id='external',url='https://example.com/old',source_kind='official')
        a['document']['metadata'].pop('weread_book_id');d['articles'].append(a)
        c=delivery.compile_snapshot(d)
        self.assertEqual(c['overview']['ledger']['discovered'],1)
        self.assertEqual(len(c['directory']),2)
        self.assertEqual(next(r for r in c['directory'] if r['article_id']=='external')['scope_membership'],'UNMATCHED_SUPPLEMENT')

    def test_actual_channel_verification_block_is_not_hidden(self):
        d=fixture();d['weread_status']={'ready':False,'paused':True,'diagnostic':'微信读书要求本人验证，-2041'}
        c=delivery.compile_snapshot(d)
        self.assertTrue(any(e['kind']=='CHANNEL_ACCESS' and '-2041' in e['reason'] for e in c['exceptions']))

    def test_rules_executed_does_not_mean_full_applicable_template_passed(self):
        d=fixture();d['article_processing']=[{'article_id':'a1','article_version':1,'scope_version':'v1',
            'execution_status':'COMPLETED','template_status':'PARTIAL','evidence_invalid':0}]
        c=delivery.compile_snapshot(d)
        self.assertTrue(c['directory'][0]['extraction_executed'])
        self.assertFalse(c['directory'][0]['structured'])
        self.assertEqual(c['overview']['metrics']['all_known_related_structured']['numerator'],0)
        d['article_processing'][0]['template_status']='COMPLETED'
        self.assertEqual(delivery.compile_snapshot(d)['overview']['metrics']['all_known_related_structured']['numerator'],1)

    def test_only_independent_human_review_records_form_quality_estimates(self):
        d=fixture();d['quality_batches']=[{'id':'q1','scope_version':'v1'}]
        d['quality_reviews']=[{'batch_id':'q1','directory_id':'d1','independent':False,'checked_facts':100,'supported_correct':100,
            'annotated_target_facts':100,'correctly_extracted':100}]
        self.assertEqual(delivery.compile_snapshot(d)['overview']['quality']['sample_size'],0)
        d['quality_reviews'][0]['independent']=True
        q=delivery.compile_snapshot(d)['overview']['quality']
        self.assertEqual(q['sample_size'],1);self.assertEqual(q['precision'],1)
        self.assertLess(q['confidence_interval']['precision']['lower'],.98)
        self.assertEqual(q['status'],'PENDING_INDEPENDENT_REVIEW')

    def test_strong_official_relationship_augments_original_row_without_new_article_denominator(self):
        d=fixture();d['articles'][0]['integrity_status']='ACCESS_RESTRICTED'
        alternate=copy.deepcopy(d['articles'][0]);alternate.update(id='o1',source_kind='official',integrity_status='FULL_VERIFIED')
        alternate['document']['metadata'].pop('weread_book_id');d['articles'].append(alternate)
        d['source_relationships']=[{'wechat_directory_id':'d1','alternate_article_id':'o1','relationship':'official_sync',
            'evidence':{'matching_links':['https://mp.weixin.qq.com/s/example']},'verified_by':'independent-reviewer'}]
        m=delivery.compile_snapshot(d)['overview']['metrics']
        self.assertEqual(m['wechat_original_fulltext']['numerator'],0)
        self.assertEqual(m['content_available_with_verified_official_complements']['numerator'],1)
        self.assertEqual(m['content_available_with_verified_official_complements']['denominator'],1)

    def test_seven_days_and_quality_are_not_inferred_from_logs_or_engineering_tests(self):
        d=fixture();d['logs']=[{'created_at':f'2026-11-{i:02d}T12:00:00+08:00'} for i in range(1,9)]
        o=delivery.compile_snapshot(d)['overview']
        self.assertEqual(o['continuous_operation']['verified_consecutive_days'],0)
        self.assertEqual(o['quality']['sample_size'],0)
        self.assertIsNone(o['quality']['precision'])

    def test_csv_formula_injection_and_sensitive_tokens_are_redacted(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'rows.csv'
            delivery._csv(path,[{'name':'=HYPERLINK("bad")','secret':{'accessToken':'do-not-export'},'reason':'Bearer do-not-export password=do-not-export'}],['name','secret','reason'])
            text=path.read_text('utf-8-sig')
            self.assertNotIn('do-not-export',text)
            self.assertTrue(next(csv.DictReader(io_text(text)))['name'].startswith("'="))

    def test_seven_day_clock_requires_each_account_and_finished_natural_days(self):
        d=fixture();d['scope_members']=d['scope_members'][:1]
        from datetime import timedelta
        cutoff=datetime(2026,11,10,4,0,tzinfo=timezone.utc);d['cutoff_at']=cutoff
        d['monitor_runs']=[{'scope_version':'v1','scope_member_id':'m1','run_kind':'incremental',
            'day_bj':(cutoff.date()-timedelta(days=i)).isoformat(),'business_state':'COMPLETED',
            'ended_at':(cutoff-timedelta(days=i)).isoformat()} for i in range(1,8)]
        observed=delivery.compile_snapshot(d)['overview']['continuous_operation']
        self.assertEqual(observed['verified_consecutive_days'],7)
        self.assertEqual(observed['status'],'PENDING_7_NATURAL_DAYS')
        # A second account without observations blocks full-scope day claims.
        d['scope_members'].append({'id':'m2','scope_version':'v1','subject':'另一账号','stable_id':'MP_WXS_222222','snapshot':{}})
        self.assertEqual(delivery.compile_snapshot(d)['overview']['continuous_operation']['verified_consecutive_days'],0)

    def test_official_candidate_observation_never_changes_frozen_account_or_coverage(self):
        d=fixture();d['source_identity_observations']=[{'id':'obs1','member_id':'m2','scope_version':'v1',
            'state':'CANDIDATE_LINKS','observed_at':'2026-11-03T12:00:00+08:00',
            'observed_links':[{'observed_stable_id':'MP_WXS_999999','url':'https://mp.weixin.qq.com/s/candidate'}],
            'basis':{'frozen_identity_modified':False},'request_sent':True}]
        c=delivery.compile_snapshot(d)
        m=next(r for r in c['scope'] if r['id']=='m2')
        self.assertEqual(m['stable_id'],'')
        self.assertEqual(m['latest_observation_state'],'CANDIDATE_LINKS')
        self.assertEqual(c['overview']['stats']['mapped_accounts'],1)
        self.assertEqual(c['overview']['ledger']['discovered'],1)
        self.assertFalse(c['overview']['identity_observations']['candidate_links_count_as_wechat_coverage'])

    def test_package_contains_real_versions_and_full_required_filenames(self):
        with tempfile.TemporaryDirectory() as folder:
            c=delivery.compile_snapshot(fixture());out=Path(folder)/'package'
            delivery._write_package(c,out)
            for name in ('scope_manifest.csv','history_coverage.csv','article_manifest.csv','company_facts.jsonl','industry_facts.jsonl','evidence.jsonl','exceptions.csv','acceptance_report.md'):
                self.assertTrue((out/name).exists(),name)
            self.assertIn('甲科技',(out/'fulltext/a1/v1/article.md').read_text('utf-8'))
            self.assertEqual(json.loads((out/'metrics.json').read_text('utf-8'))['status'],'PARTIAL')

    def test_missing_storage_authorization_preserves_gap_and_omits_fulltext(self):
        d=fixture();d['articles'][0]['document']['metadata'].pop('content_storage_allowed')
        d['article_versions'][0]['document']['metadata'].pop('content_storage_allowed')
        d['directory_articles'][0]['storage_authorized']=None
        with tempfile.TemporaryDirectory() as folder:
            c=delivery.compile_snapshot(d);out=Path(folder)/'package';delivery._write_package(c,out)
            self.assertFalse((out/'fulltext/a1/v1/article.md').exists())
            self.assertTrue(any(e['kind']=='STORAGE_PERMISSION' for e in c['exceptions']))

    def test_package_path_cannot_escape_delivery_directory(self):
        with self.assertRaises(ValueError):delivery.package_path('../credentials')


def io_text(value):
    import io
    return io.StringIO(value)


if __name__=='__main__':unittest.main()

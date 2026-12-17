"""Read models preserve denominators and keep raw candidates out of trusted views."""
import copy
import sys
import unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch,MagicMock

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_dq_reports as reports

AT=datetime(2026,11,3,9,tzinfo=timezone.utc)


def fixture():
    d={name:[] for name in reports.TABLES}
    d.update({name:[] for name in ('companies','funding_events','scope_members','scope_versions',
        'history_coverage','monitor_runs','source_identity_observations','directory_articles',
        'collection_channels','channel_host_holds','sources','articles','facts','jobs','account_request_batches')})
    d.update(cutoff_at=AT,ready=True,schema='synthetic')
    d['quality_runs']=[{'id':'old','started_at':AT.replace(hour=8)}, {'id':'run','started_at':AT}]
    d['companies']=[{'id':'c1','name':'the','data':{}},{'id':'c2','name':'Actual Robotics','data':{}}]
    d['entity_assessments']=[{'id':'a','run_id':'run','raw_company_id':'c1','raw_name':'the',
        'normalized_name':'the','entity_type':'Other','status':'LOCALLY_REVIEWED','identity_status':'UNVERIFIED',
        'assessment':{'status':'INVALID_CANDIDATE'},'review_status':'NEEDS_REVIEW'}]
    d['scope_members']=[{'id':'member','subject':'Synthetic','account_name':'Synthetic Account',
        'stable_id':'MP_WXS_12345','source_id':'source','identity_status':'HISTORICAL_EVIDENCE',
        'official_url':'https://example.test','aliases':[],'identity_evidence':{},
        'history_capability':'TOTAL_UNKNOWN','blocking_reason':'未知全量'}]
    d['monitor_runs']=[{'scope_member_id':'member'}]
    d['jobs']=[{'id':'queued-with-auth','kind':'scope_incremental','source_id':'source',
        'channel_id':'weread','payload':{'account_id':'member'},'network_attempts':0,
        'status':'auth_required','blocked_state':'AUTH_REQUIRED','updated_at':AT,'result':{}}]
    for aid,status,allowed in [('a','FULL_VERIFIED',True),('b','TEXT_COMPLETE_ASSETS_PARTIAL',True),('c','TITLE_ONLY',False)]:
        d['articles'].append({'id':aid,'duplicate_of':None,'version':1,'integrity_status':status,'analysis_allowed':allowed})
    d['facts']=[{'id':'fact1','article_id':'a','article_version':1,'active':True},
                {'id':'old-version','article_id':'a','article_version':0,'active':True}]
    for fid in ('f1','f2','f3'):
        d['funding_events'].append({'id':fid,'company_name':'Actual Robotics','round':'A',
            'amount_original':'一亿元','currency':'CNY','data':{'statement':'原始披露'}})
    d['verified_funding_events']=[{'run_id':'run','raw_funding_event_id':'f1','status':'VERIFIED',
        'fields':{'amount_original':'一亿元'},'field_statuses':{},'event_fingerprint':'same-event'},
        {'run_id':'run','raw_funding_event_id':'f2','status':'VERIFIED','fields':{'amount_original':'一亿元'},
         'field_statuses':{},'event_fingerprint':'same-event'}]
    return d


def admit_fixture(data):
    # Structural corpus admission is separate from each claim's original evidence policy.
    pairs=[('COMPANY',r['id']) for r in data['companies']]+[('FUNDING_EVENT',r['id']) for r in data['funding_events']]
    pairs += [('LEGACY_SOURCE',r['id']) for r in data['verification_sources']]
    pairs += [('LEGACY_EVIDENCE',r['id']) for r in data['verification_evidence']]
    data['corpus_record_state']=[{'record_type':kind,'record_id':rid,'quality_status':'ACTIVE','reason_code':'ISOLATED_TEST_ADMISSION','reason':'Synthetic test-only admission'} for kind,rid in pairs]
    return data


def support_fixture_claim(data,claim):
    claim['decision_version']=1;cid=claim['id'];policy='synthetic-current-policy'
    data['verification_decisions'].append({'claim_id':cid,'version':1,'status':'VERIFIED','agent_version':policy})
    data['verification_sources'].append({'id':'source-'+cid})
    data['verification_evidence'].append({'id':'evidence-'+cid,'claim_id':cid,'source_id':'source-'+cid,
        'independence_group':cid,'independent_external':True,'relation':'SUPPORTS','validity_status':'ACTIVE','validated_by':policy})


class ReadModelTests(unittest.TestCase):
    def setUp(self):
        # Entity routes now use a bounded snapshot; preserve these pure projection fixtures.
        self.entity_snapshot=patch.object(reports,'_entity_snapshot',side_effect=lambda **kwargs:reports._projection_snapshot())
        self.entity_snapshot.start();self.addCleanup(self.entity_snapshot.stop)

    def test_mixed_policy_versions_remain_current_for_their_own_latest_decisions(self):
        data=fixture()
        for cid,raw_id,version in [('first','c1','verification-agent-1.3'),('second','c2','verification-agent-1.3.1')]:
            data['verification_claims'].append({'id':cid,'run_id':'run','record_type':'company',
                'raw_record_id':raw_id,'field':'identity','status':'VERIFIED','decision_version':1})
            data['verification_decisions'].append({'claim_id':cid,'version':1,'agent_version':version})
            data['verification_sources'].append({'id':cid})
            data['verification_evidence'].append({'id':cid,'claim_id':cid,'source_id':cid,'independence_group':cid,
                'independent_external':True,'relation':'SUPPORTS','validity_status':'ACTIVE','validated_by':version})
        admit_fixture(data)
        with patch.object(reports,'_projection_snapshot',return_value=data):rows=reports.entities()['items']
        self.assertEqual([r['source_count'] for r in rows],[1,1])
        self.assertEqual({r['claims'][0]['evidence_policy_version'] for r in rows},
            {'verification-agent-1.3','verification-agent-1.3.1'})

    def test_only_active_current_claim_decision_policy_evidence_contributes_to_current_sources(self):
        data=fixture();data['verification_claims']=[{'id':'claim','run_id':'run','record_type':'company',
            'raw_record_id':'c2','field':'identity','status':'CORROBORATED','decision_version':2}]
        data['verification_decisions']=[{'claim_id':'claim','version':1,'agent_version':'old-policy'},
            {'claim_id':'claim','version':2,'agent_version':'current-claim-policy'}]
        data['verification_sources']=[{'id':'s1'},{'id':'s2'},{'id':'s3'}]
        data['verification_evidence']=[{'id':str(i),'claim_id':'claim','source_id':source,'independence_group':source,
            'independent_external':True,'relation':'SUPPORTS','validity_status':status,'validated_by':version}
            for i,(source,status,version) in enumerate([('s1','ACTIVE','current-claim-policy'),
                ('s2','RETRACTED','current-claim-policy'),('s3','ACTIVE','old-policy')])]
        admit_fixture(data)
        with patch.object(reports,'_projection_snapshot',return_value=data):row=next(r for r in reports.entities()['items'] if r['id']=='c2')
        self.assertEqual(row['source_count'],1)
        self.assertEqual(row['independent_source_count'],1)
        self.assertEqual([e['source_id'] for e in row['claims'][0]['evidence']],['s1'])
        self.assertEqual({e['source_id'] for e in row['claims'][0]['historical_evidence']},{'s2','s3'})
        self.assertEqual(row['claims'][0]['evidence_policy_version'],'current-claim-policy')
        self.assertEqual(row['claims'][0]['current_decision']['version'],2)

    def test_identity_conflict_does_not_expose_old_link_as_current_trusted_entity(self):
        data=fixture();data['entity_assessments'][0].update(identity_status='CONFLICT',verified_entity_id='old-verified')
        data['verified_entities']=[{'id':'old-verified','canonical_name':'Previously Trusted','website':'https://example.test'}]
        with patch.object(reports,'_projection_snapshot',return_value=data):result=next(r for r in reports.entities()['items'] if r['id']=='c1')
        self.assertIsNone(result['canonical_name'])
        self.assertIsNone(result['trusted_entity'])

    def test_superseded_corrections_remain_history_without_becoming_pending_proposals(self):
        data=fixture();data['quality_corrections']=[{'id':str(i),'run_id':'run','record_type':'company',
            'raw_record_id':'c2','status':status} for i,status in enumerate(
            ('SUPERSEDED','SUPERSEDED_legacy','RETRACTED_BY_POLICY','RETRACTED_BY_POLICY_legacy',
             'APPLIED_TO_TRUSTED_LAYER','ENRICHED_TRUSTED_FIELD','NORMALIZATION_ONLY','PROPOSED'))]
        with patch.object(reports,'_projection_snapshot',return_value=data):result=reports.overview()
        self.assertEqual(result['counts']['corrections_superseded'],2)
        self.assertEqual(result['counts']['corrections_retracted'],2)
        self.assertEqual(result['counts']['corrections_proposed'],1)
        self.assertEqual(result['counts']['corrections_applied'],1)
        self.assertEqual(result['counts']['normalizations'],1)

    def test_incremental_run_preserves_campaign_denominator_and_previous_targets(self):
        data=fixture()
        data['quality_runs'][1]['parameters']={'raw_company_ids':['c1','c2'],'raw_funding_event_ids':['f1','f2','f3']}
        data['quality_runs'].append({'id':'child','started_at':AT.replace(hour=10),'parameters':{
            'run_kind':'INCREMENTAL','root_run_id':'run','parent_run_id':'run'}})
        data['companies'].append({'id':'c3','name':'New AI','data':{}})
        data['verification_claims']=[{'id':'old-claim','run_id':'run','record_type':'company',
            'raw_record_id':'c2','field':'identity','status':'INSUFFICIENT_EVIDENCE','created_at':AT},
            {'id':'new-claim','run_id':'child','record_type':'company','raw_record_id':'c2',
             'field':'identity','status':'VERIFIED','created_at':AT.replace(hour=10)}]
        data['entity_assessments'].append({'id':'new-assessment','run_id':'child','raw_company_id':'c2',
            'raw_name':'Actual Robotics','normalized_name':'Actual Robotics','entity_type':'Company',
            'status':'VERIFIED','identity_status':'VERIFIED','assessment':{},'created_at':AT})
        support_fixture_claim(data,data['verification_claims'][-1]);admit_fixture(data)
        with patch.object(reports,'_projection_snapshot',return_value=data):
            overview=reports.overview();entities=reports.entities()
        self.assertEqual(overview['run']['id'],'run')
        self.assertEqual(overview['metrics']['entity_identity']['denominator'],2)
        self.assertEqual(overview['metrics']['entity_identity']['numerator'],1)
        self.assertEqual(overview['counts']['additional_company_targets'],1)
        self.assertEqual(entities['total'],3)
        self.assertEqual(overview['claim_states'],{'VERIFIED':1})
        self.assertEqual(next(r for r in entities['items'] if r['id']=='c1')['local_assessment_status'],'INVALID_CANDIDATE')

    def test_requested_month_window_keeps_frozen_rows_and_includes_today(self):
        data=fixture();zone=reports.BJ
        start=datetime(2025,1,1,tzinfo=zone);end=datetime(2026,11,3,18,tzinfo=zone)
        data['quality_runs'][1].update(window_start=start,window_end=end)
        cursor=datetime(2024,11,1,tzinfo=zone)
        while cursor<end:
            following=cursor.replace(year=cursor.year+(cursor.month==12),month=cursor.month%12+1)
            lower=max(cursor,datetime(2024,11,3,tzinfo=zone));upper=min(following,datetime(2026,11,3,tzinfo=zone))
            data['history_coverage'].append({'id':cursor.strftime('%Y-%m'),'account_id':'member','month':cursor.strftime('%Y-%m'),
                'range_start':lower,'range_end':upper,'status':'TOTAL_UNKNOWN','published_total':None,'blocking_reason':'未知'})
            cursor=following
        with patch.object(reports,'_projection_snapshot',return_value=data):result=reports.months(limit=1000)
        self.assertEqual(result['frozen_total'],25)
        self.assertEqual(result['requested_total'],23)
        self.assertEqual(len(data['history_coverage']),25)
        november=next(r for r in result['items'] if r['month']=='2026-11')
        self.assertTrue(november['window_extended_beyond_frozen'])
        self.assertEqual(november['range_end'],end.isoformat())
        self.assertEqual(november['frozen_range_end'],datetime(2026,11,3,tzinfo=zone).isoformat())

    def test_missing_migration_is_error_not_synthetic_zero(self):
        conn=MagicMock()
        conn.execute.return_value.fetchone.return_value={'at':AT}
        conn.execute.return_value.fetchall.return_value=[]
        with patch.object(reports.db,'connection') as connection:
            connection.return_value.__enter__.return_value=conn
            with self.assertRaises(reports.QualityNotReady):reports.overview()

    def test_stable_id_and_monitor_configuration_are_not_verified_or_checked(self):
        with patch.object(reports,'_projection_snapshot',return_value=fixture()):
            result=reports.overview()
        self.assertEqual(result['counts']['stable_mapped'],1)
        self.assertEqual(result['metrics']['account_identity']['numerator'],0)
        self.assertEqual(result['counts']['configured_account_monitors'],1)
        self.assertEqual(result['counts']['actual_account_checks'],0)
        self.assertEqual(result['metrics']['text_reading']['numerator'],2)
        self.assertEqual(result['metrics']['complete_media_reading']['numerator'],1)
        self.assertIsNone(result['publication_total'])
        self.assertEqual(result['counts']['active_current_facts'],1)

    def test_invalid_word_keeps_raw_name_without_pretending_standard_name(self):
        with patch.object(reports,'_projection_snapshot',return_value=fixture()):
            result=reports.entities(status='INVALID_CANDIDATE')
            totals=reports.overview()
        self.assertEqual(result['total'],1)
        self.assertEqual(result['items'][0]['raw_name'],'the')
        self.assertEqual(result['items'][0]['normalized_name'],'')
        self.assertEqual(totals['counts']['company_name_errors'],1)

    def test_default_funding_is_trusted_and_event_fingerprint_deduped(self):
        data=fixture()
        for raw_id in ('f1','f2'):
            claim={'id':'claim-'+raw_id,'run_id':'run','record_type':'funding','raw_record_id':raw_id,'field':'amount_original','status':'VERIFIED'}
            data['verification_claims'].append(claim);support_fixture_claim(data,claim)
        admit_fixture(data)
        with patch.object(reports,'_projection_snapshot',side_effect=lambda:copy.deepcopy(data)):
            verified=reports.funding()
            raw=reports.funding(status='RAW')
            with patch.object(reports,'_snapshot',side_effect=lambda:copy.deepcopy(data)):
                exported=reports.export_report('funding')
        self.assertEqual(verified['total'],1)
        self.assertEqual({r['id'] for r in verified['items'][0]['raw_records']},{'f1','f2'})
        self.assertEqual([r['id'] for r in raw['items']],['f3'])
        self.assertEqual(exported['total'],3)

    def test_historical_actual_request_is_not_lost_when_meter_did_not_exist(self):
        data=fixture();data['account_request_batches']=[{'id':'proof','account_id':'member',
            'provider':'weread_authenticated','status':'BLOCKED','observed_at':AT,
            'request_sent':True,'category':'verification_required'}]
        with patch.object(reports,'_projection_snapshot',return_value=data):result=reports.accounts()
        row=result['items'][0]
        self.assertTrue(row['actual_account_check_executed'])
        self.assertEqual(row['last_actual_check_status'],'BLOCKED')
        self.assertFalse(row['identity_corroborated'])

    def test_runs_and_unbounded_export_do_not_silently_drop_records(self):
        data=fixture();data['companies']=[{'id':str(i),'name':'Synthetic '+str(i),'data':{}} for i in range(1003)]
        with patch.object(reports,'_projection_snapshot',return_value=data):
            self.assertEqual(reports.runs()['total'],2)
            with patch.object(reports,'_snapshot',return_value=data):
                exported=reports.export_report('entities')
        self.assertEqual(exported['total'],1003)
        self.assertEqual(len(exported['items']),1003)


if __name__=='__main__':unittest.main()

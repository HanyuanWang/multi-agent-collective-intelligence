"""Bounded entity reads and fail-closed evidence projection (isolated fixtures only)."""
import copy
import sys
import unittest
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'tests')]
import wi_dq_reports as reports
from test_dq_reports import fixture,admit_fixture,support_fixture_claim,AT


def dataset():
    data=fixture()
    claim={'id':'company-claim','run_id':'run','record_type':'company','raw_record_id':'c2',
           'field':'identity','status':'VERIFIED','created_at':AT,'context':{'original':'preserved'}}
    data['verification_claims'].append(claim)
    support_fixture_claim(data,claim)
    data['verification_evidence'][0]['external_evidence_id']='external-e'
    data['verification_sources'][0]['external_source_id']='external-s'
    data['entity_assessments'].append({'id':'a2','run_id':'run','raw_company_id':'c2','raw_name':'Actual Robotics',
        'status':'VERIFIED','identity_status':'VERIFIED','normalized_name':'Actual Robotics','entity_type':'Company',
        'verified_entity_id':'v2','assessment':{},'created_at':AT})
    data['verified_entities']=[{'id':'v2','canonical_name':'Actual Robotics'}]
    data['companies'][1]['data']={'original':'preserved'}
    data['facts']=[{'id':'f2','entity_name':'Actual Robotics','quote':'existing original'},
                   {'id':'unrelated-f','entity_name':'Not This Company','quote':'unrelated'}]
    admit_fixture(data)
    data['corpus_record_state'] += [{'record_type':kind,'record_id':rid,'quality_status':'ACTIVE',
        'reason_code':'TEST_ONLY','reason':'isolated test fixture'} for kind,rid in
        [('EXTERNAL_SOURCE','external-s'),('EXTERNAL_EVIDENCE','external-e'),('LEGACY_FACT','f2')]]
    return data


class Cursor:
    def __init__(self,rows):self.rows=rows
    def fetchall(self):return copy.deepcopy(self.rows)
    def fetchone(self):return copy.deepcopy(self.rows[0]) if self.rows else None


class EntityConnection:
    def __init__(self,data):self.data=data;self.queries=[]
    def execute(self,sql,args=()):
        normalized=' '.join(sql.split());self.queries.append((normalized,args))
        if normalized.startswith('SET '):return Cursor([])
        if normalized=='SELECT clock_timestamp() AS at':return Cursor([{'at':AT}])
        if 'FROM pg_tables' in normalized:
            return Cursor([{'tablename':name} for name in reports.TABLES]+[{'tablename':'corpus_record_state'}])
        if 'FROM information_schema.columns' in normalized:
            return Cursor([{'table_name':'verification_evidence','column_name':x} for x in
                ('validity_status','validated_by','validated_at','invalid_reason')]+
                [{'table_name':'verification_sources','column_name':'external_source_id'}])
        table=normalized.split(' FROM ',1)[1].split()[0]
        if table not in self.data:raise AssertionError('Unexpected table read: '+table)
        rows=copy.deepcopy(self.data[table])
        if table=='corpus_record_state':
            wanted=set(zip(*args));rows=[r for r in rows if (r['record_type'],r['record_id']) in wanted]
        elif args:
            key={'entity_assessments':'raw_company_id','verification_claims':'raw_record_id',
                 'verification_evidence':'claim_id','verification_decisions':'claim_id','verification_searches':'claim_id',
                 'quality_corrections':'raw_record_id','human_review_tasks':'raw_record_id','facts':'entity_name'}.get(table,'id')
            rows=[r for r in rows if r.get(key) in args[0]]
        if "record_type='company'" in normalized:rows=[r for r in rows if r['record_type']=='company']
        if table=='companies':
            for row in rows:
                row['raw_context_deferred']='NULL::jsonb' in normalized
                if row['raw_context_deferred']:row['data']=None
        if table=='verification_claims':
            for row in rows:
                row['context_deferred']='true AS context_deferred' in normalized
                if row['context_deferred']:row.pop('context',None)
        return Cursor(rows)


class BoundedEntityTests(unittest.TestCase):
    def setUp(self):
        self.data=dataset();self.conn=EntityConnection(self.data)
        @contextmanager
        def connection():yield self.conn
        self.patch=patch.object(reports.db,'connection',side_effect=connection)
        self.patch.start();self.addCleanup(self.patch.stop)

    def test_list_does_not_read_unrelated_operational_tables_or_bodies(self):
        rows=reports.entities(company_ids=['c2'])
        self.assertEqual(rows['total'],1)
        self.assertEqual(rows['items'][0]['identity_status'],'VERIFIED')
        queries=[q for q,a in self.conn.queries]
        for table in ('jobs','logs','articles','article_versions','funding_events','history_coverage','directory_articles','scope_members'):
            self.assertFalse(any((' FROM '+table) in q for q in queries),table)
        self.assertFalse(any(' FROM facts' in q for q in queries))
        self.assertIn("SET LOCAL lock_timeout='3s'",queries)
        self.assertIn("SET LOCAL statement_timeout='15s'",queries)
        self.assertIn("SET LOCAL transaction_timeout='45s'",queries)
        self.assertTrue(rows['items'][0]['raw_data_deferred'])

    def test_entity_detail_targets_one_company_and_preserves_context_in_same_transaction(self):
        result=reports.entity_detail('c2')
        self.assertEqual(result['raw_data'],{'original':'preserved'})
        self.assertFalse(result['raw_data_deferred'])
        self.assertEqual(result['claims'][0]['context'],{'original':'preserved'})
        self.assertFalse(result['claims'][0]['context_deferred'])
        self.assertEqual([r['id'] for r in result['raw_facts']],['f2'])
        reads=[(q,a) for q,a in self.conn.queries if ' FROM companies' in q]
        self.assertEqual(len(reads),1);self.assertEqual(reads[0][1],(['c2'],))
        self.assertEqual(len([q for q,a in self.conn.queries if q.startswith('SET TRANSACTION')]),1)

    def test_cross_generation_source_veto_downgrades_without_losing_history(self):
        next(r for r in self.data['corpus_record_state'] if r['record_id']=='external-s')['quality_status']='QUARANTINED'
        result=reports.entity_detail('c2');claim=result['claims'][0]
        self.assertEqual(result['identity_status'],'UNVERIFIED')
        self.assertIsNone(result['trusted_entity']);self.assertIsNone(result['canonical_name'])
        self.assertEqual(result['source_count'],0);self.assertEqual(claim['evidence'],[])
        self.assertEqual(claim['historical_status'],'VERIFIED')
        self.assertEqual(len(claim['historical_evidence']),1)
        self.assertEqual(self.data['verification_claims'][0]['status'],'VERIFIED')

    def test_cross_generation_evidence_veto_is_preserved(self):
        next(r for r in self.data['corpus_record_state'] if r['record_id']=='external-e')['quality_status']='REMOVED'
        result=reports.entities(company_ids=['c2'])['items'][0]
        self.assertEqual(result['identity_status'],'UNVERIFIED');self.assertEqual(result['source_count'],0)

    def test_unreviewed_source_never_becomes_verified(self):
        self.data['corpus_record_state']=[r for r in self.data['corpus_record_state'] if r['record_type']!='LEGACY_SOURCE']
        result=reports.entities(company_ids=['c2'])['items'][0]
        self.assertEqual(result['identity_status'],'UNVERIFIED');self.assertEqual(result['source_count'],0)

    def test_filters_and_pagination_follow_projected_current_status(self):
        self.assertEqual(reports.entities(status='INVALID_CANDIDATE')['total'],1)
        self.assertEqual(reports.entities(q='actual robotics')['total'],1)
        result=reports.entities(limit=1,offset=1)
        self.assertEqual(result['total'],2);self.assertEqual(len(result['items']),1)
        self.assertFalse(result['has_more'])

    def test_default_none_keeps_all_companies_for_filtering_and_denominator(self):
        result=reports.entities(company_ids=None)
        self.assertEqual(result['total'],2)
        self.assertEqual({r['id'] for r in result['items']},{'c1','c2'})

    def test_explicit_empty_selection_is_empty_not_all_companies(self):
        result=reports.entities(company_ids=[])
        self.assertEqual(result['total'],0);self.assertEqual(result['items'],[])
        self.assertFalse(any(' FROM verification_claims' in q for q,a in self.conn.queries))

    def test_missing_company_reads_no_evidence_and_returns_real_not_found(self):
        with self.assertRaises(LookupError):reports.entity_detail('absent')
        self.assertFalse(any(' FROM verification_claims' in q for q,a in self.conn.queries))

    def test_missing_evidence_migration_fails_closed(self):
        original=self.conn.execute
        def without_columns(sql,args=()):
            if 'information_schema.columns' in sql:return Cursor([])
            return original(sql,args)
        self.conn.execute=without_columns
        with self.assertRaises(reports.QualityNotReady):reports.entities()

if __name__=='__main__':unittest.main()

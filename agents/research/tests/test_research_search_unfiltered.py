"""Default-library pagination retains exact date/alias semantics and narrow IO."""
import json
from contextlib import contextmanager
from unittest.mock import patch

from tests.test_store import IsolatedPostgresTest
from psycopg.types.json import Jsonb
from rt_agent import research_search as search, store


class UnfilteredResearchSearchTests(IsolatedPostgresTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with store.connection() as conn:
            conn.execute('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata,last_seen_at)
              SELECT 'SYNTHETIC-wide-'||n,'SYNTHETIC-wide-'||n,'SYNTHETIC_wide_library',
                'https://example.org/SYNTHETIC-wide/'||n,'SYNTHETIC wide library paper '||n,
                jsonb_build_object('synthetic',true,'abstract',repeat(md5(n::text),40)), '2026-01-01'::timestamptz
              FROM generate_series(1,12000) n''')
            conn.execute('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,index_date,date_lower_bound,date_upper_bound,
              target_membership,relevance,normalization_status,policy_version,submission_date_status,submission_date_evidence)
              SELECT id,'2024-10-01'::date,'2024-10-01'::date,'2024-10-01'::date,'2024-10-01'::date,
                'out_of_target','undetermined','normalized','SYNTHETIC','verified_v1_history',
                jsonb_build_object('source_url','https://example.org/SYNTHETIC-proof','sha256',md5(id),
                  'source_fragments',(SELECT jsonb_agg(md5(c.id||j)) FROM generate_series(1,40) j))
              FROM research_candidates c''')

            def item(key, seen, *, kind='paper', metadata=None, first=None, lower=None, upper=None,
                     status='verified_v1_history', precision='day', indexed=True, normalization='normalized'):
                cid='SYNTHETIC-fixture-'+key
                conn.execute('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata,last_seen_at)
                  VALUES(%s,%s,%s,%s,%s,%s,%s::timestamptz)''',
                    (cid,cid,kind,'https://example.org/'+cid,'SYNTHETIC '+key,Jsonb(metadata or {'synthetic':True}),seen))
                if indexed:
                    conn.execute('''INSERT INTO paper_index_state(candidate_id,first_submitted_at,index_date,date_lower_bound,date_upper_bound,
                      target_membership,relevance,normalization_status,policy_version,date_precision,date_basis,
                      submission_date_status,submission_date_evidence)
                      VALUES(%s,%s::date,%s::date,%s::date,%s::date,'unknown_date','undetermined',%s,'SYNTHETIC',%s,
                        'SYNTHETIC-source-date',%s,'{"source_url":"https://example.org/SYNTHETIC-proof"}')''',
                        (cid,first,first,lower or first,upper or first,normalization,precision,status))
                return cid

            cls.ids={}
            cls.ids['day']=item('a-day','2026-11-03T10:00:00Z',first='2025-01-10',metadata={'synthetic':True,'authors':[{'name':'SYNTHETIC Author'}]})
            cls.ids['month']=item('b-month','2026-11-03T10:00:00Z',kind='research_output',lower='2026-07-01',upper='2026-07-31',precision='month',status='verified_official_publication_interval')
            cls.ids['boundary']=item('boundary','2026-11-03T09:00:00Z',kind='research_output',lower='2024-11-01',upper='2024-11-30',precision='month',status='verified_official_publication_interval')
            cls.ids['unknown']=item('unknown','2026-11-03T11:00:00Z',metadata={'first_submitted_at':'2025-06-01','synthetic':True},status='unknown_date')
            cls.ids['fallback']=item('fallback','2026-11-03T12:00:00Z',metadata={'first_submitted_at':'2025-07-02','synthetic':True},indexed=False)
            cls.ids['invalid']=item('invalid','2026-11-03T13:00:00Z',metadata={'first_submitted_at':'not-a-date','synthetic':True},indexed=False)
            cls.ids['outside']=item('outside','2026-11-03T14:00:00Z',first='2024-10-01',status='unverified_source_claim')
            cls.ids['review']=item('r-review','2026-11-03T10:00:00Z',first='2025-09-01',status='unverified_source_claim',normalization='pending')
            cls.ids['repository']=item('repository','2026-11-03T16:00:00Z',kind='repository',first='2025-01-10')
            alias=item('resolved-paper-alias','2026-11-03T17:00:00Z',first='2025-01-10')
            conn.execute('''INSERT INTO paper_work_aliases(id,alias_candidate_id,canonical_candidate_id,status,rule_version,evidence)
              VALUES('SYNTHETIC-paper-alias',%s,%s,'resolved','SYNTHETIC','{"synthetic":true}'),
                    ('SYNTHETIC-needs-review',%s,%s,'needs_review','SYNTHETIC','{"synthetic":true}')''',
                (alias,cls.ids['day'],cls.ids['review'],cls.ids['day']))
            repository_alias=item('resolved-repository-alias','2026-11-03T18:00:00Z',kind='repository',first='2025-01-10')
            conn.execute('''INSERT INTO candidate_aliases(id,alias_candidate_id,canonical_candidate_id,repository_id,canonical_url,evidence)
              VALUES('SYNTHETIC-repository-alias',%s,%s,'SYNTHETIC-repo','https://example.org/SYNTHETIC-repo','{"synthetic":true}')''',
                (repository_alias,cls.ids['repository']))
            conn.execute('ANALYZE research_candidates');conn.execute('ANALYZE paper_index_state')

    def library(self, **options):
        return search.search('',kind='research',start_date='2024-11-03',end_date='2026-11-02',**options)

    def test_exact_totals_dates_aliases_kind_and_tied_pagination_are_preserved(self):
        result=self.library(limit=50)
        self.assertEqual(4,result['total'])
        self.assertEqual([self.ids[k] for k in ('fallback','day','month','review')],[r['id'] for r in result['items']])
        self.assertEqual(8,result['date_filter']['matching_all_dates'])
        self.assertEqual(2,result['date_filter']['matching_missing_dates'])
        self.assertEqual(1,result['date_filter']['matching_ambiguous_date_intervals'])
        self.assertEqual(3,result['date_filter']['matching_unverified_date_claims'])
        self.assertEqual([self.ids['day'],self.ids['month']],[r['id'] for r in self.library(limit=2,offset=1)['items']])
        self.assertEqual([],self.library(limit=2,offset=100)['items'])
        self.assertEqual(3,search.search('',kind='paper',start_date='2024-11-03',end_date='2026-11-02')['total'])
        self.assertEqual(5,search.search('',start_date='2024-11-03',end_date='2026-11-02')['total'])

    def test_unknown_index_date_is_authoritative_and_coarse_month_bounds_are_not_invented_days(self):
        result=self.library(include_unknown_dates=True)
        self.assertEqual(7,result['total'])
        by_id={row['id']:row for row in result['items']}
        unknown=by_id[self.ids['unknown']]
        self.assertIsNone(unknown['normalized_first_submitted_at'])
        self.assertIsNone(unknown['normalized_date_lower_bound'])
        self.assertIsNone(unknown['date_interval_within_scope'])
        month=by_id[self.ids['month']]
        self.assertIsNone(month['index_date']);self.assertIsNone(month['normalized_first_submitted_at'])
        self.assertEqual('month',month['date_precision'])
        self.assertEqual(('2026-07-01','2026-07-31'),(month['normalized_date_lower_bound'],month['normalized_date_upper_bound']))
        self.assertFalse(by_id[self.ids['boundary']]['date_interval_within_scope'])
        self.assertEqual('undetermined',by_id[self.ids['day']]['taxonomy_relevance'])
        self.assertEqual([{'name':'SYNTHETIC Author'}],by_id[self.ids['day']]['metadata']['authors'])
        for row in result['items']:
            self.assertEqual(0,row['search_rank']);self.assertEqual([],row['search_match_channels']);self.assertEqual([],row['search_matches'])

    def test_no_date_filters_still_show_all_visible_unknown_and_outside_results(self):
        result=search.search('',kind='research',limit=50)
        self.assertEqual(8,result['total'])
        self.assertEqual(8,result['date_filter']['matching_all_dates'])
        self.assertEqual(self.ids['outside'],result['items'][0]['id'])
        self.assertIn(self.ids['unknown'],{row['id'] for row in result['items']})

    def test_wide_source_evidence_is_hydrated_only_for_the_selected_page(self):
        plans=[];original=store.connection

        class Explain:
            def __init__(self,conn):self.conn=conn
            def execute(self,query,params=()):
                if str(query).startswith('WITH '):
                    plans.extend(self.conn.execute('EXPLAIN (ANALYZE,FORMAT JSON) '+query,params).fetchone()['QUERY PLAN'])
                return self.conn.execute(query,params)

        @contextmanager
        def explained():
            with original() as conn:yield Explain(conn)

        with patch.object(store,'connection',explained):
            result=search.search('',kind='SYNTHETIC_wide_library',limit=50,offset=125)
        self.assertEqual(12000,result['total']);self.assertEqual(50,len(result['items']))
        wide=[]
        def walk(node):
            if node.get('Relation Name')=='paper_index_state' and node.get('Plan Width',0)>500:wide.append(node)
            for child in node.get('Plans',[]):walk(child)
        for plan in plans:walk(plan['Plan'])
        self.assertTrue(wide,'Fixture must actually exercise wide date-evidence hydration')
        self.assertTrue(all(node['Actual Rows']*node['Actual Loops']<=50 for node in wide),json.dumps(wide))

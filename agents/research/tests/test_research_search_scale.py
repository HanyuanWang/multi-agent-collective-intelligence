"""Indexed broad retrieval with large historical metadata and explicit proofs."""
import json
import time
import uuid
from contextlib import contextmanager

from tests.test_store import IsolatedPostgresTest
from psycopg.types.json import Jsonb
from rt_agent import monitor_store as ms, research_search as search, store
from unittest.mock import patch


class ResearchSearchScaleTests(IsolatedPostgresTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Source-shaped historical rows make sequential regexp/JSON scans
        # expensive. All records are explicitly synthetic and schema-local.
        with store.connection() as conn:
            conn.execute('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata)
              SELECT 'synthetic-scale-'||n,'synthetic-scale-'||n,'paper','https://example.org/synthetic-scale/'||n,
                'SYNTHETIC unrelated baseline paper '||n,
                jsonb_build_object('title','SYNTHETIC unrelated baseline paper '||n,
                  'abstract',repeat(md5(n::text),40),'synthetic',true)
              FROM generate_series(1,12000) n''')
            conn.execute('''INSERT INTO candidate_versions(id,candidate_id,version_label,metadata_hash,metadata,source_url)
              SELECT id,id,'v1',md5(id),metadata,canonical_url FROM research_candidates''')
            conn.execute('ANALYZE research_candidates')
            conn.execute('ANALYZE candidate_versions')

    def paper(self, title, **metadata):
        candidate = {'kind': 'paper', 'title': title,
                     'url': 'https://example.org/synthetic-output/' + uuid.uuid4().hex,
                     'metadata': dict(title=title, synthetic=True, **metadata)}
        saved = ms.save_page(self.new_job(), {'candidates': [candidate]})[0]
        return candidate, saved

    def test_broad_text_and_source_alias_channels_both_survive_indexed_search(self):
        token = 'ScaleProject' + uuid.uuid4().hex
        related, related_saved = self.paper('SYNTHETIC external ' + token + ' discussion')
        historical, historical_saved = self.paper('SYNTHETIC new replacement title')
        store.one('''INSERT INTO candidate_versions(id,candidate_id,version_label,metadata_hash,metadata,source_url)
          VALUES(%s,%s,'v0',%s,%s,%s) RETURNING id''',
                  (store.identifier(), historical_saved['candidate_id'], uuid.uuid4().hex,
                   Jsonb({'title': 'SYNTHETIC historical ' + token}), historical['url']))
        proofed, proofed_saved = self.paper('SYNTHETIC source listed output with different title')
        quote = 'SYNTHETIC Source Organization ' + uuid.uuid4().hex
        proof = {'source_url': 'https://synthetic.example.org/research/', 'quote': quote,
                 'source_version': 'SYNTHETIC scale-proof-v1'}
        org = search.register_organization('SYNTHETIC-org:' + uuid.uuid4().hex, quote,
            'https://synthetic.example.org/', [{'name': quote, 'evidence': proof}])
        search.register_paper_reference(org['id'], proofed_saved['candidate_id'],
            dict(proof, quote='SYNTHETIC explicitly names ' + token, target_url=proofed['url']), project_aliases=[token])
        found = search.search(token, 'paper')
        by_id = {row['id']: row for row in found['items']}
        self.assertIn('current_title', by_id[related_saved['candidate_id']]['search_match_channels'])
        self.assertEqual([], by_id[related_saved['candidate_id']]['search_matches'])
        self.assertIn('previous_title', by_id[historical_saved['candidate_id']]['search_match_channels'])
        self.assertIn('source_project_alias', by_id[proofed_saved['candidate_id']]['search_match_channels'])
        self.assertTrue(by_id[proofed_saved['candidate_id']]['search_matches'])

    def test_actual_query_plan_uses_substring_indexes_for_current_and_historical_normalized_titles(self):
        token = 'UncommonSearch' + uuid.uuid4().hex
        candidate, saved = self.paper('SYNTHETIC ' + token[:14] + '-' + token[14:])
        # Both literal and punctuation-free search semantics must remain.
        plans = []
        original_connection = store.connection

        class ExplainSearch:
            def __init__(self, conn):
                self.conn = conn

            def __getattr__(self, name):
                return getattr(self.conn, name)

            def execute(self, query, params=(), **kwargs):
                if str(query).startswith('WITH ') and 'dated_candidates AS MATERIALIZED' in str(query):
                    plans.extend(self.conn.execute('EXPLAIN (ANALYZE,FORMAT JSON) ' + query, params).fetchone()['QUERY PLAN'])
                return self.conn.execute(query, params, **kwargs)

        @contextmanager
        def explain_connection():
            with original_connection() as conn:
                conn.execute("SET LOCAL statement_timeout='4000ms'")
                yield ExplainSearch(conn)

        started = time.monotonic()
        with patch.object(store, 'connection', explain_connection):
            found = search.search(token, 'paper')
        self.assertIn(saved['candidate_id'], {row['id'] for row in found['items']})
        plan = json.dumps(plans)
        self.assertIn('candidate_normalized_title_substring', plan)
        self.assertIn('version_normalized_title_substring', plan)
        print('SYNTHETIC indexed search over 12000 historical metadata rows: %.3fs' % (time.monotonic() - started))


    def test_broad_historical_title_search_reads_large_metadata_once(self):
        plans=[];owned=store.connection
        class Explain:
            def __init__(self,conn):self.conn=conn
            def execute(self,query,params=()):
                if str(query).startswith('WITH ') and 'dated_candidates AS MATERIALIZED' in str(query):
                    plans.extend(self.conn.execute('EXPLAIN (ANALYZE,FORMAT JSON) '+query,params).fetchone()['QUERY PLAN'])
                return self.conn.execute(query,params)
        @contextmanager
        def connection():
            with owned() as conn:yield Explain(conn)
        with patch.object(store,'connection',connection):
            found=search.search('baseline paper',kind='paper',limit=10)
        self.assertEqual(12000,found['total'])
        self.assertEqual(10,len(found['items']))
        version_scans=[]
        def walk(node):
            if node.get('Relation Name')=='candidate_versions':version_scans.append(node)
            for child in node.get('Plans',[]):walk(child)
        for plan in plans:walk(plan['Plan'])
        self.assertEqual(1,len(version_scans),json.dumps(version_scans))
        self.assertEqual(1,version_scans[0]['Actual Loops'])
        self.assertLess(version_scans[0]['Plan Width'],256)

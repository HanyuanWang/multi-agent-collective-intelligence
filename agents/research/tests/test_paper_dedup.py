"""Exact-identity planning and retained synthetic PostgreSQL integrity tests."""
from pathlib import Path
import sys
import unittest
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from test_store import IsolatedPostgresTest
from rt_agent import paper_dedup as p,store


def paper(cid,doi=None,arxiv=None,seen='2025-01-01T00:00:00+00:00'):
    metadata={'authors':['SYNTHETIC Same Name'],'title':'SYNTHETIC identical title'}
    if doi:metadata['doi']=doi
    return {'id':cid,'kind':'paper','candidate_key':'arxiv:'+arxiv if arxiv else 'url:synthetic:'+cid,
            'canonical_url':'https://arxiv.org/abs/'+arxiv if arxiv else 'https://example.org/synthetic/'+cid,
            'metadata':metadata,'first_seen_at':seen}


class PaperDedupPlanTests(unittest.TestCase):
    def test_exact_normalization_never_extracts_from_mixed_citations(self):
        self.assertEqual('10.1234/abc',p.normalize_doi(' DOI: https://doi.org/10.1234/ABC '))
        self.assertEqual('10.1234/abc',p.normalize_doi('http://dx.doi.org/10.1234/ABC'))
        self.assertIsNone(p.normalize_doi('10.1234/one 10.1234/two'))
        self.assertIsNone(p.normalize_doi('10.1234/one;10.1234/two'))
        self.assertIsNone(p.normalize_doi('See DOI 10.1234/one'))
        self.assertIsNone(p.normalize_doi('https://not-doi.org/10.1234/one'))
        self.assertEqual('2501.12345',p.normalize_arxiv('https://arxiv.org/pdf/2501.12345v3.pdf'))
        self.assertEqual('hep-th/9901001',p.normalize_arxiv('oai:arXiv.org:hep-th/9901001v2'))
        self.assertIsNone(p.normalize_arxiv('2024.12345'))

    def test_same_title_and_author_names_never_merge(self):
        result=p.plan_papers([paper('a'),paper('b')],[])
        self.assertFalse(result['aliases'])
        self.assertFalse(result['reviews'])

    def test_all_versions_and_nested_fields_contribute_traceable_claims(self):
        a=paper('a');b=paper('b',arxiv='2501.12345')
        versions=[{'id':'historical-version','candidate_id':'a','source_url':a['canonical_url'],
                   'metadata':{'identifiers':{'DOI':'https://doi.org/10.1234/OLD'}}},
                  {'id':'current-version','candidate_id':'b','source_url':b['canonical_url'],
                   'metadata':{'doi':'10.1234/old'}}]
        result=p.plan_papers([a,b],versions,candidate_ids=['a'])
        self.assertEqual('b',result['aliases'][0]['canonical_candidate_id'])
        proof=next(claim for claim in result['claims'] if claim['version_id']=='historical-version')
        self.assertEqual('metadata.identifiers.DOI',proof['evidence']['locator']['field'])
        self.assertEqual(a['canonical_url'],proof['evidence']['source_url'])

    def test_doi_collision_checks_out_of_batch_distinct_arxiv_ids(self):
        rows=[paper('publisher','10.1234/shared'),paper('a','10.1234/shared','2501.10001'),
              paper('b','10.1234/shared','2501.10002')]
        result=p.plan_papers(rows,[],candidate_ids=['publisher'])
        self.assertFalse(result['aliases'])
        self.assertEqual(1,len(result['reviews']))
        self.assertEqual(['2501.10001','2501.10002'],result['reviews'][0]['arxiv_ids'])

    def test_two_doi_bridge_between_preprints_is_not_partly_merged(self):
        bridge=paper('publisher');bridge['metadata']['dois']=['10.1234/one','10.1234/two']
        rows=[bridge,paper('a','10.1234/one','2501.10001'),paper('b','10.1234/two','2501.10002')]
        result=p.plan_papers(rows,[])
        self.assertFalse(result['aliases'])
        self.assertEqual(1,len(result['reviews']))

    def test_same_arxiv_id_can_merge_without_any_doi(self):
        a=paper('a',arxiv='2501.10001');b=paper('b')
        b['metadata']['arxiv_id']='2501.10001v2'
        result=p.plan_papers([a,b],[])
        self.assertEqual('a',result['aliases'][0]['canonical_candidate_id'])

    def test_existing_unsafe_binding_is_reviewed_without_retarget(self):
        rows=[paper('a','10.1234/right'),paper('b','10.1234/wrong'),paper('c','10.1234/right','2501.10001')]
        prior={'alias_candidate_id':'a','canonical_candidate_id':'b','status':'resolved','evidence':{'old':'retained'}}
        result=p.plan_papers(rows,[],[prior])
        self.assertFalse(result['aliases'])
        self.assertEqual('b',result['demotions'][0]['prior']['canonical_candidate_id'])

    def test_sql_helpers_hide_only_resolved_aliases_and_validate_identifiers(self):
        self.assertIn("pwa.status='resolved'",p.resolved_alias_filter('paper'))
        self.assertIn('paper.id',p.canonical_id_sql('paper'))
        with self.assertRaises(ValueError):p.resolved_alias_filter('c; DROP TABLE papers')


class PaperDedupDatabaseTests(IsolatedPostgresTest):
    sequence=11000

    def candidate(self,doi=None,arxiv=False,seen='2025-01-01T00:00:00+00:00',version_metadata=None):
        cid=uuid.uuid4().hex
        if arxiv:
            type(self).sequence+=1;arxiv='2501.'+str(type(self).sequence)
        row=paper(cid,doi,arxiv,seen)
        with store.connection() as conn:
            conn.execute('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata,first_seen_at)
                VALUES(%s,%s,'paper',%s,'SYNTHETIC identical title',%s,%s)''',
                (cid,row['candidate_key'],row['canonical_url'],Jsonb(row['metadata']),seen))
            version=uuid.uuid4().hex
            conn.execute('''INSERT INTO candidate_versions(id,candidate_id,version_label,metadata_hash,metadata,source_url)
                VALUES(%s,%s,'v1',%s,%s,%s)''',(version,cid,uuid.uuid4().hex,Jsonb(version_metadata or row['metadata']),row['canonical_url']))
        return row

    def doi(self):return '10.1234/synthetic-'+uuid.uuid4().hex

    def resolve(self,ids):
        with store.connection() as conn:return p.resolve_papers(conn,ids)

    def test_exact_doi_alias_is_idempotent_and_preserves_all_original_rows(self):
        doi=self.doi();publisher=self.candidate('https://doi.org/'+doi.upper());arxiv=self.candidate(doi,True)
        before={table:store.one('SELECT count(*) n FROM '+table)['n'] for table in ('research_candidates','candidate_versions')}
        stats=self.resolve([publisher['id']]);again=self.resolve([publisher['id']])
        self.assertEqual(1,stats['aliases_added']);self.assertEqual(0,again['aliases_added'])
        self.assertEqual(0,again['claims_added'])
        alias=store.one('SELECT * FROM paper_work_aliases WHERE alias_candidate_id=%s',(publisher['id'],))
        self.assertEqual(arxiv['id'],alias['canonical_candidate_id'])
        self.assertEqual('resolved',alias['status'])
        self.assertTrue(store.rows('SELECT * FROM paper_identifier_claims WHERE candidate_id=%s',(publisher['id'],)))
        for table,count in before.items():self.assertEqual(count,store.one('SELECT count(*) n FROM '+table)['n'])

    def test_historical_version_identifier_resolves_while_latest_metadata_has_none(self):
        doi=self.doi();publisher=self.candidate(version_metadata={'DOI':doi});arxiv=self.candidate(doi,True)
        self.resolve([publisher['id']])
        alias=store.one('SELECT * FROM paper_work_aliases WHERE alias_candidate_id=%s',(publisher['id'],))
        self.assertEqual(arxiv['id'],alias['canonical_candidate_id'])
        claim=store.one("SELECT * FROM paper_identifier_claims WHERE candidate_id=%s AND identifier_type='doi'",(publisher['id'],))
        self.assertIsNotNone(claim['version_id'])

    def test_safe_root_upgrade_is_flat_and_keeps_prior_mapping_history(self):
        doi=self.doi();old=self.candidate(doi,seen='2024-01-01T00:00:00Z');other=self.candidate(doi)
        self.resolve([old['id']]);arxiv=self.candidate(doi,True)
        stats=self.resolve([arxiv['id']])
        self.assertEqual(1,stats['aliases_retargeted_safe'])
        aliases=store.rows('SELECT * FROM paper_work_aliases WHERE canonical_candidate_id=%s',(arxiv['id'],))
        self.assertEqual({old['id'],other['id']},{row['alias_candidate_id'] for row in aliases})
        events=store.rows('SELECT * FROM paper_work_alias_events WHERE alias_candidate_id=%s',(other['id'],))
        self.assertEqual(2,len(events))
        self.assertTrue(any(event['previous_canonical_candidate_id']==old['id'] for event in events))

    def test_late_doi_collision_demotes_binding_without_losing_records(self):
        doi=self.doi();publisher=self.candidate(doi);first=self.candidate(doi,True)
        self.resolve([publisher['id']]);second=self.candidate(doi,True)
        self.resolve([second['id']])
        alias=store.one('SELECT * FROM paper_work_aliases WHERE alias_candidate_id=%s',(publisher['id'],))
        self.assertEqual(first['id'],alias['canonical_candidate_id']);self.assertEqual('needs_review',alias['status'])
        visible=store.rows('SELECT c.id FROM research_candidates c WHERE c.id=ANY(%s) AND '+p.resolved_alias_filter('c'),
                           ([publisher['id'],first['id'],second['id']],))
        self.assertEqual(3,len(visible))

    def test_database_rejects_alias_chain_or_cycle_when_deferred_constraints_checked(self):
        a,b,c=[self.candidate() for _ in range(3)]
        for last in (a,c):
            with self.subTest(target=last['id']),self.assertRaises(Exception) as caught:
                with store.connection() as conn:
                    for alias,target in [(a['id'],b['id']),(b['id'],last['id'])]:
                        conn.execute('''INSERT INTO paper_work_aliases(id,alias_candidate_id,canonical_candidate_id,status,rule_version,evidence)
                            VALUES(%s,%s,%s,'resolved',%s,'{}')''',(uuid.uuid4().hex,alias,target,p.RULE_VERSION))
                    conn.execute('SET CONSTRAINTS paper_work_alias_integrity IMMEDIATE')
            self.assertIn('flat and acyclic',str(caught.exception))


if __name__=='__main__':unittest.main()

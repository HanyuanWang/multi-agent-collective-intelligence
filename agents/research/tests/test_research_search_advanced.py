"""Flexible searches against retained synthetic PostgreSQL fixtures."""
import sys,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from test_store import IsolatedPostgresTest,synthetic_document,synthetic_extraction
from rt_agent import store,research_search as search,monitor_store as ms

class AdvancedResearchSearchTests(IsolatedPostgresTest):
    def item(self,title,metadata=None,first='2025-04-01',key=None):
        uid=store.identifier();key=key or 'synthetic:'+uid
        return store.one('''INSERT INTO research_candidates(id,candidate_key,kind,canonical_url,title,metadata)
          VALUES(%s,%s,'paper',%s,%s,%s) RETURNING *''',
          (uid,key,'https://example.org/synthetic/'+uid,title,Jsonb(dict(metadata or {},first_submitted_at=first,synthetic=True))))

    def test_nonadjacent_multiword_terms_and_quoted_phrase_have_distinct_semantics(self):
        token='Unique'+uuid.uuid4().hex
        paper=self.item(token+' learning efficient reinforcement with finance')
        self.assertIn(paper['id'],{r['id'] for r in search.search(token+' reinforcement learning finance')['items']})
        self.assertEqual(0,search.search(token+' "reinforcement learning"')['total'])

    def test_author_field_matches_authors_and_excludes_same_name_in_abstract(self):
        token='Author'+uuid.uuid4().hex
        a=self.item('SYNTHETIC actual author',{'authors':[{'name':token+' Jane'}]})
        self.item('SYNTHETIC citation only',{'abstract':token+' Jane'})
        found=search.search(token+' Jane',field='author')
        self.assertEqual([a['id']],[r['id'] for r in found['items']])
        self.assertIn('author_terms',found['items'][0]['search_match_channels'])

    def test_boolean_exclusion_is_not_bypassed_by_normalized_substring_channel(self):
        token='Exclude'+uuid.uuid4().hex
        keep=self.item(token+' finance')
        reject=self.item(token+' harmful')
        self.item(token+'harmful')
        found=search.search(token+' -harmful')
        self.assertEqual([keep['id']],[r['id'] for r in found['items']])
        self.assertEqual([],search.query_expansions('ordinary   spaces'))

    def test_identifier_search_accepts_versioned_arxiv_url_and_doi_without_citation_leak(self):
        a=self.item('SYNTHETIC direct arxiv',key='arxiv:2511.18850')
        self.item('SYNTHETIC citation to 2511.18850',{'abstract':'https://arxiv.org/abs/2511.18850'})
        self.assertEqual([a['id']],[r['id'] for r in search.search('https://arxiv.org/pdf/2511.18850v4.pdf')['items']])
        doi='10.9999/SYNTHETIC-'+uuid.uuid4().hex
        b=self.item('SYNTHETIC exact doi',{'doi':doi})
        self.item('SYNTHETIC DOI citation',{'abstract':doi})
        self.assertEqual([b['id']],[r['id'] for r in search.search('https://doi.org/'+doi)['items']])

    def test_chinese_topic_translation_is_visible_and_does_not_assign_identity(self):
        a=self.item('SYNTHETIC finance research',{'abstract':'A reinforcement learning framework'})
        found=search.search('强化学习')
        self.assertIn(a['id'],{r['id'] for r in found['items']})
        self.assertEqual(['reinforcement learning'],found['search']['query_expansions'])
        self.assertEqual([],found['search']['organization_alias_matches'])

    def test_short_query_uses_terms_without_matching_inside_unrelated_words(self):
        token='Short'+uuid.uuid4().hex
        a=self.item(token+' AI findings');self.item(token+' chair detail')
        found=search.search('AI',field='title')
        self.assertIn(a['id'],{r['id'] for r in found['items']})
        self.assertFalse(any('chair detail' in r['title'] for r in found['items']))

    def test_bare_hase_is_not_phase_and_real_historical_hase_title_stays_searchable(self):
        actual=self.item('SYNTHETIC HASE method')
        unrelated=self.item('SYNTHETIC multiphase and phase transition')
        renamed=self.item('SYNTHETIC later renamed method')
        version=store.identifier();old_title='SYNTHETIC HASE original title'
        store.one('''INSERT INTO candidate_versions(id,candidate_id,version_label,metadata_hash,metadata,source_url)
          VALUES(%s,%s,'v0',%s,%s,%s) RETURNING id''',
          (version,renamed['id'],store.identifier(),Jsonb({'title':old_title,'synthetic':True}),renamed['canonical_url']))
        for query in ('HASE','hase'):
            found=search.search(query)
            by_id={r['id']:r for r in found['items']}
            self.assertIn(actual['id'],by_id);self.assertIn(renamed['id'],by_id)
            self.assertNotIn(unrelated['id'],by_id)
            self.assertIn('previous_title',by_id[renamed['id']]['search_match_channels'])
        self.assertEqual(old_title,store.one('SELECT metadata FROM candidate_versions WHERE id=%s',(version,))['metadata']['title'])

    def test_source_category_and_stable_research_date_sorting_paginate_real_subset(self):
        token='Sort'+uuid.uuid4().hex
        old=self.item(token,{'categories':['cs.AI']},first='2025-01-01')
        new=self.item(token,{'categories':['cs.AI']},first='2026-01-01')
        self.item(token,{'categories':['cs.CL']},first='2026-03-01')
        found=search.search(token,category='cs.AI',sort='newest',limit=1)
        self.assertEqual(2,found['total']);self.assertTrue(found['has_more'])
        self.assertEqual(new['id'],found['items'][0]['id'])
        page=search.search(token,category='cs.AI',sort='newest',limit=1,offset=1)
        self.assertEqual(old['id'],page['items'][0]['id']);self.assertFalse(page['has_more'])
        self.assertEqual(old['id'],search.search(token,category='cs.AI',sort='oldest')['items'][0]['id'])

    def test_stages_require_current_fulltext_and_reviewed_analysis_not_extracts(self):
        token='Stage'+uuid.uuid4().hex
        a=self.item(token+' metadata');b=self.item(token+' analyzed')
        doc=synthetic_document();doc['content_status']='fulltext_acquired'
        ext=synthetic_extraction(doc);ext['analysis_status']='technical_analysis_complete';ext['coverage']={'deep_analysis_complete':True}
        artifact=store.ingest(doc,ext,self.new_job()['id'])
        store.one('UPDATE research_candidates SET artifact_id=%s WHERE id=%s RETURNING id',(artifact['artifact_id'],b['id']))
        self.assertEqual([b['id']],[r['id'] for r in search.search(token,stage='fulltext')['items']])
        self.assertEqual([b['id']],[r['id'] for r in search.search(token,stage='analyzed')['items']])
        self.assertEqual([a['id']],[r['id'] for r in search.search(token,stage='metadata')['items']])
        self.assertEqual(0,search.search(token,stage='code')['total'])

    def test_invalid_filters_reject_sql_fragments(self):
        for kw in ({'field':'metadata::text'},{'sort':'id; DROP'},{'category':"cs.AI' OR true"},{'stage':'claimed_complete'}):
            with self.assertRaises(ValueError):search.search('synthetic',**kw)

    def test_code_stage_does_not_promote_unverified_links_to_implementations(self):
        token='Code'+uuid.uuid4().hex
        rows=[self.item(token+' '+status) for status in ('official','reproduction','unverified')]
        job=self.new_job()
        for row,status in zip(rows,('official_implementation','third_party_reproduction','unverified')):
            store.one('''INSERT INTO paper_code_links(id,paper_key,repository_key,status,signals,evidence,job_id)
              VALUES(%s,%s,%s,%s,'{}','{"synthetic":true}',%s) RETURNING id''',
              (store.identifier(),row['candidate_key'],'github:synthetic-'+row['id'],status,job['id']))
        found=search.search(token,stage='code')
        self.assertEqual({r['id'] for r in rows[:2]},{r['id'] for r in found['items']})
        by_id={r['id']:r for r in found['items']}
        self.assertEqual(['official_implementation'],by_id[rows[0]['id']]['code_link_statuses'])
        self.assertEqual(['third_party_reproduction'],by_id[rows[1]['id']]['code_link_statuses'])


    def test_literal_and_punctuation_folded_titles_keep_exact_ranks_and_history(self):
        token='Cognitive'+uuid.uuid4().hex
        folded=token[:5]+'-'+token[5:]
        current=self.item(token)
        normalized=self.item(folded)
        historical=self.item('SYNTHETIC renamed '+uuid.uuid4().hex)
        for title in (token,folded):
            store.one('''INSERT INTO candidate_versions(id,candidate_id,version_label,metadata_hash,metadata,source_url)
              VALUES(%s,%s,%s,%s,%s,%s) RETURNING id''',
              (store.identifier(),historical['id'],store.identifier(),store.identifier(),
               Jsonb({'title':title,'synthetic':True}),historical['canonical_url']))
        saved_versions=store.rows('SELECT id,metadata FROM candidate_versions WHERE candidate_id=%s ORDER BY id',(historical['id'],))
        found=search.search(token,kind='research',limit=50)
        self.assertEqual(3,found['total'])
        by_id={r['id']:r for r in found['items']}
        self.assertEqual(100,by_id[current['id']]['search_rank'])
        self.assertTrue({'current_title','normalized_title'}.issubset(by_id[current['id']]['search_match_channels']))
        self.assertEqual(75,by_id[normalized['id']]['search_rank'])
        self.assertEqual(['normalized_title'],by_id[normalized['id']]['search_match_channels'])
        self.assertEqual(70,by_id[historical['id']]['search_rank'])
        self.assertEqual(['previous_title'],by_id[historical['id']]['search_match_channels'])
        self.assertEqual(saved_versions,store.rows('SELECT id,metadata FROM candidate_versions WHERE candidate_id=%s ORDER BY id',(historical['id'],)))
        # Field narrowing and date filters retain the same literal/folded set.
        selected=search.search(token,kind='paper',field='title',start_date='2025-01-01',end_date='2025-12-31')
        self.assertEqual(set(by_id),{r['id'] for r in selected['items']})
        self.assertEqual(0,search.search(token,start_date='2026-01-01')['total'])

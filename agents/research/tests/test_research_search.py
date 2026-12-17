"""Evidence retrieval fixtures in a retained synthetic PostgreSQL schema."""
import copy
from pathlib import Path
import sys,uuid
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import monitor_store as ms,normalization,research_search as rs,store
from test_store import IsolatedPostgresTest


class ResearchSearchTests(IsolatedPostgresTest):
    def paper(self,title,first='2025-06-15',version=1,identifier=None,kind='paper',**metadata):
        identifier=identifier or ('2506.'+str(10000+int(uuid.uuid4().hex[:8],16)%89999))
        candidate={'url':'https://arxiv.org/abs/'+identifier+'v'+str(version),'kind':kind,'title':title,
          'metadata':{'title':title,'arxiv_id':identifier+'v'+str(version),'canonical_arxiv_id':identifier,
                      'first_submitted_at':first,'latest_version_at':'2026-10-15','categories':['cs.AI'],
                      'synthetic':True,**metadata}}
        saved=ms.save_page(self.new_job(),{'candidates':[candidate]})[0]
        normalization.save_classification(saved['candidate_id'],saved['version_id'],candidate)
        return saved

    def proof(self,quote,source='https://synthetic.example.org/research/',target=None):
        result={'source_url':source,'quote':quote,'source_version':'SYNTHETIC_fixture_v1',
                'locator':{'section':'SYNTHETIC research listing'}}
        if target:result['target_url']=target
        return result

    def organization(self):
        name='SYNTHETIC Grace Investment Machine '+uuid.uuid4().hex
        quote=name+' operates under the GIM AI and GIM INTELLIGENCE PTE. LTD. names.'
        return rs.register_organization('synthetic-org:'+uuid.uuid4().hex,name,'https://synthetic.example.org/',
             [{'name':alias,'evidence':self.proof(quote)} for alias in (name,'GIM AI','GIM INTELLIGENCE PTE. LTD.')])

    def test_organization_alias_retrieves_explicit_paper_without_changing_metadata(self):
        org=self.organization();paper=self.paper('SYNTHETIC Memory Research '+uuid.uuid4().hex)
        before=store.one('SELECT metadata FROM research_candidates WHERE id=%s',(paper['candidate_id'],))['metadata']
        rs.register_paper_reference(org['id'],paper['candidate_id'],self.proof('SYNTHETIC Memory Research',target=paper['candidate']['url']))
        found=rs.search('GIM AI','paper')
        row=next(item for item in found['items'] if item['id']==paper['candidate_id'])
        self.assertIn('organization_alias',row['search_match_channels'])
        self.assertTrue(row['search_matches'])
        self.assertEqual('source_reported_explicit',row['search_matches'][0]['status'])
        self.assertEqual(before,store.one('SELECT metadata FROM research_candidates WHERE id=%s',(paper['candidate_id'],))['metadata'])

    def test_matching_author_or_title_does_not_create_company_affiliation(self):
        org=self.organization();paper=self.paper('SYNTHETIC external discussion of GIM AI '+uuid.uuid4().hex,authors=[{'name':'GIM Person'}])
        found=rs.search('GIM AI','paper')
        self.assertNotIn(paper['candidate_id'],{item['id'] for item in found['items']})
        self.assertFalse(store.rows('SELECT * FROM research_entity_evidence WHERE entity_id=%s AND candidate_id=%s',(org['id'],paper['candidate_id'])))

    def test_official_listing_rejects_similar_title_wrong_target_or_other_domain(self):
        org=self.organization();paper=self.paper('SYNTHETIC exact target '+uuid.uuid4().hex)
        for proof in (self.proof('SYNTHETIC exact target',target='https://arxiv.org/abs/2506.00001'),
                      self.proof('SYNTHETIC exact target',source='https://other.example.org/',target=paper['candidate']['url'])):
            with self.assertRaises(ValueError):rs.register_paper_reference(org['id'],paper['candidate_id'],proof)

    def test_alias_claim_requires_literal_source_name_and_retrieval_version(self):
        for proof in ({'source_url':'https://synthetic.example.org/','quote':'SYNTHETIC Example'},
                      self.proof('SYNTHETIC entirely different name')):
            with self.assertRaises(ValueError):
                rs.register_organization('synthetic-org:'+uuid.uuid4().hex,'SYNTHETIC Example','https://synthetic.example.org/',
                                         [{'name':'SYNTHETIC Example','evidence':proof}])

    def test_normalized_project_name_and_previous_paper_title_stay_searchable(self):
        token=uuid.uuid4().hex
        old=self.paper('SYNTHETIC XALPHA '+token,version=1)
        self.paper('SYNTHETIC X-Alpha new title '+token,version=3,identifier=old['candidate']['metadata']['canonical_arxiv_id'])
        found=rs.search('XALPHA '+token,'paper')
        row=next(item for item in found['items'] if item['id']==old['candidate_id'])
        self.assertIn('previous_title',row['search_match_channels'])
        self.assertIn('new title',row['title'])
        punctuation=rs.search('XAlpha new title '+token,'paper')
        self.assertIn(old['candidate_id'],{row['id'] for row in punctuation['items']})

    def test_unknown_date_matches_are_disclosed_without_fabricated_target_date(self):
        token='SYNTHETICUnknown'+uuid.uuid4().hex
        paper=self.paper(token,first=None)
        filtered=rs.search(token,'paper',start_date='2024-11-03',end_date='2026-11-02')
        self.assertEqual(0,filtered['total'])
        self.assertEqual(1,filtered['date_filter']['matching_unknown_dates'])
        all_dates=rs.search(token,'paper')
        self.assertEqual(paper['candidate_id'],all_dates['items'][0]['id'])
        included=rs.search(token,'paper',start_date='2024-11-03',end_date='2026-11-02',include_unknown_dates=True)
        self.assertEqual(1,included['total'])
        self.assertIsNone(included['items'][0]['index_date'])

    def test_source_alias_versions_append_and_project_rename_keeps_previous_alias(self):
        org=self.organization();paper=self.paper('SYNTHETIC renamed research '+uuid.uuid4().hex)
        first=self.proof('SYNTHETIC OldProjectName',target=paper['candidate']['url'])
        second=dict(self.proof('SYNTHETIC NewProjectName',target=paper['candidate']['url']),source_version='SYNTHETIC_fixture_v2')
        rs.register_paper_reference(org['id'],paper['candidate_id'],first,project_aliases=['OldProjectName'])
        second_relation=rs.register_paper_reference(org['id'],paper['candidate_id'],second,project_aliases=['NewProjectName'])
        again=rs.register_paper_reference(org['id'],paper['candidate_id'],second,project_aliases=['NewProjectName'])
        self.assertEqual(2,len(again['evidence']['source_observations']))
        self.assertEqual({'OldProjectName','NewProjectName'},set(again['evidence']['project_aliases']))
        self.assertIn(paper['candidate_id'],{r['id'] for r in rs.search('OldProjectName','paper')['items']})
        self.assertEqual(second_relation['id'],again['id'])

    def test_paper_affiliation_requires_same_paper_and_explicit_org_name(self):
        org=self.organization();paper=self.paper('SYNTHETIC affiliation '+uuid.uuid4().hex)
        proof=self.proof(org['name'],source=paper['candidate']['url'])
        relation=rs.register_paper_reference(org['id'],paper['candidate_id'],proof,'paper_affiliation')
        self.assertEqual('paper_affiliation',relation['relation_type'])
        with self.assertRaises(ValueError):
            rs.register_paper_reference(org['id'],paper['candidate_id'],self.proof('SYNTHETIC Same Author',source=paper['candidate']['url']),'paper_affiliation')

    def test_research_preview_is_searchable_as_output_and_not_coerced_to_paper(self):
        org=self.organization();candidate={'url':'https://synthetic.example.org/research/microtsm/','kind':'research_output',
           'title':'SYNTHETIC MicroTSM preview '+uuid.uuid4().hex,'metadata':{'publication_status':'research_preview','synthetic':True}}
        item=ms.save_page(self.new_job(),{'candidates':[candidate]})[0]
        rs.register_paper_reference(org['id'],item['candidate_id'],self.proof('SYNTHETIC MicroTSM preview',target=candidate['url']),project_aliases=['MicroTSM'])
        all_kinds=rs.search('GIM AI')
        self.assertIn(item['candidate_id'],{r['id'] for r in all_kinds['items']})
        self.assertNotIn(item['candidate_id'],{r['id'] for r in rs.search('GIM AI','paper')['items']})

    def test_wildcards_are_literal_and_empty_normalization_does_not_return_all_records(self):
        token='SYNTHETIC%Literal'+uuid.uuid4().hex
        paper=self.paper(token)
        found=rs.search(token,'paper')
        self.assertIn(paper['candidate_id'],{row['id'] for row in found['items']})
        punctuation=rs.search('%%%','paper')
        self.assertEqual(0,punctuation['total'])

    def test_reverse_date_range_is_rejected(self):
        with self.assertRaises(ValueError):rs.search('SYNTHETIC',start_date='2026-11-02',end_date='2024-11-03')

    def month_output(self,month,lower,upper):
        token='SYNTHETICMonth'+uuid.uuid4().hex
        candidate={'url':'https://synthetic.example.org/research/'+token,'kind':'research_output','title':token,
                   'metadata':{'publication_month':month,'date_precision':'month','publication_status':'research_preview','synthetic':True}}
        item=ms.save_page(self.new_job(),{'candidates':[candidate]})[0]
        store.one('''INSERT INTO paper_index_state(candidate_id,target_membership,relevance,normalization_status,
           policy_version,date_precision,date_basis,submission_date_status,date_lower_bound,date_upper_bound)
          VALUES(%s,'unknown_date','matched_ai','normalized','SYNTHETIC','month','official_publication_month',
                 'verified_official_publication_month',%s,%s) RETURNING candidate_id''',(item['candidate_id'],lower,upper))
        return token,item

    def test_month_inside_window_is_retrievable_without_an_invented_first_day(self):
        token,item=self.month_output('2026-07','2026-07-01','2026-07-31')
        found=rs.search(token,'research',start_date='2024-11-03',end_date='2026-11-02')
        self.assertEqual(1,found['total'])
        row=found['items'][0]
        self.assertEqual('research_output',row['kind'])
        self.assertIsNone(row['index_date']);self.assertIsNone(row['normalized_first_submitted_at'])
        self.assertEqual('month',row['date_precision'])
        self.assertEqual('2026-07-01',row['normalized_date_lower_bound'])
        self.assertEqual('2026-07-31',row['normalized_date_upper_bound'])
        self.assertTrue(row['date_interval_within_scope'])
        self.assertEqual(0,found['date_filter']['matching_unknown_dates'])
        self.assertEqual(0,rs.search(token,'paper',start_date='2024-11-03',end_date='2026-11-02')['total'])

    def test_boundary_month_remains_ambiguous_and_is_only_shown_when_requested(self):
        token,item=self.month_output('2024-11','2024-11-01','2024-11-30')
        found=rs.search(token,'research',start_date='2024-11-03',end_date='2026-11-02')
        self.assertEqual(0,found['total'])
        self.assertEqual(1,found['date_filter']['matching_ambiguous_date_intervals'])
        self.assertEqual(1,found['date_filter']['matching_unknown_dates'])
        uncertain=rs.search(token,'research',start_date='2024-11-03',end_date='2026-11-02',include_unknown_dates=True)
        self.assertEqual(1,uncertain['total'])
        self.assertFalse(uncertain['items'][0]['date_interval_within_scope'])
        self.assertIsNone(uncertain['items'][0]['index_date'])

    def test_month_entirely_outside_window_is_not_an_unknown_match(self):
        token,item=self.month_output('2024-10','2024-10-01','2024-10-31')
        found=rs.search(token,'research',start_date='2024-11-03',end_date='2026-11-02',include_unknown_dates=True)
        self.assertEqual(0,found['total'])
        self.assertEqual(0,found['date_filter']['matching_unknown_dates'])

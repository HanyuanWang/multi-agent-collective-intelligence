"""Real SQL/transaction regressions in disposable wi_test_* schemas only."""
import copy,hashlib,json,sys,unittest,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_reference_retrieval as retrieval
import wi_reference_field_review as fields
import wi_research_quality as quality
import wi_verification_policy as policy
from tests import test_research_quality as base


class VerificationPolicyTests(unittest.TestCase):
    def edge(self,host='one.example.test',group='original-one',**patch):
        return {'source_url':'https://'+host+'/disclosure','source_type':'official_financial',
                'access_status':'READ','relation':'SUPPORTS','independence_group':group,**patch}
    def test_two_primary_hosts_and_groups_plus_explicit_reason_required(self):
        one=self.edge();two=self.edge('two.example.test','original-two')
        self.assertTrue(policy.independently_corroborated([one,two],'Independently issued original measurements'))
        for rows,reason in [([one], 'reason'),([one,{**two,'source_type':'secondary_media'}],'reason'),
            ([one,{**two,'access_status':'SEARCH_ONLY'}],'reason'),([one,{**two,'relation':'CONTEXT'}],'reason'),
            ([one,{**two,'independence_group':'same_issuer'}],'reason'),
            ([one,self.edge('www.one.example.test','original-two')],'reason'),([one,two],'')]:
            with self.subTest(rows=rows,reason=reason):self.assertFalse(policy.independently_corroborated(rows,reason))
    def test_api_uses_same_proof_threshold_and_preserves_history(self):
        edges=[{**self.edge(),'case_outcome':'INDEPENDENTLY_CORROBORATED','independence_reason':'separate original studies'}]
        item={'verification_status':'INDEPENDENTLY_CORROBORATED','external_verification':edges}
        self.assertEqual(retrieval._effective_verification(item)['verification_status'],'UNVERIFIED')
        edges.append({**self.edge('two.example.test','original-two'),'case_outcome':'INDEPENDENTLY_CORROBORATED','independence_reason':'separate original studies'})
        self.assertEqual(retrieval._effective_verification(item)['verification_status'],'INDEPENDENTLY_CORROBORATED')
    def test_display_keeps_distinct_supports_before_context(self):
        rows=[{'id':'a'+str(i),**self.edge(relation='CONTEXT')} for i in range(5)]
        rows += [{'id':'z1',**self.edge()},{'id':'z2',**self.edge('two.example.test','original-two')},
                 {'id':'b',**self.edge('one.example.test','original-one')}]
        chosen=policy.display_evidence(rows)
        self.assertEqual(len(chosen),3)
        self.assertTrue(policy.independently_corroborated(chosen,'independent source provenance'))
        self.assertEqual(chosen[0]['relation'],'SUPPORTS')
        self.assertEqual(chosen[1]['relation'],'SUPPORTS')
    def test_nondisclosure_requires_explicit_primary_quote_and_safe_public_key(self):
        value={'disclosure_status':'NOT_DISCLOSED','raw_path':'must-not-leak'}
        self.assertEqual(fields._public_value(value),{'disclosure_status':'NOT_DISCLOSED'})
        self.assertEqual(retrieval._public_review_value(value),{'disclosure_status':'NOT_DISCLOSED'})
        with self.assertRaisesRegex(ValueError,'explicit'):policy.require_explicit_nondisclosure(value,[self.edge(quote='Company announced a financing.')])
        policy.require_explicit_nondisclosure(value,[self.edge(quote='The amount was not disclosed.')])
        with self.assertRaises(ValueError):policy.require_explicit_nondisclosure(value,[self.edge(quote='The amount was not disclosed.',source_type='secondary_media')])


class ReferenceSourcePolicyPGTests(unittest.TestCase):
    setUpClass=classmethod(base.ResearchQualityPGTests.setUpClass.__func__)
    tearDownClass=classmethod(base.ResearchQualityPGTests.tearDownClass.__func__)
    fixture=base.ResearchQualityPGTests.fixture
    packet=base.ResearchQualityPGTests.packet
    write=base.ResearchQualityPGTests.write
    def copy_revision(self,document,*,metadata=False,source_version=None):
        self.assertTrue(db.SCHEMA.startswith('wi_test_'))
        identity=db.uid()
        with db.connection() as c:
            row=c.execute("""INSERT INTO research_documents(id,identity_key,revision,analyzer_version,source_article_id,source_version,source_hash,source_kind,title,url,publisher,author,published_at,record_type,metadata_only,body_complete,industry_relevant,startup_relevant,article_types,domains,topics,technology_routes,analysis,provenance,search_text)
              SELECT %s,identity_key,revision+1,analyzer_version,%s,%s,%s,source_kind,title,url,publisher,author,published_at,%s,%s,%s,industry_relevant,startup_relevant,article_types,domains,topics,technology_routes,analysis,provenance,search_text FROM research_documents WHERE id=%s RETURNING *""",
              (identity,None if metadata else document['source_article_id'],None if metadata else (source_version or document['source_version']),db.uid(),'ARTICLE_LEAD' if metadata else 'ARTICLE',metadata,not metadata,document['id'])).fetchone()
        return row
    def candidates(self,article_id):
        sql,args=retrieval._candidate_sql({}, {'terms':[]},article_id=article_id)
        with db.connection() as c:return c.execute(sql,args).fetchall()
    def quarantine(self,record_type,record_id):
        self.assertTrue(db.SCHEMA.startswith('wi_test_'))
        run,decision=db.uid(),db.uid()
        with db.connection() as c:
            c.execute("INSERT INTO corpus_quality_runs(run_id,rule_version,mode,status) VALUES(%s,'isolated-test','test','completed')",(run,))
            c.execute("INSERT INTO corpus_review_items(decision_id,run_id,record_type,record_id,record_sha256,quality_status,reason_code,reason) VALUES(%s,%s,%s,%s,'synthetic','QUARANTINED','TEST','isolated test')",(decision,run,record_type,record_id))
            c.execute("INSERT INTO corpus_record_state(record_type,record_id,quality_status,decision_id,reason_code,reason) VALUES(%s,%s,'QUARANTINED',%s,'TEST','isolated test')",(record_type,record_id,decision))
    def test_metadata_revision_cannot_hide_current_body_and_article_is_unchanged(self):
        a,d,o=self.fixture();before=db.one('SELECT version,content_hash,document FROM articles WHERE id=%s',(a['id'],))
        self.copy_revision(d,metadata=True)
        rows=self.candidates(a['id']);self.assertEqual([r['id'] for r in rows],[d['id']])
        self.assertEqual(db.one('SELECT version,content_hash,document FROM articles WHERE id=%s',(a['id'],)),before)
    def test_new_quarantined_body_never_falls_back_to_older_body(self):
        a,d,o=self.fixture();newer=self.copy_revision(d);self.quarantine('DOCUMENT',newer['id'])
        self.assertEqual(self.candidates(a['id']),[])
    def test_quarantined_article_and_obsolete_source_versions_stay_hidden(self):
        a,d,o=self.fixture();self.quarantine('ARTICLE',a['id']);self.assertEqual(self.candidates(a['id']),[])
        a,d,o=self.fixture();self.copy_revision(d,metadata=True)
        with db.connection() as c:c.execute('UPDATE articles SET version=version+1 WHERE id=%s',(a['id'],))
        self.assertEqual(self.candidates(a['id']),[])
    def test_invalid_future_source_version_does_not_shadow_valid_current_body(self):
        a,d,o=self.fixture();self.copy_revision(d,source_version=999)
        self.assertEqual([r['id'] for r in self.candidates(a['id'])],[d['id']])
    def second_source(self,edge,host='two.example.test',group='original-two'):
        edge=copy.deepcopy(edge);source=edge['source'];old=source['url'];source['url']='https://'+host+'/'+uuid.uuid4().hex
        raw=json.loads(Path(source['raw_path']).read_text('utf-8'));raw['content']=raw['content'].replace(old,source['url'])
        path=self.out/(uuid.uuid4().hex+'.json');path.write_text(json.dumps(raw,ensure_ascii=False),'utf-8')
        source['raw_path']=str(path);source['raw_sha256']=hashlib.sha256(path.read_bytes()).hexdigest();edge['independence_group']=group
        return edge
    def test_one_primary_group_cannot_import_independent_success(self):
        a,d,o=self.fixture();path,p=self.packet(o,outcome='INDEPENDENTLY_CORROBORATED');p['cases'][0]['comparison']['independence_reason']='There is only one issuer, insufficient'
        self.write(path,p);before=db.one('SELECT count(*) n FROM rq_cases')['n']
        with self.assertRaisesRegex(ValueError,'two distinct'):quality.import_packet(path)
        self.assertEqual(db.one('SELECT count(*) n FROM rq_cases')['n'],before)
    def test_two_original_supports_import_and_survive_context_heavy_api_projection(self):
        a,d,o=self.fixture();path,p=self.packet(o,outcome='INDEPENDENTLY_CORROBORATED');case=p['cases'][0];case['comparison']['independence_reason']='Two independently issued original measurements, no repost lineage'
        edge=case['external_evidence'][0];edge['independence_group']='original-one'
        case['external_evidence'].append(self.second_source(edge))
        for i in range(5):
            context=self.second_source(edge,host='context'+str(i)+'.example.test',group='context'+str(i));context['relation']='CONTEXT';case['external_evidence'].insert(0,context)
        self.write(path,p);quality.import_packet(path);rid=quality.ensure_claim(o['id'])
        with db.connection() as c:edges=retrieval._external(c,rid)
        self.assertEqual(len(edges),3)
        self.assertEqual(retrieval._effective_verification({'verification_status':'INDEPENDENTLY_CORROBORATED','external_verification':edges})['verification_status'],'INDEPENDENTLY_CORROBORATED')
        self.assertEqual(sum(e['relation']=='SUPPORTS' for e in edges),2)


if __name__=='__main__':unittest.main()

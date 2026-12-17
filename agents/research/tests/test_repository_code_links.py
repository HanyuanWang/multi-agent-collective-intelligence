"""Real isolated PostgreSQL tests for either-arrival-order live association."""
import hashlib,sys,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from psycopg.types.json import Jsonb
from rt_agent import extraction,monitor_store as ms,repository_code_links as linker,store
from test_store import IsolatedPostgresTest,synthetic_document


class RepositoryCodeLinkTests(IsolatedPostgresTest):
    def setup_pair(self):
        suffix=uuid.uuid4().hex[:9];self.repo='synthetic/'+suffix;self.url='https://github.com/'+self.repo
        self.paperid='2601.'+str(int(suffix,16))[:5];self.key='arxiv:'+self.paperid
        monitor=ms.register('SYNTHETIC '+suffix,'github_repository',{'url':self.url})
        self.job=store.create_job('continuous',{'provider':'github_repository','monitor_id':monitor['id'],'url':self.url},{'max_items':5,'max_seconds':30})
        commit='a'*40
        self.snap={'repository_id':int(suffix,16),'source_url':self.url,'commit_sha':commit,
          'files':{'README.md':'x','model.py':'y'},'coverage':{'tree_truncated':False},'documents':{
           'README.md':{'text':'SYNTHETIC implementation for https://arxiv.org/abs/'+self.paperid,'locator':{}},
           'model.py':{'text':'class Algorithm:\n    def forward(self, x):\n        return x\n','locator':{}}}}
        self.doc=synthetic_document(self.key)
        self.doc.update(source_url='https://arxiv.org/html/'+self.paperid+'v1',content_status='fulltext_acquired',
          metadata={'arxiv_id':self.paperid+'v1','synthetic':True,'first_submitted_at':'2026-01-01'},
          links=[{'url':self.url,'context':'Our code is available here.','locator':{'section':'Code availability'}}])
    def add_paper(self):
        result=store.ingest(self.doc,extraction.extract(self.doc),self.job['id'])
        ms.connect_artifact(self.doc,result,self.job)
    def link(self):return store.one('SELECT * FROM paper_code_links WHERE paper_key=%s AND repository_key=%s',(self.key,'github-name:'+self.repo))
    def test_paper_then_snapshot_associates_with_fixed_code_content(self):
        self.setup_pair();self.add_paper();self.assertEqual('unverified_repository',self.link()['status'])
        ms.save_snapshot(self.job,'github:'+str(self.snap['repository_id']),self.url,self.snap,[])
        row=self.link();self.assertEqual('official_implementation',row['status'])
        self.assertTrue(any(e.get('signal')=='implementation_file' for e in row['evidence']))
        self.assertGreaterEqual(store.one('SELECT count(*) n FROM paper_code_assessments WHERE link_id=%s',(row['id'],))['n'],2)
    def test_snapshot_then_new_paper_uses_cached_same_repository_evidence(self):
        self.setup_pair();ms.save_snapshot(self.job,'github:'+str(self.snap['repository_id']),self.url,self.snap,[])
        self.add_paper();self.assertEqual('official_implementation',self.link()['status'])
    def test_prompt_status_survives_generic_paper_relink_without_code_upgrade(self):
        self.setup_pair();self.snap['documents']['README.md']['text']+='\nContains prompt templates only.'
        ms.save_snapshot(self.job,'github:'+str(self.snap['repository_id']),self.url,self.snap,[])
        self.add_paper();self.assertEqual('prompt_only_repository',self.link()['status'])
        with store.connection() as conn:
            ms.save_code_assessment(conn,self.key,'github-name:'+self.repo,'unverified_repository',[],[],self.job['id'])
        self.assertEqual('prompt_only_repository',self.link()['status'])
    def test_older_paper_is_not_excluded_by_thousand_newer_artifacts(self):
        self.setup_pair();self.add_paper()
        with store.connection() as conn:
            conn.execute("UPDATE research_artifacts SET updated_at='2024-01-01' WHERE artifact_key=%s",(self.key,))
            for batch in range(2):
                rows=[]
                for number in range(501):
                    token=uuid.uuid4().hex;aid='SYNTHETIC-'+token;vid='SYNTHETIC-V-'+token
                    doc=synthetic_document('SYNTHETIC-decoy:'+token)
                    rows.append((aid,vid,doc))
                for aid,vid,doc in rows:
                    conn.execute("INSERT INTO research_artifacts(id,artifact_key,kind,title,source_url,metadata,current_version) VALUES(%s,%s,'paper','SYNTHETIC decoy','https://example.org/synthetic','{}',%s)",(aid,doc['artifact_key'],vid))
                    conn.execute("INSERT INTO artifact_versions(id,artifact_id,version,raw_sha256,document,extraction,extractor_version) VALUES(%s,%s,'v1','SYNTHETIC',%s,'{}','SYNTHETIC')",(vid,aid,Jsonb(doc)))
        result=linker.assess_repository_document(linker.snapshot_document(self.snap),self.job['id'])
        self.assertTrue(any(row['paper_key']==self.key and row['status']=='official_implementation' for row in result))

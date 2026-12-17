"""Evidence gates and complete-body processing; no paid model/source requests."""
import copy,hashlib,json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import technical_analysis as a,store
from test_store import IsolatedPostgresTest,synthetic_document,synthetic_extraction

class TechnicalAnalysisTests(unittest.TestCase):
    def doc(self):
        return {'content_status':'fulltext_acquired','coverage':{'truncated':False},'sections':[
          {'heading':'Method','text':'method text '+('a'*71)},
          {'heading':'Appendix','text':'LAST appendix with conditions 91.2%'}]}
    def test_every_character_and_late_appendix_is_sent_to_a_chunk(self):
        doc=self.doc();parts=a.chunks(doc,limit=20)
        for i,section in enumerate(doc['sections']):
            pieces=[block for chunk in parts for block in chunk if block['section_index']==i]
            self.assertEqual(section['text'],''.join(b['text'] for b in pieces))
            self.assertEqual(list(range(0,len(section['text']),20)),[b['char_start'] for b in pieces])
    def test_abstract_truncation_or_unreadable_pages_cannot_be_full_analysis(self):
        for doc in [dict(self.doc(),content_status='metadata_only'),dict(self.doc(),coverage={'truncated':True}),
                    dict(self.doc(),coverage={'empty_or_unreadable_pages':[3]})]:
            with self.assertRaises(a.AnalysisError):a.chunks(doc)
    def test_valid_evidence_forces_author_reported_not_reproduced(self):
        blocks=a.chunks(self.doc())[0]
        result=a.validate_findings({'findings':[{'kind':'result','statement':'作者报告91.2%','quote':'91.2%','section_index':1}]},blocks)
        self.assertEqual('author_reported',result['findings'][0]['claim_type']);self.assertFalse(result['findings'][0]['independently_reproduced'])
    def test_quote_from_other_section_or_invented_value_is_rejected(self):
        for index,quote in [(0,'91.2%'),(1,'99.9%')]:
            with self.assertRaises(a.AnalysisError):
                a.validate_findings({'findings':[{'kind':'result','statement':'claim','quote':quote,'section_index':index}]},a.chunks(self.doc())[0])
    def test_semantic_reviewer_must_accept_each_exact_index_without_duplicates(self):
        findings=[{},{}]
        for review in [{'decisions':[{'index':0,'supported':True}]},
          {'decisions':[{'index':0,'supported':True},{'index':0,'supported':True}]},
          {'decisions':[{'index':0,'supported':True},{'index':1,'supported':False}]}]:
            with self.assertRaises(a.AnalysisError):a.validate_review(review,findings)
        a.validate_review({'decisions':[{'index':1,'supported':True},{'index':0,'supported':True}]},findings)
    def test_unconfigured_provider_does_not_claim_or_call_a_model(self):
        with patch.object(a,'config',return_value=None),patch.object(a.history,'task_update') as update,patch.object(a,'call_model') as call:
            a.process({'id':'SYNTHETIC','cursor':{}});call.assert_not_called()
            self.assertEqual('budget_wait',update.call_args.args[1]);self.assertEqual('analysis_provider_not_configured',update.call_args.kwargs['error']['code'])
    def test_endpoint_cannot_embed_credentials_or_redirects(self):
        for url in ['http://remote.example/api','https://user:password@example.com/api','https://example.com/api?key=secret']:
            with patch.object(a,'dotenv_values',return_value={}),patch.dict(os.environ,{'RT_ANALYSIS_URL':url,'RT_ANALYSIS_MODEL':'SYNTHETIC'}):
                with self.assertRaises(a.AnalysisError):a.config()
        self.assertIsNone(a.NoRedirect().redirect_request(None,None,None,None,None,None))

class TechnicalAnalysisPersistenceTests(IsolatedPostgresTest):
    def setup_source(self):
        folder=tempfile.TemporaryDirectory(prefix='SYNTHETIC-review-');self.addCleanup(folder.cleanup)
        raw=b'SYNTHETIC complete source';path=Path(folder.name)/hashlib.sha256(raw).hexdigest();path.write_bytes(raw)
        doc=synthetic_document();doc.update(content_status='fulltext_acquired',raw_path=str(path),raw_sha256=hashlib.sha256(raw).hexdigest())
        job=self.new_job();source=store.ingest(doc,synthetic_extraction(doc),job['id'])
        with store.connection() as conn:task_id=a.enqueue(conn,source['artifact_id'],source['version_id'])
        task=lambda:store.one('SELECT * FROM pipeline_queue WHERE id=%s',(task_id,))
        findings=[{'kind':kind,'statement':'SYNTHETIC faithful interpretation '+kind,
          'section_index':0,'quote':doc['sections'][0]['text']} for kind in sorted(a.REQUIRED)]
        review={'decisions':[{'index':i,'supported':True} for i in range(len(findings))]}
        self.environment_patch=patch.dict(os.environ,{'RT_RAW_DIR':folder.name});self.environment_patch.start();self.addCleanup(self.environment_patch.stop)
        return doc,job,source,task,findings,review
    def test_complete_review_is_versioned_and_original_source_unchanged(self):
        doc,job,source,task,findings,review=self.setup_source()
        original=store.one('SELECT * FROM artifact_versions WHERE id=%s',(source['version_id'],))
        with patch.object(a,'config',return_value={'model':'SYNTHETIC'}),patch.object(a,'call_model',side_effect=[({'findings':findings,'gaps':[]},{'synthetic':True}),(review,{'synthetic':True})]):
            a.process(task());self.assertEqual(1,task()['cursor']['offset'])
            a.process(task())
        self.assertEqual('completed',task()['state'])
        self.assertEqual(original,store.one('SELECT * FROM artifact_versions WHERE id=%s',(source['version_id'],)))
        current=store.one('SELECT v.* FROM research_artifacts a JOIN artifact_versions v ON v.id=a.current_version WHERE a.id=%s',(source['artifact_id'],))
        self.assertNotEqual(source['version_id'],current['id'])
        self.assertEqual(doc,current['document']);self.assertTrue(current['extraction']['coverage']['fulltext_all_chunks_read'])
        self.assertFalse(current['extraction']['analysis_provenance']['independently_reproduced'])
    def test_new_source_version_during_review_is_never_overwritten(self):
        doc,job,source,task,findings,review=self.setup_source()
        with patch.object(a,'config',return_value={'model':'SYNTHETIC'}),patch.object(a,'call_model',side_effect=[({'findings':findings,'gaps':[]},{'synthetic':True}),(review,{'synthetic':True})]):
            a.process(task())
            newer=copy.deepcopy(doc);newer['version']='v2';new=store.ingest(newer,synthetic_extraction(newer),job['id'])
            a.process(task())
        self.assertEqual('completed_with_gaps',task()['state'])
        self.assertEqual(new['version_id'],store.one('SELECT current_version FROM research_artifacts WHERE id=%s',(source['artifact_id'],))['current_version'])
        self.assertTrue(store.one("SELECT id FROM pipeline_queue WHERE identity_key=%s",('semantic:'+new['version_id'],)))

if __name__=='__main__':unittest.main()

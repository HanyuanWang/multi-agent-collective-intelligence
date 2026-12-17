"""Review publication gates with real isolated PostgreSQL; synthetic text only."""
import copy,hashlib,json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from rt_agent import store,history,reviewed_analysis as r
from test_store import IsolatedPostgresTest,synthetic_document,synthetic_extraction

class ReviewedPublicationTests(IsolatedPostgresTest):
 def setup_inputs(self,folder):
  root=Path(folder);raw=root/'raw';raw.mkdir();assets=root/'data/acceptance';assets.mkdir(parents=True)
  document=synthetic_document(text='SYNTHETIC source: The method uses a graph. The controlled benchmark reports 12 points with baseline A.')
  document['sections'][0]['text']+='\n'
  document.update(content_status='fulltext_acquired',coverage={'format':'html','truncated':False})
  body=document['sections'][0]['text'].encode();path=raw/hashlib.sha256(body).hexdigest();path.write_bytes(body);document['raw_path']=str(path);document['raw_sha256']=hashlib.sha256(body).hexdigest()
  job=self.new_job();saved=store.ingest(document,synthetic_extraction(document),job['id'])
  source=store.one('SELECT * FROM artifact_versions WHERE id=%s',(saved['version_id'],))
  draft={'source':{'artifact_id':saved['artifact_id'],'version_id':source['id'],'raw_sha256':source['raw_sha256']},'drafted_by':'SYNTHETIC-drafter','read_coverage':[{'section_index':0,'characters':len(document['sections'][0]['text']),'sha256':hashlib.sha256(body).hexdigest()}],
   'findings':[{'kind':kind,'statement':'SYNTHETIC interpretation '+kind,'section_index':0,'quote':document['sections'][0]['text']} for kind in ('research_problem','method','experiment_design','result')],'experiments':[],
   'relations':[{'relation_type':'benchmark','target':'SYNTHETIC benchmark','finding_index':2}]}
  draft_path=assets/'SYNTHETIC-draft.json';draft_path.write_text(json.dumps(draft),encoding='utf8')
  review={'source':draft['source'],'draft_sha256':hashlib.sha256(draft_path.read_bytes()).hexdigest(),'reviewed_by':'SYNTHETIC-other-reviewer','status':'approved','independently_reproduced':False,
   'decisions':[{'index':i,'supported':True,'reason':'SYNTHETIC evidence supported'} for i in range(4)]}
  review_path=assets/'SYNTHETIC-review.json';review_path.write_text(json.dumps(review),encoding='utf8')
  return source,draft,review,draft_path,review_path,root,raw
 def test_new_analysis_preserves_source_and_has_evidence_bound_relations(self):
  with tempfile.TemporaryDirectory() as folder:
   source,draft,review,dp,rp,root,raw=self.setup_inputs(folder)
   old=copy.deepcopy(source)
   with patch.object(store,'ROOT',root),patch.dict(os.environ,{'RT_DATA_DIR':str(root/'data'),'RT_RAW_DIR':str(raw)}):
    preview=r.ingest(dp,rp);self.assertFalse(preview['apply'])
    result=r.ingest(dp,rp,True);again=r.ingest(dp,rp,True)
   self.assertTrue(again['already_persisted']);self.assertNotEqual(source['id'],result['version_id'])
   self.assertEqual(old,store.one('SELECT * FROM artifact_versions WHERE id=%s',(source['id'],)))
   current=store.one('SELECT * FROM artifact_versions WHERE id=%s',(result['version_id'],))
   self.assertTrue(current['extraction']['coverage']['deep_analysis_complete'])
   self.assertEqual(0,current['extraction']['analysis_provenance']['external_model_calls'])
   link=store.one('SELECT * FROM entity_relations WHERE version_id=%s AND target=%s',(result['version_id'],'SYNTHETIC benchmark'))
   self.assertIsNotNone(link['evidence_id'])
 def test_source_advance_aborts_and_old_data_remains(self):
  with tempfile.TemporaryDirectory() as folder:
   source,draft,review,dp,rp,root,raw=self.setup_inputs(folder)
   newer=synthetic_document(key=source['document']['artifact_key'],version='v2');job=self.new_job();saved=store.ingest(newer,synthetic_extraction(newer),job['id'])
   with patch.object(store,'ROOT',root),patch.dict(os.environ,{'RT_DATA_DIR':str(root/'data'),'RT_RAW_DIR':str(raw)}):
    with self.assertRaisesRegex(ValueError,'Current source advanced'):r.ingest(dp,rp,True)
   self.assertEqual(saved['version_id'],store.one('SELECT current_version FROM research_artifacts WHERE id=%s',(source['artifact_id'],))['current_version'])
 def test_paused_analysis_is_preserved(self):
  with tempfile.TemporaryDirectory() as folder:
   source,draft,review,dp,rp,root,raw=self.setup_inputs(folder)
   with store.connection() as c:
    task=history.enqueue(c,'linking','technical_analysis','SYNTHETIC:'+source['id'],{'artifact_id':source['artifact_id'],'source_version_id':source['id']})
    c.execute("UPDATE pipeline_queue SET state='paused' WHERE id=%s",(task,))
   with patch.object(store,'ROOT',root),patch.dict(os.environ,{'RT_DATA_DIR':str(root/'data'),'RT_RAW_DIR':str(raw)}):
    with self.assertRaisesRegex(ValueError,'paused'):r.ingest(dp,rp,True)
   self.assertEqual('paused',store.one('SELECT state FROM pipeline_queue WHERE id=%s',(task,))['state'])
 def test_missing_coverage_wrong_quote_same_reviewer_or_reproduction_reject(self):
  with tempfile.TemporaryDirectory() as folder:
   source,draft,review,dp,rp,root,raw=self.setup_inputs(folder);sha=review['draft_sha256']
   cases=[]
   d=copy.deepcopy(draft);d['read_coverage']=[];cases.append((d,review))
   d=copy.deepcopy(draft);d['findings'][0]['quote']='INVENTED SOURCE';cases.append((d,review))
   v=copy.deepcopy(review);v['reviewed_by']=draft['drafted_by'];cases.append((draft,v))
   v=copy.deepcopy(review);v['independently_reproduced']=True;cases.append((draft,v))
   v=copy.deepcopy(review);v['draft_sha256']='f'*64;cases.append((draft,v))
   d=copy.deepcopy(draft);d['relations'][0]['relation_type']='official_code';cases.append((d,review))
   with patch.dict(os.environ,{'RT_DATA_DIR':str(root/'data'),'RT_RAW_DIR':str(raw)}):
    for d,v in cases:
     with self.assertRaises((ValueError,r.technical_analysis.AnalysisError)):r.validate(source,d,v,sha)

if __name__=='__main__':unittest.main()

"""Pinned version sourcing, synthetic official-format XML; no provider calls."""
import copy,hashlib,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from test_oai import page,record,response,SCOPE
from rt_agent import acquisition as a,oai
class PinnedRawVersionTests(unittest.TestCase):
 def inputs(self,folder):
  body=page([record()]);path=Path(folder)/hashlib.sha256(body).hexdigest();path.write_bytes(body)
  source=response(body);source['raw_path']=str(path)
  meta=oai.parse_page(body,SCOPE,response=source)['candidates'][0]['metadata']
  return meta,path
 def test_exact_version_reads_body_without_moving_latest_api(self):
  with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'RT_RAW_DIR':folder}):
   meta,path=self.inputs(folder);calls=[]
   def fetch(url,limit):
    calls.append(url);self.assertNotIn('api/query',url)
    body=b'<article class="ltx_document"><h1>SYNTHETIC</h1><h2>Method</h2><p>'+b'synthetic graph method '*25+b'</p></article>'
    return {'body':body,'url':url,'raw_sha256':hashlib.sha256(body).hexdigest(),'raw_path':str(path),'fetched_at':'SYNTHETIC'}
   with patch.object(a,'fetch',side_effect=fetch):
    doc=a._acquire_arxiv({'url':'https://arxiv.org/abs/2511.00001v2','kind':'paper','metadata':meta})
   self.assertEqual('v2',doc['version']);self.assertEqual('fulltext_acquired',doc['content_status']);self.assertEqual(1,len(calls))
 def test_different_record_or_abstract_cannot_borrow_raw_proof(self):
  with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'RT_RAW_DIR':folder}):
   meta,path=self.inputs(folder)
   self.assertTrue(a._selected_official_arxiv_version('2511.00001v2',meta))
   bad=copy.deepcopy(meta);bad['abstract']='UNSUPPORTED DIFFERENT ABSTRACT'
   self.assertFalse(a._selected_official_arxiv_version('2511.00001v2',bad))
   bad=copy.deepcopy(meta);bad['arxiv_id']='2511.99999v2'
   self.assertFalse(a._selected_official_arxiv_version('2511.99999v2',bad))
 def test_corrupt_raw_or_unknown_version_cannot_skip_resolution(self):
  with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'RT_RAW_DIR':folder}):
   meta,path=self.inputs(folder)
   self.assertFalse(a._selected_official_arxiv_version('2511.00001',meta))
   path.write_bytes(b'CORRUPTED')
   self.assertFalse(a._selected_official_arxiv_version('2511.00001v2',meta))
 def test_standard_oai_or_metadata_only_flags_are_not_version_evidence(self):
  with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'RT_RAW_DIR':folder}):
   meta,path=self.inputs(folder)
   for key,value in [('oai_metadata_prefix','arXiv'),('metadata_source','external'),('version_history',[])]:
    bad=copy.deepcopy(meta);bad[key]=value
    self.assertFalse(a._selected_official_arxiv_version('2511.00001v2',bad))
 def test_missing_transport_fields_resolve_only_unique_original_observation(self):
  from rt_agent import store
  with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'RT_RAW_DIR':folder}):
   meta,path=self.inputs(folder);digest=meta['raw_sha256'];meta['raw_path']=None;meta['raw_sha256']=None
   with patch.object(store,'rows',return_value=[{'raw_sha256':digest,'raw_path':str(path),'page_ids':['SYNTHETIC-page']} ]):
    proof=a._selected_official_arxiv_version('2511.00001v2',meta)
    self.assertEqual(['SYNTHETIC-page'],proof['harvest_page_ids']);self.assertIsNone(meta['raw_path'])
   with patch.object(store,'rows',return_value=[{'raw_sha256':digest,'raw_path':str(path),'page_ids':['A']},{'raw_sha256':'f'*64,'raw_path':str(path),'page_ids':['B']}]):
    self.assertFalse(a._selected_official_arxiv_version('2511.00001v2',meta))

if __name__=='__main__':unittest.main()

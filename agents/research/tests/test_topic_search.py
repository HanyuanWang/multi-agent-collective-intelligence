import contextlib,importlib.util,json,os,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from rt_agent import topic_search as ts,topic_index as ti

class TopicSearchContracts(unittest.TestCase):
    def test_dictionary_and_acronym_ambiguity(self):
        self.assertEqual(ts.catalog()['base_subtopic_count'],61)
        for q,tid in [('RSI','rsi'),('recursive self-improvement','rsi'),('具身智能','robotics'),('AIforScience','science')]:
            self.assertEqual(ts.resolve_query(q)['topic_id'],tid)
        self.assertIsNone(ts.resolve_query('relative strength index')['topic_id'])
        self.assertNotIn('rsi',ts.classify('We study RSI and relative strength index in financial markets')[0])
        self.assertIn('rsi',ts.classify('Recursive self-improvement in autonomous agents')[0])
        self.assertTrue(ts.resolve_query('RSI')['ambiguity_note'])

    def test_coarse_dates_citation_unknown_and_unverified_code(self):
        row=dict(id='p',kind='paper',title='Protein language model',canonical_url='https://example.org/p',metadata={'publication_date':'2024-02','date_precision':'month','code_url':'https://github.com/example/repo'})
        record=ti.normalize_record(row,'2026-11-08');payload=json.loads(record[14])
        self.assertEqual((payload['publish_date'],record[8],record[9]),('2024-02','2024-02-01','2024-02-29'))
        self.assertIsNone(payload['citation_count']);self.assertIsNone(payload['code_url'])
        self.assertEqual(payload['reported_code_url'],'https://github.com/example/repo')
        clause,args=ts._filters('2024-02-15','2024-02-20',None,0,None,None,None,False)
        self.assertIn('date_lower>=?',clause);self.assertIn('date_upper<=?',clause)
        with self.assertRaises(ValueError):ts._filters(None,None,None,0,None,None,'analyzed',False)
        link=dict(status='official_implementation',repository_key='github-name:owner/repo',evidence=[dict(signal='arxiv_identifier',source_url='https://github.com/owner/repo/README.md',quote='arxiv:2401.12345')])
        self.assertIsNone(ts.verified_code_link(link),'README-only links must remain unverified')
        link['evidence'].append(dict(signal='implementation_file',source_url='https://github.com/owner/repo/model.py',quote='class Model:'))
        self.assertEqual(ts.verified_code_link(link)['code_url'],'https://github.com/owner/repo')
        self.assertIsNone(ts.verified_code_link(dict(link,status='unverified')))

    def test_transitive_doi_arxiv_dedup_and_literal_title_boundaries(self):
        with tempfile.TemporaryDirectory() as temp:
            conn=sqlite3.connect(Path(temp)/'papers.sqlite');ti._schema(conn)
            rows=[dict(id='a',title='Recursive self-improvement',kind='paper',metadata={'doi':'https://doi.org/10.1234/ABC','arxiv_id':'2401.12345v2'}),dict(id='b',title='New publisher title',kind='paper',metadata={'doi':'10.1234/abc'}),dict(id='c',title='Earlier title',kind='paper',metadata={'arxiv_id':'2401.12345'})]
            ti._save_records(conn,rows,'2026-11-08');conn.commit()
            self.assertEqual(ti._deduplicate(conn),1)
            self.assertEqual(conn.execute('SELECT count(distinct canonical_id) FROM papers').fetchone()[0],1)
            conn.close();ti.finalize_snapshot(Path(temp),external=False)
        self.assertNotIn('agents.general',ts.classify('A new reagent for testing')[1])

    def test_full_hybrid_filters_cache_and_related_without_network(self):
        ts.load_dependencies()
        import numpy as np,joblib
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.decomposition import TruncatedSVD
        from sklearn.preprocessing import normalize
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{'RT_TOPIC_INDEX_DIR':temp}):
            directory=Path(temp)/'fixture';directory.mkdir();conn=sqlite3.connect(directory/'papers.sqlite');ti._schema(conn)
            texts=[('a','Recursive self-improvement','self evolving autonomous agents recursive intelligence'),('b','Robot manipulation learning','robotics embodied policies visual control learning'),('c','Molecular generative model','protein drug discovery molecular scientific chemistry'),('d','Self-improving agents','autonomous agents improvement recursive intelligence'),('e','Relative strength index','stock market finance RSI trading')]
            rows=[dict(id=i,title=t,kind='paper',canonical_url='https://example.org/'+i,metadata={'abstract':a,'publication_date':'2024-02-01','citation_count':7 if i=='a' else None}) for i,t,a in texts]
            ti._save_records(conn,rows,'2026-11-08');conn.commit();ti._deduplicate(conn);conn.close();ti.finalize_snapshot(directory,external=False)
            tfidf=TfidfVectorizer();matrix=tfidf.fit_transform(ti.Corpus(directory/'papers.sqlite'));svd=TruncatedSVD(n_components=4,random_state=42).fit(matrix)
            joblib.dump({'tfidf':tfidf,'svd':svd},directory/'model.joblib');np.save(directory/'vectors.npy',normalize(svd.transform(matrix)).astype(np.float32));np.save(directory/'rowids.npy',np.arange(1,6))
            (Path(temp)/'current.json').write_text(json.dumps({'generation':'fixture','source_watermark':'2026-01-01T00:00:00Z','created_at':'2026-01-01T00:00:00Z'}))
            ts._engine.cache_clear();ts._RESULTS.clear();ts._query_vector.cache_clear()
            result=ts.search('RSI');self.assertEqual(result['items'][0]['candidate_id'],'a');self.assertNotIn('e',[r['candidate_id'] for r in result['items']])
            self.assertTrue(ts.search('RSI')['metrics']['result_cache_hit'])
            self.assertEqual(ts.search('RSI',min_citations=1)['total'],1)
            refined=ts.search('autonomous',topic_id='rsi')
            self.assertTrue(refined['query_refines_topic'])
            self.assertEqual(refined['metrics']['topic_candidates'],0,'Refinement must not re-add every topic label')
            self.assertTrue(all('rsi' in item['topics'] for item in refined['items']))
            self.assertNotEqual(ts._query_vector('fixture','autonomous').tolist(),ts._query_vector('fixture','molecular chemistry').tolist())
            self.assertEqual(ts.search('',start_date='2025-01-01')['total'],0)
            self.assertNotIn('a',[i['candidate_id'] for i in ts.similar('a')['items']])
            # A word absent from literal titles is still represented by vectors.
            semantic=ts.search('autonomous intelligence');self.assertTrue(any('latent_semantic' in i['match_channels'] for i in semantic['items']))
            ts._engine.cache_clear();ts._RESULTS.clear();ts._query_vector.cache_clear()
            changed=[dict(rows[0],metadata=dict(rows[0]['metadata'],abstract='recursive self improvement new agents innovation')),dict(id='f',kind='paper',title='Embodied robotics learning',metadata={'abstract':'robot control policies embodied action'})]
            scans=[]
            class FakeCursor:
                def __init__(self):self.done=False
                def __enter__(self):return self
                def __exit__(self,*args):pass
                def execute(self,*args):return self
                def fetchmany(self,*args):
                    if self.done:return []
                    self.done=True;return changed
            class FakePG:
                query=''
                def execute(self,query,*args):self.query=query;return self
                def fetchone(self):return {'relation':None} if 'to_regclass' in self.query else {'changed':True}
                def fetchall(self):return []
                def cursor(self,*args,**kwargs):
                    if kwargs.get('name')=='topic_version_preflight':
                        class Versions(FakeCursor):
                            def __iter__(self):return iter([dict(id='f',current_metadata_version=None)])
                        return Versions()
                    scans.append(1);return FakeCursor()
            from rt_agent import store
            with patch.object(store,'connection',lambda:contextlib.nullcontext(FakePG())):
                stopped=ti.build(mode='incremental',stop_after_scan=True)
                self.assertEqual(stopped['phase'],'deduplicate')
                with contextlib.closing(sqlite3.connect(Path(temp)/stopped['generation']/'papers.sqlite')) as checkpoint:
                    self.assertEqual(checkpoint.execute('SELECT count(*) FROM papers').fetchone()[0],6)
                    self.assertEqual(json.loads(checkpoint.execute("SELECT value FROM checkpoint WHERE key='last_id'").fetchone()[0]),'f')
                manifest=ti.build(mode='incremental')
            self.assertEqual(len(scans),1,'Resume must use its persisted scan checkpoint without re-reading paper metadata')
            self.assertEqual(manifest['indexed_documents'],6)
            self.assertEqual(manifest['metrics']['embedded_changed_documents'],2)
            self.assertEqual(manifest['metrics']['reused_document_embeddings'],4)
            rebuilt=np.load(Path(temp)/manifest['generation']/'vectors.npy')
            original=np.load(directory/'vectors.npy')
            np.testing.assert_array_equal(rebuilt[1:5],original[1:5])

    def test_derivative_retention_preserves_first_current_prior_active_and_foreign(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);names=['20260101T000000-aaaaaa','20260102T000000-bbbbbb','20260103T000000-cccccc','20260104T000000-dddddd','20260105T000000-eeeeee','20260106T000000-ffffff']
            for name in names:
                directory=root/name;directory.mkdir();(directory/'manifest.json').write_text(json.dumps(dict(generation=name,source_read_only=True,engine_version=ts.VERSION)))
            (root/'first-generation.json').write_text(json.dumps({'generation':names[0]}));(root/'job.json').write_text(json.dumps({'generation':names[4]}));(root/names[5]/'user-notes.txt').write_text('preserve')
            removed=ti.prune_generations(root,names[3],names[2])
            self.assertEqual(removed,[names[1]])
            self.assertTrue(all((root/n).exists() for n in [names[0],names[2],names[3],names[4],names[5]]))

if __name__=='__main__':unittest.main()

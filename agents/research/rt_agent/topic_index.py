"""Resumable local-only index jobs. Source tables are strictly read-only.

One streaming metadata scan lands a reusable SQLite snapshot. Training never
fetches source papers again. A generation becomes visible only after vectors,
model and FTS pass consistency checks; previous generations remain intact.
"""
from __future__ import annotations
import calendar,contextlib,hashlib,json,os,re,shutil,sqlite3,time,uuid
from datetime import date,datetime,timezone
from pathlib import Path
from . import topic_search as search

def now():return datetime.now(timezone.utc).isoformat()

def atomic_json(path,value):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),'utf-8');os.replace(tmp,path)

class IndexSpaceError(RuntimeError):pass

CODE_OBSERVATIONS_SQL="SELECT COALESCE(pwa.canonical_candidate_id,ca.canonical_candidate_id,c.id) AS candidate_id,l.repository_key,l.status,l.evidence,l.signals FROM paper_code_links l JOIN research_candidates c ON c.candidate_key=l.paper_key LEFT JOIN paper_work_aliases pwa ON pwa.alias_candidate_id=c.id AND pwa.status='resolved' LEFT JOIN candidate_aliases ca ON ca.alias_candidate_id=c.id AND ca.status='resolved' WHERE l.status IN ('official_implementation','third_party_reproduction') ORDER BY l.id"

def prune_generations(root,current,prior=None):
    """Only discard this module's reproducible completed derivative indexes.

    Preserve current, previous and the first accepted generation. Any unknown
    file, foreign manifest or redirected directory prevents deletion entirely.
    Source data, evidence, backups and unfinished jobs are outside this scope.
    """
    root=Path(root).resolve();first=search._read_json(root/'first-generation.json',{})
    if not first:
        first={'generation':prior or current};atomic_json(root/'first-generation.json',first)
    keep={current,prior,first.get('generation'),search._read_json(root/'job.json',{}).get('generation')};removed=[]
    allowed={'papers.sqlite','papers.sqlite-wal','papers.sqlite-shm','model.joblib','tfidf.npz','tfidf.joblib','vectors.npy','rowids.npy','changed_rowids.npy','manifest.json'}
    for directory in root.iterdir():
        if directory.name in keep or not re.fullmatch(r'\d{8}T\d{6}-[a-f0-9]{6}',directory.name):continue
        if not directory.is_dir() or directory.is_symlink() or directory.resolve().parent!=root:continue
        manifest=search._read_json(directory/'manifest.json',{})
        if manifest.get('generation')!=directory.name or manifest.get('source_read_only') is not True or not manifest.get('engine_version','').startswith('topic-hybrid-'):continue
        files=list(directory.iterdir())
        if any(f.name not in allowed or not f.is_file() or f.is_symlink() or f.resolve().parent!=directory.resolve() for f in files):continue
        for file in files:file.unlink()
        directory.rmdir();removed.append(directory.name)
    return removed

@contextlib.contextmanager
def _job_lock(root):
    lock=open(root/'builder.lock','a+b')
    lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
    try:
        if os.name=='nt':
            import msvcrt
            try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise RuntimeError('A topic index builder is already running') from None
        else:
            import fcntl
            fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:lock.close()

def _schema(conn):
    conn.executescript('''
      PRAGMA journal_mode=WAL;
      CREATE TABLE IF NOT EXISTS papers(candidate_id TEXT UNIQUE NOT NULL,title TEXT,abstract TEXT,keywords TEXT,
        kind TEXT,categories TEXT,topics TEXT,subtopics TEXT,date_lower TEXT,date_upper TEXT,citation_count INTEGER,
        doi TEXT,arxiv_id TEXT,canonical_id TEXT,payload TEXT,content_hash TEXT,source_updated TEXT);
      CREATE VIRTUAL TABLE IF NOT EXISTS papers_fts USING fts5(title,abstract,keywords,content='papers',content_rowid='rowid',tokenize='porter unicode61');
      CREATE TRIGGER IF NOT EXISTS papers_ai AFTER INSERT ON papers BEGIN INSERT INTO papers_fts(rowid,title,abstract,keywords) VALUES(new.rowid,new.title,new.abstract,new.keywords);END;
      CREATE TRIGGER IF NOT EXISTS papers_ad AFTER DELETE ON papers BEGIN INSERT INTO papers_fts(papers_fts,rowid,title,abstract,keywords) VALUES('delete',old.rowid,old.title,old.abstract,old.keywords);END;
      CREATE TRIGGER IF NOT EXISTS papers_au AFTER UPDATE OF title,abstract,keywords ON papers BEGIN
        INSERT INTO papers_fts(papers_fts,rowid,title,abstract,keywords) VALUES('delete',old.rowid,old.title,old.abstract,old.keywords);
        INSERT INTO papers_fts(rowid,title,abstract,keywords) VALUES(new.rowid,new.title,new.abstract,new.keywords);END;
      CREATE TABLE IF NOT EXISTS checkpoint(key TEXT PRIMARY KEY,value TEXT);
      CREATE INDEX IF NOT EXISTS papers_dates ON papers(date_lower,date_upper);
      CREATE INDEX IF NOT EXISTS papers_citations ON papers(citation_count);
      CREATE INDEX IF NOT EXISTS papers_doi ON papers(doi);
      CREATE INDEX IF NOT EXISTS papers_arxiv ON papers(arxiv_id);
    ''')

def _strings(value):
    if isinstance(value,str):return [value]
    if isinstance(value,list):return [str(v.get('name') or v.get('term') or v.get('label') or '') if isinstance(v,dict) else str(v) for v in value]
    return []

def _normal_doi(value):
    value=re.sub(r'^(https?://(?:dx\.)?doi\.org/|doi:\s*)','',str(value or '').strip(),flags=re.I).lower()
    return value.rstrip(' .') if re.match(r'^10\.\d{4,9}/\S+$',value) else None

def _normal_arxiv(value):
    m=re.search(r'(?:arxiv:|arxiv\.org/(?:abs|pdf)/)?((?:\d{4}\.\d{4,5}|[a-z-]+/\d{7}))(?:v\d+)?(?:\.pdf)?$',str(value or '').strip(),re.I)
    return m.group(1).lower() if m else None

def normalize_record(row,indexed_at):
    meta=row.get('metadata') or {}; title=row.get('title') or meta.get('title') or ''
    abstract=meta.get('abstract') or meta.get('summary') or ''
    if not isinstance(abstract,str):abstract=''
    keywords=' '.join(_strings(meta.get('keywords')))
    text=title+'\n'+abstract+'\n'+keywords
    topic_ids,subtopics,evidence=search.classify(text)
    doi=_normal_doi(meta.get('doi') or meta.get('DOI'))
    arxiv=_normal_arxiv(meta.get('arxiv_id') or meta.get('canonical_arxiv_id') or row.get('candidate_key')) or _normal_arxiv(row.get('canonical_url'))
    citation=meta.get('citation_count',meta.get('cited_by_count'))
    try:citation=int(citation) if citation is not None and not isinstance(citation,bool) else None
    except (ValueError,TypeError):citation=None
    if citation is not None and citation<0:citation=None
    lower=str(row['date_lower_bound']) if row.get('date_lower_bound') else None
    upper=str(row['date_upper_bound']) if row.get('date_upper_bound') else None
    precision=row.get('date_precision')
    exact=row.get('index_date') or row.get('first_submitted_at')
    if not lower and exact:lower=upper=str(exact);precision='day'
    if not lower and 'candidate_id' not in row:
        # Newly discovered official records can precede normalization. Never
        # revive an invalidated normalized date or infer submission from created.
        raw=(meta.get('first_submitted_at') or meta.get('first_submission_date')) if arxiv else meta.get('publication_date')
        raw=str(raw or '')
        precision=meta.get('publication_date_precision') or meta.get('date_precision') or ('day' if len(raw)>=10 else 'month' if len(raw)==7 else 'year' if len(raw)==4 else None)
        try:
            if precision=='day':lower=upper=date.fromisoformat(raw[:10]).isoformat()
            elif precision=='month':
                y,m=map(int,raw[:7].split('-'));lower=date(y,m,1).isoformat();upper=date(y,m,calendar.monthrange(y,m)[1]).isoformat()
            elif precision=='year':y=int(raw[:4]);lower=date(y,1,1).isoformat();upper=date(y,12,31).isoformat()
        except (ValueError,TypeError):lower=upper=None;precision=None
    publish=lower if precision=='day' else lower[:7] if lower and precision=='month' else lower[:4] if lower and precision=='year' else None
    authors=_strings(meta.get('authors'));institutions=_strings(meta.get('institutions') or meta.get('affiliations'))
    code=meta.get('code_url') or meta.get('repository_url') or meta.get('github_url')
    if not isinstance(code,str) or not code.startswith(('https://','http://')):code=None
    venue=meta.get('venue') or meta.get('journal') or meta.get('journal_ref') or meta.get('conference')
    categories=_strings(meta.get('categories'))
    payload=dict(id=row['id'],paper_id=row['id'],candidate_id=row['id'],candidate_key=row.get('candidate_key'),kind=row.get('kind','paper'),title=title,abstract=abstract,authors=authors,institutions=institutions,
                 publish_date=publish,date_precision=precision,date_lower_bound=lower,date_upper_bound=upper,date_basis=row.get('date_basis'),submission_date_status=row.get('submission_date_status'),
                 venue=venue,arxiv_id=arxiv,doi=doi,source_url=row.get('canonical_url'),canonical_url=row.get('canonical_url'),code_url=None,reported_code_url=code,code_status='source_reported_unverified' if code else 'unknown',abstract_source='source_metadata',
                 topics=topic_ids,subtopics=subtopics,topic_evidence=evidence,categories=categories,citation_count=citation,citation_status='source_reported' if citation is not None else 'unknown',
                 indexed_at=indexed_at,metadata_version_id=row.get('current_metadata_version'),index_rule_version=search.VERSION,dictionary_version=search.catalog()['version'],
                 fulltext_available=None,technical_analysis_complete=None,claim_boundary='Metadata retrieval only; no full-paper reading or code verification implied.')
    digest=hashlib.sha256(text.encode()).hexdigest();payload['embedding_content_sha256']=digest
    return (row['id'],title,abstract,keywords,row.get('kind','paper'),json.dumps(categories),json.dumps(topic_ids),json.dumps(subtopics),lower,upper,citation,doi,arxiv,row['id'],json.dumps(payload,ensure_ascii=False,default=str),digest,str(row.get('last_seen_at') or ''))

def _save_records(conn,rows,indexed_at):
    columns='candidate_id,title,abstract,keywords,kind,categories,topics,subtopics,date_lower,date_upper,citation_count,doi,arxiv_id,canonical_id,payload,content_hash,source_updated'
    values=[normalize_record(r,indexed_at) for r in rows]
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='index_meta'").fetchone():conn.execute("DELETE FROM index_meta WHERE key='facets_version'")
    conn.executemany('INSERT INTO papers('+columns+') VALUES('+','.join('?' for _ in columns.split(','))+') ON CONFLICT(candidate_id) DO UPDATE SET '+','.join(c+'=excluded.'+c for c in columns.split(',')[1:]),values)

def _deduplicate(conn):
    parents={};identifiers={}
    def find(x):
        parents.setdefault(x,x)
        while parents[x]!=x:parents[x]=parents[parents[x]];x=parents[x]
        return x
    def union(a,b):
        a,b=find(a),find(b)
        if a!=b:parents[max(a,b)]=min(a,b)
    for rid,cid,doi,arxiv in conn.execute('SELECT rowid,candidate_id,doi,arxiv_id FROM papers'):
        find(cid)
        for key in [('doi',doi),('arxiv',arxiv)]:
            if key[1]:
                if key in identifiers:union(cid,identifiers[key])
                else:identifiers[key]=cid
    conn.executemany('UPDATE papers SET canonical_id=? WHERE candidate_id=?',[(find(cid),cid) for cid in parents]);conn.commit()
    return len(set(find(cid) for cid in parents))

def _read_overlays(since):
    from . import store
    result=dict(states=[],observations=[],code_rows=[],errors=[],checked_at=now())
    queries=[('states','SELECT candidate_id,index_date,first_submitted_at,date_lower_bound,date_upper_bound,date_precision,date_basis,submission_date_status FROM paper_index_state WHERE normalized_at>%s::timestamptz',(since,)),
             ('observations',"SELECT DISTINCT ON(candidate_id) candidate_id,source_url,checked_at,provider,metadata->'citation_count' AS citation_count FROM topic_external_observations WHERE metadata->'citation_count' IS NOT NULL AND metadata->'citation_count'<>'null'::jsonb ORDER BY candidate_id,checked_at DESC",()),('code_rows',CODE_OBSERVATIONS_SQL,())]
    try:
        with store.connection() as pg:
            pg.execute('SET TRANSACTION READ ONLY');pg.execute("SET LOCAL statement_timeout='10s'");pg.execute("SET LOCAL lock_timeout='3s'")
            for key,sql,args in queries:
                try:
                    # Savepoints let an unavailable optional source fail without
                    # aborting the independent observations from the other ones.
                    with pg.transaction():result[key]=pg.execute(sql,args).fetchall()
                except Exception as exc:result['errors'].append(dict(source=key,error_type=type(exc).__name__))
    except Exception as exc:result['errors'].append(dict(source='connection',error_type=type(exc).__name__))
    return result

def refresh_rank_metadata(conn):
    """Rebuild the small derivative used for filtering/ranking from a covering index."""
    conn.execute('CREATE TABLE IF NOT EXISTS paper_rank_meta(rowid INTEGER PRIMARY KEY,canonical_id TEXT,date_lower TEXT,date_upper TEXT,citation_count INTEGER,source_updated TEXT,kind TEXT)')
    conn.execute('DELETE FROM paper_rank_meta')
    conn.execute('INSERT INTO paper_rank_meta SELECT rowid,canonical_id,date_lower,date_upper,citation_count,source_updated,kind FROM papers INDEXED BY papers_rank_cover_v2')
    conn.execute('CREATE INDEX IF NOT EXISTS rank_meta_dates ON paper_rank_meta(date_lower,date_upper)')
    conn.execute('CREATE INDEX IF NOT EXISTS rank_meta_citations ON paper_rank_meta(citation_count)')

def finalize_snapshot(directory,external=True):
    """Read optional overlays before taking any local write lock."""
    since=search._read_json(search.index_root()/'job.json',{}).get('watermark','1970-01-01T00:00:00Z')
    overlays=_read_overlays(since) if external else dict(states=[],observations=[],code_rows=[],errors=[],checked_at=None)
    with contextlib.closing(sqlite3.connect(Path(directory)/'papers.sqlite',timeout=60)) as conn:
        conn.execute('CREATE INDEX IF NOT EXISTS papers_rank_cover_v2 ON papers(canonical_id,date_lower,citation_count,source_updated,date_upper,kind)')
        conn.execute('CREATE TABLE IF NOT EXISTS topic_labels(label TEXT,paper_rowid INTEGER,PRIMARY KEY(label,paper_rowid)) WITHOUT ROWID')
        conn.execute('CREATE TABLE IF NOT EXISTS paper_versions(candidate_id TEXT PRIMARY KEY,version_id TEXT) WITHOUT ROWID')
        conn.execute('CREATE TABLE IF NOT EXISTS index_meta(key TEXT PRIMARY KEY,value TEXT) WITHOUT ROWID')
        # A facet marker avoids rewriting the 2 GB snapshot during validation
        # retries. Ingestion invalidates the marker when records actually change.
        if not conn.execute("SELECT 1 FROM index_meta WHERE key='facets_version' AND value='2'").fetchone():
            conn.execute("INSERT OR REPLACE INTO paper_versions SELECT candidate_id,json_extract(payload,'$.metadata_version_id') FROM papers")
            conn.execute('DELETE FROM topic_labels')
            conn.execute('INSERT OR IGNORE INTO topic_labels SELECT j.value,p.rowid FROM papers p,json_each(p.topics) j')
            conn.execute('INSERT OR IGNORE INTO topic_labels SELECT j.value,p.rowid FROM papers p,json_each(p.subtopics) j')
            conn.execute("INSERT OR IGNORE INTO topic_labels SELECT 'category:'||j.value,p.rowid FROM papers p,json_each(p.categories) j")
            conn.execute("UPDATE papers SET payload=json_set(payload,'$.reported_code_url',COALESCE(json_extract(payload,'$.reported_code_url'),json_extract(payload,'$.code_url')),'$.code_url',NULL,'$.abstract_source','source_metadata') WHERE json_extract(payload,'$.abstract_source') IS NULL")
            conn.execute("INSERT OR REPLACE INTO index_meta VALUES('facets_version','2')")
        for state in overlays['states']:
            lower=state.get('date_lower_bound') or state.get('index_date') or state.get('first_submitted_at');upper=state.get('date_upper_bound') or state.get('index_date') or state.get('first_submitted_at')
            lower=str(lower) if lower else None;upper=str(upper) if upper else None;precision=state.get('date_precision')
            publish=lower if precision=='day' else lower[:7] if lower and precision=='month' else lower[:4] if lower and precision=='year' else None
            conn.execute("UPDATE papers SET date_lower=?,date_upper=?,payload=json_set(payload,'$.publish_date',?,'$.date_lower_bound',?,'$.date_upper_bound',?,'$.date_precision',?,'$.date_basis',?,'$.submission_date_status',?) WHERE candidate_id=?",(lower,upper,publish,lower,upper,precision,state.get('date_basis'),state.get('submission_date_status'),state['candidate_id']))
        for o in overlays['observations']:
            count=o['citation_count']
            if isinstance(count,int) and not isinstance(count,bool) and count>=0:
                conn.execute("UPDATE papers SET citation_count=?,payload=json_set(payload,'$.citation_count',?,'$.citation_status','source_reported','$.citation_source',?,'$.citation_as_of',?,'$.citation_provider',?) WHERE candidate_id=?",(count,count,o['source_url'],str(o['checked_at']),o['provider'],o['candidate_id']))
        for link in overlays['code_rows']:
            verified=search.verified_code_link(link)
            if verified:conn.execute('UPDATE papers SET payload=json_patch(payload,json(?)) WHERE candidate_id=?',(json.dumps(verified,ensure_ascii=False),link['candidate_id']))
        if external:
            errors=overlays['errors'];state='partial' if errors else 'complete'
            conn.executemany('INSERT OR REPLACE INTO index_meta VALUES(?,?)',[('overlay_state',state),('overlay_errors',json.dumps(errors)),('overlay_checked_at',overlays['checked_at'])])
            if not errors:conn.execute("INSERT OR REPLACE INTO index_meta VALUES('source_state_checked_at',?)",(overlays['checked_at'],))
            if not any(e['source'] in ('connection','code_rows') for e in errors):conn.execute("INSERT OR REPLACE INTO index_meta VALUES('code_fingerprint',?)",(hashlib.sha256(json.dumps(overlays['code_rows'],sort_keys=True,default=str).encode()).hexdigest(),))
            print(json.dumps(dict(overlay_state=state,overlay_errors=errors,date_updates=len(overlays['states']),citation_updates=len(overlays['observations']),code_observations=len(overlays['code_rows']))),flush=True)
        refresh_rank_metadata(conn)
        conn.commit()
    return overlays

class Corpus:
    def __init__(self,path,rowids=None):self.path=path;self.rowids=rowids
    def __iter__(self):
        conn=sqlite3.connect(self.path)
        try:
            cursor=conn.execute('SELECT rowid,title,abstract,keywords FROM papers ORDER BY rowid')
            for row in cursor:
                if self.rowids is not None and row[0] not in self.rowids:continue
                yield row[1]+' '+row[1]+' '+row[2]+' '+row[3]
        finally:conn.close()

def build(mode='full',batch_size=1000,dimensions=128,resume=True,stop_after_scan=False):
    from . import store
    root=search.index_root();root.mkdir(parents=True,exist_ok=True)
    with _job_lock(root):
        prior=search._read_json(root/'current.json',{})
        job=search._read_json(root/'job.json',{}) if resume else {}
        if mode=='incremental' and prior and job.get('state') not in ('running','failed','needs_space'):
            with store.connection() as pg:
                pg.execute('SET TRANSACTION READ ONLY');pg.execute("SET LOCAL statement_timeout='30s'");pg.execute("SET LOCAL lock_timeout='3s'")
                changed=pg.execute("SELECT EXISTS(SELECT 1 FROM research_candidates WHERE kind IN ('paper','research_output') AND last_seen_at>%s::timestamptz) AS changed",(prior['source_watermark'],)).fetchone()['changed']
                if changed:
                    with contextlib.closing(sqlite3.connect(root/prior['generation']/'papers.sqlite')) as cached:
                        if cached.execute("SELECT 1 FROM sqlite_master WHERE name='paper_versions'").fetchone():
                            changed=False
                            with pg.cursor(name='topic_version_preflight') as cursor:
                                cursor.execute("SELECT id,current_metadata_version FROM research_candidates WHERE kind IN ('paper','research_output') AND last_seen_at>%s::timestamptz",(prior['source_watermark'],))
                                for row in cursor:
                                    old=cached.execute('SELECT version_id FROM paper_versions WHERE candidate_id=?',(row['id'],)).fetchone()
                                    if not old or old[0]!=row['current_metadata_version']:changed=True;break
                if not changed and pg.execute("SELECT to_regclass('topic_external_observations') AS relation").fetchone()['relation']:
                    changed=pg.execute('SELECT EXISTS(SELECT 1 FROM topic_external_observations WHERE checked_at>%s::timestamptz) AS changed',(prior.get('source_state_checked_at') or prior['source_watermark'],)).fetchone()['changed']
                if not changed:
                    changed=pg.execute('SELECT EXISTS(SELECT 1 FROM paper_index_state WHERE normalized_at>%s::timestamptz) AS changed',(prior.get('source_state_checked_at') or prior['source_watermark'],)).fetchone()['changed']
                if not changed:
                    code_rows=pg.execute(CODE_OBSERVATIONS_SQL).fetchall()
                    fingerprint=hashlib.sha256(json.dumps(code_rows,sort_keys=True,default=str).encode()).hexdigest()
                    with contextlib.closing(sqlite3.connect(root/prior['generation']/'papers.sqlite')) as cached:
                        old=cached.execute("SELECT value FROM index_meta WHERE key='code_fingerprint'").fetchone() if cached.execute("SELECT 1 FROM sqlite_master WHERE name='index_meta'").fetchone() else None
                    changed=not old or old[0]!=fingerprint
            if not changed:
                atomic_json(root/'job.json',dict(state='completed',phase='unchanged',mode='incremental',processed=0,updated_at=now(),generation=prior['generation']))
                return dict(prior,incremental_no_changes=True)
        if job.get('state') not in ('running','failed','needs_space'):
            generation=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+uuid.uuid4().hex[:6]
            job=dict(state='running',phase='scan',generation=generation,mode=mode,started_at=now(),processed=0,watermark=now(),last_id='',metrics={'llm_calls':0,'paid_api_calls':0,'embedding_api_tokens':0})
        mode=job['mode'];directory=root/job['generation'];directory.mkdir(exist_ok=True)
        def progress(**values):
            if values.get('state')=='completed' and job.get('error_type'):
                job['last_recovered_error']={'error_type':job.pop('error_type'),'recovered_at':now()}
            job.update(values);job['updated_at']=now();atomic_json(root/'job.json',job)
            print(json.dumps({k:job.get(k) for k in ('state','phase','processed','updated_at')},ensure_ascii=False),flush=True)
        progress(state='running')
        conn=None;began=time.perf_counter()
        try:
            dbpath=directory/'papers.sqlite'
            required=max(4*1024**3,2*(root/prior['generation']/'papers.sqlite').stat().st_size) if prior else 4*1024**3
            if shutil.disk_usage(root).free<required:raise IndexSpaceError('Insufficient space for a safe new derivative index generation')
            if mode=='incremental' and prior and not dbpath.exists():
                with contextlib.closing(sqlite3.connect(root/prior['generation']/'papers.sqlite')) as source,contextlib.closing(sqlite3.connect(dbpath)) as destination:
                    source.backup(destination)
                    destination.execute("DELETE FROM checkpoint WHERE key='last_id'")
                    destination.commit()
            conn=sqlite3.connect(dbpath,timeout=60);_schema(conn)
            cp=conn.execute("SELECT value FROM checkpoint WHERE key='last_id'").fetchone()
            if cp and job['phase']=='scan':job['last_id']=json.loads(cp[0])
            if job['phase']=='scan':
                scan_start=time.perf_counter()
                # Pull JSON once per row. No SQL expressions repeatedly detoast
                # metadata, no raw metadata COUNT, no per-paper SELECT calls.
                with store.connection() as pg:
                    pg.execute('SET TRANSACTION READ ONLY');pg.execute("SET LOCAL statement_timeout='30s'");pg.execute("SET LOCAL lock_timeout='3s'")
                    pg.execute("SET LOCAL idle_in_transaction_session_timeout='0'")
                    bounds=pg.execute('SELECT candidate_id,index_date,first_submitted_at,date_lower_bound,date_upper_bound,date_precision,date_basis,submission_date_status FROM paper_index_state').fetchall()
                    dates={r['candidate_id']:r for r in bounds};del bounds
                    sql="SELECT id,candidate_key,kind,canonical_url,title,metadata,current_metadata_version,last_seen_at FROM research_candidates WHERE kind IN ('paper','research_output') AND id>%s AND last_seen_at<=%s::timestamptz"
                    params=[job.get('last_id',''),job['watermark']]
                    if mode=='incremental' and prior:sql+=' AND last_seen_at>%s::timestamptz';params.append(prior['source_watermark'])
                    sql+=' ORDER BY id'
                    with pg.cursor(name='topic_metadata_scan') as cursor:
                        cursor.itersize=batch_size;cursor.execute(sql,params)
                        while True:
                            rows=cursor.fetchmany(batch_size)
                            if not rows:break
                            for r in rows:r.update(dates.get(r['id'],{}))
                            _save_records(conn,rows,job['started_at'])
                            last_id=rows[-1]['id']
                            conn.execute("INSERT OR REPLACE INTO checkpoint VALUES('last_id',?)",(json.dumps(last_id),));conn.commit()
                            job['processed']+=len(rows);progress(last_id=last_id)
                job['metrics']['scan_seconds']=round(time.perf_counter()-scan_start+job['metrics'].get('scan_seconds',0),3)
                progress(phase='deduplicate')
            if stop_after_scan:return job
            if job['phase']=='deduplicate':
                job['unique_works']=_deduplicate(conn);conn.execute("INSERT INTO papers_fts(papers_fts) VALUES('optimize')");conn.commit();finalize_snapshot(directory);progress(phase='vectorize')
            search.load_dependencies()
            import numpy as np,joblib,sklearn
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.decomposition import TruncatedSVD
            from sklearn.preprocessing import normalize
            from threadpoolctl import threadpool_limits
            from scipy import sparse
            corpus=Corpus(dbpath);model_path=directory/'model.joblib';matrix_path=directory/'tfidf.npz'
            if job['phase']=='vectorize':
                started=time.perf_counter()
                if mode=='incremental' and prior:
                    model=joblib.load(root/prior['generation']/'model.joblib');tfidf=model['tfidf']
                    with contextlib.closing(sqlite3.connect(root/prior['generation']/'papers.sqlite')) as previous:
                        hashes=dict(previous.execute('SELECT rowid,content_hash FROM papers'))
                    changed_ids=[r[0] for r in conn.execute('SELECT rowid,content_hash FROM papers ORDER BY rowid') if hashes.get(r[0])!=r[1]]
                    matrix=tfidf.transform(Corpus(dbpath,set(changed_ids))) if changed_ids else sparse.csr_matrix((0,len(tfidf.vocabulary_)),dtype=np.float32)
                    np.save(directory/'changed_rowids.npy',np.array(changed_ids,dtype=np.int64))
                    total=conn.execute('SELECT count(*) FROM papers').fetchone()[0]
                    job['metrics'].update(embedded_changed_documents=len(changed_ids),reused_document_embeddings=total-len(changed_ids))
                    joblib.dump(model,model_path)
                else:
                    tfidf=TfidfVectorizer(max_features=40000,min_df=2,max_df=0.98,ngram_range=(1,1),stop_words='english',sublinear_tf=True,dtype=np.float32,token_pattern=r'(?u)\b\w[\w-]+\b')
                    matrix=tfidf.fit_transform(corpus);joblib.dump({'tfidf':tfidf},directory/'tfidf.joblib')
                sparse.save_npz(matrix_path,matrix)
                job['metrics'].update(tfidf_seconds=round(time.perf_counter()-started,3),nonzero_term_weights=int(matrix.nnz),vocabulary_size=int(matrix.shape[1]),document_count=conn.execute('SELECT count(*) FROM papers').fetchone()[0],vectorized_documents=int(matrix.shape[0]))
                progress(phase='train')
            else:matrix=sparse.load_npz(matrix_path)
            if job['phase']=='train':
                started=time.perf_counter()
                if mode=='incremental' and prior:model=joblib.load(model_path)
                else:
                    model=joblib.load(directory/'tfidf.joblib')
                    model['svd']=TruncatedSVD(n_components=min(dimensions,matrix.shape[1]-1,matrix.shape[0]-1),n_iter=4,random_state=42)
                    with threadpool_limits(limits=2):model['svd'].fit(matrix)
                    joblib.dump(model,model_path)
                job['metrics']['svd_training_seconds']=round(time.perf_counter()-started,3)
                progress(phase='embed',embedding_cursor=0)
            else:model=joblib.load(model_path)
            if job['phase']=='embed':
                started=time.perf_counter();n,d=conn.execute('SELECT count(*) FROM papers').fetchone()[0],model['svd'].components_.shape[0]
                vector_path=directory/'vectors.npy'
                existed=vector_path.exists()
                vectors=np.lib.format.open_memmap(vector_path,mode='r+' if vector_path.exists() else 'w+',dtype=np.float32,shape=(n,d))
                all_ids=np.array([r[0] for r in conn.execute('SELECT rowid FROM papers ORDER BY rowid')],dtype=np.int64)
                if mode=='incremental' and prior:
                    changed_ids=np.load(directory/'changed_rowids.npy')
                    if not job.get('reuse_copy_complete'):
                        previous_vectors=np.load(root/prior['generation']/'vectors.npy',mmap_mode='r')
                        previous_ids=np.load(root/prior['generation']/'rowids.npy',mmap_mode='r')
                        for i in range(0,len(previous_ids),4000):vectors[np.searchsorted(all_ids,previous_ids[i:i+4000])]=previous_vectors[i:i+4000]
                        vectors.flush()
                        progress(reuse_copy_complete=True)
                    targets=np.searchsorted(all_ids,changed_ids)
                else:targets=np.arange(n)
                for i in range(int(job.get('embedding_cursor',0)),matrix.shape[0],4000):
                    with threadpool_limits(limits=2):vectors[targets[i:i+4000]]=normalize(model['svd'].transform(matrix[i:i+4000]))
                    vectors.flush();progress(embedding_cursor=min(i+4000,matrix.shape[0]))
                del vectors
                np.save(directory/'rowids.npy',all_ids)
                job['metrics']['embedding_seconds']=round(time.perf_counter()-started+job['metrics'].get('embedding_seconds',0),3)
                progress(phase='validate')
            n=conn.execute('SELECT count(*) FROM papers').fetchone()[0]
            v=np.load(directory/'vectors.npy',mmap_mode='r');ids=np.load(directory/'rowids.npy',mmap_mode='r')
            assert n==len(v)==len(ids) and np.isfinite(v).all(),'Index/vector consistency failed'
            conn.execute("INSERT INTO papers_fts(papers_fts,rank) VALUES('integrity-check',1)");conn.commit()
            conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            coverage=dict(conn.execute("SELECT 'abstract_present',count(*) FROM papers WHERE abstract<>''").fetchall())
            coverage.update(dict(conn.execute("SELECT 'citation_count_present',count(*) FROM papers WHERE citation_count IS NOT NULL").fetchall()))
            overlay=dict(conn.execute('SELECT key,value FROM index_meta')) if conn.execute("SELECT 1 FROM sqlite_master WHERE name='index_meta'").fetchone() else {}
            manifest=dict(generation=job['generation'],created_at=now(),source_watermark=job['watermark'],source_state_checked_at=overlay.get('source_state_checked_at'),overlay_state=overlay.get('overlay_state','pending'),overlay_errors=json.loads(overlay.get('overlay_errors','[]')),indexed_documents=n,unique_works=job['unique_works'],dimensions=int(v.shape[1]),
                          model='corpus-trained TFIDF+TruncatedSVD (LSA)',model_version='sklearn-'+sklearn.__version__,model_sha256=hashlib.sha256(model_path.read_bytes()).hexdigest(),
                          engine_version=search.VERSION,dictionary_version=search.catalog()['version'],coverage=coverage,metrics=job['metrics'],
                          limitations=['LSA baseline; not a pretrained contextual embedding model','Bilingual dictionary expands known Chinese topics; arbitrary cross-language paraphrases are not validated','Metadata title/abstract/keywords only; not full paper bodies','Recall and precision have not been benchmarked against a labeled relevance set'],
                          vector_search='exact cosine float32 matrix scan',source_read_only=True)
            atomic_json(directory/'manifest.json',manifest);atomic_json(root/'current.json',manifest)
            removed=prune_generations(root,job['generation'],prior.get('generation'))
            if removed:atomic_json(root/'retention-last.json',dict(removed_derivative_generations=removed,kept_current=job['generation'],kept_prior=prior.get('generation'),at=now()))
            progress(state='completed',phase='ready',finished_at=now());return manifest
        except BaseException as exc:
            progress(state='needs_space' if isinstance(exc,IndexSpaceError) else 'failed',error_type=type(exc).__name__);raise
        finally:
            if conn:conn.close()

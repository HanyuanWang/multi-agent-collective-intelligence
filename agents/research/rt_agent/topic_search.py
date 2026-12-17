"""Local corpus-trained LSA + FTS5/BM25 retrieval. No API or LLM calls.

LSA is a distributional semantic baseline, not a pretrained language encoder.
Chinese topic recall uses an explicit bilingual dictionary. Source claims and
metadata dates are preserved; retrieved code links are never verified code.
"""
from __future__ import annotations
import calendar,hashlib,json,os,re,sqlite3,sys,time,unicodedata
from pathlib import Path
from functools import lru_cache
from datetime import date
from collections import OrderedDict,defaultdict
from threading import RLock

VERSION='topic-hybrid-20261108.1'
ROOT=Path(__file__).resolve().parents[1]
_LOCK=RLock()
_RESULTS=OrderedDict()

def index_root():
    return Path(os.getenv('RT_TOPIC_INDEX_DIR','D:/ResearchTechnologyIntelligenceAgent-runtime/data/topic-search'))

def load_dependencies():
    path=Path(os.getenv('RT_TOPIC_DEPS_DIR','D:/ResearchTechnologyIntelligenceAgent-runtime/tools/topic-search-deps'))
    if path.is_dir() and str(path) not in sys.path:sys.path.insert(0,str(path))

@lru_cache(maxsize=1)
def catalog():
    return json.loads((ROOT/'config/research_topics.json').read_text('utf-8-sig'))

def topics():return catalog()['topics']

def verified_code_link(link):
    """Expose an existing evidence-backed link, never promote a bare URL."""
    if link.get('status') not in ('official_implementation','third_party_reproduction'):return None
    evidence=link.get('evidence') if isinstance(link.get('evidence'),list) else []
    signals={e.get('signal') for e in evidence if isinstance(e,dict) and str(e.get('source_url','')).startswith('https://') and e.get('quote')}
    if 'implementation_file' not in signals or not signals.intersection({'paper_explicit_repository_link','arxiv_identifier'}):return None
    repo=link.get('repository_key','')
    if not re.fullmatch(r'github-name:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repo):return None
    return dict(code_url='https://github.com/'+repo.removeprefix('github-name:'),code_status=link['status'],code_evidence=evidence,
                code_verification_boundary='Repository source file inspected; no independent reproduction implied')

def _normal(value):return re.sub(r'[^\w]+',' ',unicodedata.normalize('NFKC',str(value)).casefold()).strip()

def resolve_query(query='',topic_id=None):
    query=str(query or '').strip()
    if len(query)>500:raise ValueError('Query exceeds 500 characters')
    topic_id=catalog().get('topic_id_aliases',{}).get(topic_id,topic_id)
    chosen=None; child=None
    for t in sorted(topics(),key=lambda item: item['id']!='rsi'):
        if topic_id==t['id'] or (not topic_id and _normal(query) in {_normal(a) for a in [t['label'],*t['aliases']]}):chosen=t;break
        for c in t['children']:
            if topic_id==c['id'] or (not topic_id and _normal(query) in {_normal(a) for a in [c['label'],*c['aliases']]}):chosen=t;child=c;break
        if chosen:break
    if topic_id and not chosen:raise ValueError('Unknown topic_id')
    expansions=[]
    if chosen:
        expansions=list(dict.fromkeys([*(child or chosen)['aliases'],*([] if child else [a for c in chosen['children'] for a in c['aliases']])]))
        if chosen['id']=='rsi':expansions=[a for a in expansions if a.casefold()!='rsi']
    elif query:
        # Substitute only explicit dictionary phrases; never expand plain RSI
        # inside an unrelated sentence into an unqualified financial match.
        translated=query
        for t in topics():
            for a in sorted([t['label'],*t['aliases']],key=len,reverse=True):
                if re.search('[\u4e00-\u9fff]',a) and a in translated:
                    english=next((x for x in t['aliases'] if re.search('[a-z]',x,re.I)),a)
                    translated=translated.replace(a,' '+english+' ')
        if translated!=query:expansions=[translated]
    selected_aliases=[chosen['label'],*chosen['aliases']] if chosen else []
    if child:selected_aliases.extend([child['label'],*child['aliases']])
    refines=bool(chosen and query and _normal(query) not in {_normal(a) for a in selected_aliases})
    external=query if refines else next((a for a in (child or chosen or {}).get('aliases',[]) if re.search('[a-z]',a,re.I) and a.casefold()!='rsi'),query)
    return dict(query=query,external_query=external,query_refines_topic=refines,topic_id=chosen['id'] if chosen else None,subtopic=child['id'] if child else None,
                topic=chosen,expansions=expansions,ambiguity_note=chosen.get('ambiguity_note') if chosen else None,
                dictionary_version=catalog()['version'])

@lru_cache(maxsize=1)
def _classifier():
    mapping=defaultdict(set)
    for t in topics():
        for c in t['children']:
            for term in c['aliases']:
                if term.casefold() not in ('rsi',):mapping[term.casefold()].add(c['id'])
    pattern=re.compile(r'(?<![A-Za-z0-9])(?:'+'|'.join(re.escape(x) for x in sorted(mapping,key=len,reverse=True))+r')(?![A-Za-z0-9])',re.I)
    return pattern,mapping

def classify(text):
    pattern,mapping=_classifier();labels=set();proof={}
    for m in pattern.finditer(text):
        for label in mapping[m.group().casefold()]:
            labels.add(label);proof.setdefault(label,dict(quote=m.group(),start=m.start(),end=m.end(),basis='title_abstract_keywords_literal'))
    family={x.split('.')[0] for x in labels}
    return sorted(family),sorted(labels),proof

def _read_json(path,default=None):
    try:return json.loads(path.read_text('utf-8'))
    except (OSError,ValueError):return default

def status():
    manifest=_read_json(index_root()/'current.json',{})
    work=_read_json(index_root()/'job.json',{})
    public={k:v for k,v in manifest.items() if k not in ('directory','model_file')}
    public.update(ready=bool(manifest.get('generation')),engine_version=VERSION,dictionary_version=catalog()['version'],
                  build={k:v for k,v in work.items() if k in ('state','phase','processed','started_at','updated_at','generation','error_type','last_recovered_error','mode')})
    return public

@lru_cache(maxsize=2)
def _engine(generation):
    load_dependencies()
    import numpy as np,joblib
    directory=index_root()/generation
    model=joblib.load(directory/'model.joblib')
    vectors=np.load(directory/'vectors.npy',mmap_mode='r')
    ids=np.load(directory/'rowids.npy',mmap_mode='r')
    return directory,model,vectors,ids

@lru_cache(maxsize=512)
def _query_vector(generation,text):
    import numpy as np
    from sklearn.preprocessing import normalize
    _,model,_,_=_engine(generation)
    return normalize(model['svd'].transform(model['tfidf'].transform([text]))).astype(np.float32)[0]

def _connection(directory):
    conn=sqlite3.connect((directory/'papers.sqlite').as_uri()+'?mode=ro',uri=True,timeout=20)
    conn.row_factory=sqlite3.Row
    return conn

def _fts_query(terms):
    safe=[]
    for term in terms:
        tokens=re.findall(r'\w+',term,flags=re.U)
        if tokens:safe.append('"'+' '.join(tokens)+'"')
    return ' OR '.join(dict.fromkeys(safe))

def _filters(start_date,end_date,subtopic,min_citations,kind,category,stage,include_unknown_dates):
    where=[];args=[]
    if stage not in (None,'','all'):raise ValueError('主题索引暂不支持阅读阶段筛选；请使用原论文检索的阶段筛选。')
    for d in (start_date,end_date):
        if d:date.fromisoformat(d)
    if start_date and end_date and start_date>end_date:raise ValueError('start_date must be <= end_date')
    if start_date:where.append(('(date_upper>=? OR date_upper IS NULL)' if include_unknown_dates else 'date_lower>=?'));args.append(start_date)
    if end_date:where.append(('(date_lower<=? OR date_lower IS NULL)' if include_unknown_dates else 'date_upper<=?'));args.append(end_date)
    if subtopic:where.append("p.rowid IN (SELECT paper_rowid FROM topic_labels WHERE label=?)");args.append(subtopic)
    if min_citations:
        if int(min_citations)<0:raise ValueError('min_citations must be nonnegative')
        where.append('citation_count>=?');args.append(int(min_citations))
    if kind and kind not in ('all','research'):
        if kind not in ('paper','research_output'):raise ValueError('Unsupported topic-search kind')
        where.append('kind=?');args.append(kind)
    if category:where.append('p.rowid IN (SELECT paper_rowid FROM topic_labels WHERE label=?)');args.append('category:'+category)
    return (' AND '+' AND '.join(where)) if where else '',args

def _item(row,score=0,channels=(),similarity=None):
    item=json.loads(row['payload'])
    item.update(relevance_score=round(float(score),8),match_channels=list(channels),semantic_similarity=round(float(similarity),6) if similarity is not None else None)
    return item

def search(query='',offset=0,limit=20,start_date=None,end_date=None,subtopic=None,sort='relevance',min_citations=0,topic_id=None,
           kind=None,category=None,stage=None,include_unknown_dates=False,**unsupported):
    request_started=time.perf_counter()
    if unsupported:raise ValueError('Unsupported filters: '+','.join(unsupported))
    offset=max(0,int(offset));limit=max(1,min(100,int(limit)))
    if offset>100000:raise ValueError('offset exceeds supported range')
    aliases={'date':'newest','published':'newest','publish_date':'newest','year':'newest','citations':'citations','citation_count':'citations'}
    sort=aliases.get(sort,sort)
    if sort not in ('relevance','newest','oldest','citations','updated'):raise ValueError('Unsupported sort')
    resolved=resolve_query(query,topic_id);subtopic=subtopic or resolved['subtopic']
    clause,args=_filters(start_date,end_date,subtopic,min_citations,kind,category,stage,include_unknown_dates)
    if resolved['query_refines_topic']:
        clause+=' AND p.rowid IN (SELECT paper_rowid FROM topic_labels WHERE label=?)';args.append(resolved['topic_id'])
    manifest=_read_json(index_root()/'current.json',{})
    if not manifest.get('generation'):return dict(items=[],total=0,offset=offset,limit=limit,index=status(),query=query,expansions=resolved['expansions'],topic=resolved['topic'],state='index_not_ready')
    generation=manifest['generation'];key=json.dumps([generation,manifest.get('metadata_revision'),VERSION,catalog()['version'],resolved,offset,limit,clause,args,sort],sort_keys=True,ensure_ascii=False)
    with _LOCK:
        if key in _RESULTS:
            result=json.loads(_RESULTS[key]);result['metrics']['result_cache_hit']=True
            result['metrics']['original_compute_elapsed_ms']=result['metrics']['elapsed_ms']
            result['metrics']['elapsed_ms']=result['metrics']['cache_lookup_ms']=round((time.perf_counter()-request_started)*1000,3)
            result['metrics']['original_compute_profile_ms']=result['metrics'].get('profile_ms',{})
            result['metrics']['profile_ms']={'result_cache':result['metrics']['cache_lookup_ms']}
            return result
    began=time.perf_counter();last=began;profile={}
    def mark(name):
        nonlocal last
        stamp=time.perf_counter();profile[name]=round((stamp-last)*1000,3);last=stamp
    directory,model,vectors,ids=_engine(generation)
    import numpy as np
    from threadpoolctl import threadpool_limits
    mark('model')
    qtext=query if resolved['query_refines_topic'] else ' '.join(resolved['expansions'] if resolved['topic_id'] else [query,*resolved['expansions']]);before=_query_vector.cache_info().hits
    vector=_query_vector(generation,qtext);embedding_hit=_query_vector.cache_info().hits>before
    mark('query_embedding')
    with threadpool_limits(limits=2):similarities=np.asarray(vectors@vector)
    mark('vector_dot')
    conn=_connection(directory)
    try:
        # With no filters every vector is eligible, so reading the complete
        # metadata table adds no information. Filters fetch only narrow rowids;
        # ranking/dedup metadata is hydrated after candidate union below.
        eligible_ids=np.array([r[0] for r in conn.execute('SELECT rowid FROM paper_rank_meta p WHERE 1=1'+clause,args)],dtype=np.int64) if clause else ids
        mark('eligible_sql')
        pos=np.searchsorted(ids,eligible_ids) if clause else np.arange(len(ids))
        valid=(pos<len(ids));pos=pos[valid]
        ranked=pos[np.argsort(-similarities[pos],kind='stable')]
        # Candidate pool is transparent. Date/citation ordering applies to this
        # union, not to unrelated documents merely containing common words.
        vector_rank=[int(ids[i]) for i in ranked[:2000] if similarities[i]>=0.12]
        mark('vector_select')
        match_terms=[query] if resolved['query_refines_topic'] else resolved['expansions'] or [query]
        fts=_fts_query(match_terms)
        lexical=[]
        if fts:
            sql=('SELECT p.rowid FROM papers_fts JOIN paper_rank_meta p ON p.rowid=papers_fts.rowid WHERE papers_fts MATCH ?'+clause) if clause else 'SELECT rowid FROM papers_fts WHERE papers_fts MATCH ?'
            lexical=[int(r['rowid']) for r in conn.execute(sql+' ORDER BY bm25(papers_fts,4.0,1.0,2.0) LIMIT 10000',[fts,*args])]
        mark('fts')
        topic_matches=[]
        if resolved['topic_id'] and not resolved['query_refines_topic']:
            allowed=set(map(int,eligible_ids)) if clause else None
            topic_matches=[int(r[0]) for r in conn.execute('SELECT paper_rowid FROM topic_labels WHERE label=?',(resolved['topic_id'],)) if allowed is None or int(r[0]) in allowed]
        mark('topic_labels')
        scores=defaultdict(float);channels=defaultdict(list)
        for channel,ranked_ids,weight in [('bm25',lexical,1.0),('latent_semantic',vector_rank,1.0)]:
            for rank,rid in enumerate(ranked_ids,1):scores[rid]+=weight/(60+rank);channels[rid].append(channel)
        for rid in topic_matches:scores[rid]+=1/120;channels[rid].append('topic_dictionary')
        if not query.strip() and not resolved['topic_id']:
            for rid in eligible_ids:scores[int(rid)]=0
        mark('fusion')
        byid={};candidate_ids=list(scores)
        for i in range(0,len(candidate_ids),2000):
            chunk=candidate_ids[i:i+2000]
            for r in conn.execute('SELECT rowid,canonical_id,date_lower,citation_count,source_updated FROM paper_rank_meta WHERE rowid IN ('+','.join('?' for _ in chunk)+')',chunk):byid[int(r['rowid'])]=r
        mark('candidate_metadata')
        def rank_key(rid):
            r=byid[rid]
            if sort=='newest':return (r['date_lower'] or '',scores[rid],-rid)
            if sort=='oldest':return (''.join(chr(255-ord(c)) for c in (r['date_lower'] or '9999-99-99')),scores[rid],-rid)
            if sort=='citations':return (r['citation_count'] if r['citation_count'] is not None else -1,scores[rid],-rid)
            if sort=='updated':return (r['source_updated'] or '',scores[rid],-rid)
            return (scores[rid],r['date_lower'] or '',-rid)
        ordered=sorted(scores,key=rank_key,reverse=True);seen=set();dedup=[]
        for rid in ordered:
            canonical=byid[rid]['canonical_id']
            if canonical in seen:continue
            seen.add(canonical);dedup.append(rid)
        mark('ranking_dedup')
        selected=dedup[offset:offset+limit];rows={r['rowid']:r for r in conn.execute('SELECT rowid,payload FROM papers WHERE rowid IN ('+','.join('?' for _ in selected)+')',selected)} if selected else {}
        items=[_item(rows[rid],scores[rid],channels[rid],similarities[np.searchsorted(ids,rid)]) for rid in selected]
        mark('materialize')
        result=dict(items=items,total=len(dedup),offset=offset,limit=limit,query=query,expansions=resolved['expansions'],topic=resolved['topic'],query_refines_topic=resolved['query_refines_topic'],ambiguity_note=resolved['ambiguity_note'],
                    index={k:v for k,v in manifest.items() if k not in ('directory','model_file')},channels=['bm25','latent_semantic','topic_dictionary'],
                    total_scope='deduplicated_retrieved_union',candidate_limits={'bm25':10000,'latent_semantic':2000,'topic_dictionary':'all_matching_labels'},
                    metrics=dict(elapsed_ms=round((time.perf_counter()-began)*1000,2),profile_ms=profile,result_cache_hit=False,embedding_cache_hit=embedding_hit,embedding_api_tokens=0,llm_calls=0,paid_api_calls=0,
                                 eligible_documents=len(eligible_ids),hydrated_candidate_metadata=len(byid),lexical_candidates=len(lexical),semantic_candidates=len(vector_rank),semantic_only_candidates=len(set(vector_rank)-set(lexical)),topic_candidates=len(topic_matches)))
    finally:conn.close()
    with _LOCK:
        _RESULTS[key]=json.dumps(result,ensure_ascii=False);_RESULTS.move_to_end(key)
        while len(_RESULTS)>128:_RESULTS.popitem(last=False)
    return result

def similar(candidate_id,limit=10):
    limit=max(1,min(50,int(limit)));manifest=_read_json(index_root()/'current.json',{})
    if not manifest.get('generation'):return dict(items=[],state='index_not_ready')
    directory,_,vectors,ids=_engine(manifest['generation']);conn=_connection(directory)
    import numpy as np
    from threadpoolctl import threadpool_limits
    try:
        row=conn.execute('SELECT rowid,canonical_id FROM papers WHERE candidate_id=?',(candidate_id,)).fetchone()
        if not row:return dict(items=[],state='paper_not_indexed')
        vector=vectors[np.searchsorted(ids,row['rowid'])]
        with threadpool_limits(limits=2):scores=np.asarray(vectors@vector)
        candidates=np.argsort(-scores)[:max(200,limit*5)];seen={row['canonical_id']};items=[]
        for p in candidates:
            if scores[p]<0.12:continue
            r=conn.execute('SELECT rowid,canonical_id,payload FROM papers WHERE rowid=?',(int(ids[p]),)).fetchone()
            if r['canonical_id'] in seen:continue
            seen.add(r['canonical_id']);items.append(_item(r,float(scores[p]),['latent_semantic'],scores[p]))
            if len(items)>=limit:break
        return dict(items=items,candidate_id=candidate_id,index_generation=manifest['generation'],method='corpus-trained TFIDF+TruncatedSVD cosine',llm_calls=0,embedding_api_tokens=0)
    finally:conn.close()

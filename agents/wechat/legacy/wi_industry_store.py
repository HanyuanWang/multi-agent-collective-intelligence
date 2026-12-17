"""Independent append-only industry research; article evidence never implies verification."""
import argparse,hashlib,json,re,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from urllib.parse import urlsplit
import wi_db as db


def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
def version():
    from wi_industry_research import VERSION
    return VERSION

def _article_input(row,quality=None):
    from wi_article_quality import assess_article,validate_offline_source_response,_load_source_versions,url_key
    if quality is None:
        with db.connection() as c:versions=_load_source_versions([row],c)
        quality=assess_article(row,source_response_provenance=validate_offline_source_response(row,versions))
    doc=row['document'];body=bool(quality.get('text_complete'))
    from wi_article_search import normalize_result
    role=(normalize_result({'url':row['url'],'title':row['title']}) or {}).get('record_type')
    resource_type='DOCUMENT_LINK' if role=='DOCUMENT_LINK' else 'ARTICLE'
    return {'identity_key':url_key(row['url']) or 'article:'+row['id'],'source_article_id':row['id'],'source_version':row['version'],
        'source_hash':digest([row['id'],row['version'],row['content_hash'],quality,version()]),'source_content_hash':row['content_hash'],
        'article_document_hash':digest(doc),'source_kind':row['source_kind'],'metadata_only':not body,'body_complete':body,'record_type':resource_type,
        'document':{'title':row['title'],'url':row['url'],'publisher':row.get('publisher',''),'published_at':row.get('published_at'),
                    'author':doc.get('author',''),'summary':doc.get('summary','')},'quality':quality}


def build_plan():
    from wi_article_quality import load_snapshot,_collect
    data=load_snapshot();groups=_collect(data,include_excluded=True)
    articles={r['id']:r for r in data['articles']};leads={r['canonical_url']:r for r in data['leads']};planned=[]
    for group in groups['records']+groups['material_leads']:
        best=min(group['documents'],key=lambda d:(not d['quality']['text_complete'],not bool(d.get('article_id')),d['quality']['quality_level']))
        row=articles.get(best.get('article_id'))
        if row and not row.get('duplicate_of'):item=_article_input(row,best['quality'])
        else:
            lead=leads.get(best['url'],{})
            item={'source_article_id':None,'source_version':None,'source_lead_id':lead.get('id'),
                'source_hash':digest([group['key'],best,lead.get('last_observation_id'),version()]),'source_kind':best['source_kind'],
                'metadata_only':True,'body_complete':False,'document':{'title':best['title'],'url':best['url'],
                'publisher':best.get('account_hint',''),'published_at':best.get('published_at'),'summary':lead.get('snippet','')},
                'quality':best['quality'],'search_observation_id':lead.get('last_observation_id'),
                'provider_observation_id':(lead.get('metadata') or {}).get('provider_observation_id'),
                'provider_batch_id':(lead.get('metadata') or {}).get('provider_batch_id')}
            if item['provider_observation_id']:
                item['source_hash']=digest([item['source_hash'],item['provider_observation_id']])
        from wi_article_search import normalize_result
        original_type=group.get('record_type','ARTICLE')
        current_class=normalize_result({'url':item['document']['url'],'title':item['document']['title']}) or {}
        derived_type='DOCUMENT_LINK' if current_class.get('record_type')=='DOCUMENT_LINK' else original_type
        item.update(identity_key=group['key'],record_type=derived_type,original_record_type=original_type,
            research_material_type=current_class.get('research_material_type'))
        planned.append(item)
    included={x.get('source_article_id') for x in planned}
    for best in groups['excluded']:
        row=articles.get(best.get('article_id'))
        if row and not row.get('duplicate_of') and row['id'] not in included:
            item=_article_input(row,best['quality']);item['record_type']='EXCLUDED_ARTICLE_MATERIAL';planned.append(item)
    return data['observed_at'],planned


def create_reclassification(batch_size=50):
    if not 1<=batch_size<=100:raise ValueError('batch_size must be 1..100')
    at,items=build_plan();rid=db.uid()
    unique={}
    for item in items:
        old=unique.get(item['identity_key'])
        if old is None or (item['body_complete'] and not old['body_complete']):unique[item['identity_key']]=item
    items=list(unique.values())
    with db.connection() as c:
        c.execute('INSERT INTO research_runs(id,analyzer_version,total,parameters,snapshot_at) VALUES(%s,%s,%s,%s,%s)',
            (rid,version(),len(items),db.Jsonb({'batch_size':batch_size,'company_or_funding_required':False,'network_requests':0}),at))
        values=[(db.uid(),rid,n,x['identity_key'],x['source_hash'],x.get('source_article_id'),x.get('source_version'),db.Jsonb(x)) for n,x in enumerate(items)]
        if values:
            with c.cursor() as cur:cur.executemany('INSERT INTO research_index_items(id,run_id,ordinal,identity_key,input_hash,source_article_id,source_version,payload) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',values)
        for start in range(0,len(items),batch_size):
            p={'run_id':rid,'start':start,'batch_size':batch_size,'channel_id':'local_processing','allow_model':False}
            c.execute("INSERT INTO jobs(id,kind,payload,dedupe_key,channel_id) VALUES(%s,'research_reclassify',%s,%s,'local_processing')",(db.uid(),db.Jsonb(p),'research-run:'+rid+':'+str(start)))
    return {'run_id':rid,'total':len(items),'batch_size':batch_size,'jobs':(len(items)+batch_size-1)//batch_size,'status':'QUEUED','network_requests':0,'new_articles':0}


def _source_document(item,c):
    if item.get('source_article_id'):
        row=c.execute('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(item['source_article_id'],item['source_version'])).fetchone()
        if not row or row['content_hash']!=item['source_content_hash'] or digest(row['document'])!=item['article_document_hash']:raise ValueError('Immutable source version/hash mismatch')
        return row['document']
    return item['document']


def _search_text(item,source):
    from wi_industry_research import _paragraphs
    meta=item['document']
    parts=[str(meta.get(k) or '') for k in ('title','publisher','author','url','summary')]
    if not item['metadata_only']:parts.extend(p['text'] for p in _paragraphs(source))
    return '\n\n'.join(dict.fromkeys(x for x in parts if x))


SOURCE_PRECEDENCE_POLICY='industry-source-precedence-1'


def _current_fulltext(item,c):
    # Select before checking quality: never fall back past a quarantined body.
    body=c.execute("SELECT * FROM research_documents WHERE identity_key=%s AND body_complete AND NOT metadata_only ORDER BY revision DESC LIMIT 1",
        (item['identity_key'],)).fetchone()
    if not body or not body.get('source_article_id') or body.get('source_version') is None:return None
    article=c.execute('SELECT id,version,content_hash,duplicate_of FROM articles WHERE id=%s FOR SHARE',
        (body['source_article_id'],)).fetchone()
    provenance=body.get('provenance') or {}
    if (not article or article['duplicate_of'] or article['version']!=body['source_version']
        or article['content_hash']!=provenance.get('source_content_hash')):return None
    document_ids=[body['id']]
    original=body
    while (original.get('provenance') or {}).get('index_restoration'):
        parent_id=original['provenance']['index_restoration']['restored_from_document_id']
        if parent_id in document_ids:raise ValueError('Cyclic index restoration lineage')
        original=c.execute('SELECT * FROM research_documents WHERE id=%s',(parent_id,)).fetchone()
        if (not original or original['identity_key']!=body['identity_key']
            or original['source_article_id']!=body['source_article_id']
            or original['source_version']!=body['source_version']
            or original['provenance'].get('source_content_hash')!=provenance.get('source_content_hash')
            or original['provenance'].get('article_document_hash')!=provenance.get('article_document_hash')):
            raise ValueError('Index restoration must preserve the exact immutable source')
        document_ids.append(parent_id)
    blocked=c.execute("""SELECT record_id FROM corpus_record_state
        WHERE ((record_type='DOCUMENT' AND record_id=ANY(%s)) OR (record_type='ARTICLE' AND record_id=%s))
        AND quality_status IN ('REMOVED','QUARANTINED') FOR SHARE""",
        (document_ids,body['source_article_id'])).fetchone()
    if blocked:return None
    # Validate the exact immutable version and both real hashes before reusing it.
    _source_document(provenance,c)
    return body


def _restore_fulltext(body,displaced,c):
    _source_document(body['provenance'],c)
    provenance={**body['provenance'],'index_restoration':{
        'policy':SOURCE_PRECEDENCE_POLICY,'restored_from_document_id':body['id'],
        'observations_document_id':(body.get('provenance',{}).get('index_restoration') or {}).get('observations_document_id',body['id']),
        'displaced_document_id':displaced['id'],'displaced_source_hash':displaced['source_hash'],
        'original_analyzer_version':body['analyzer_version'],
        'reason':'Later metadata-only index shadowed an active complete immutable body',
        'network_requests':0,'source_hash_preserved':True,'new_observations':0,'new_claims':0}}
    rev=c.execute('SELECT COALESCE(max(revision),0)+1 n FROM research_documents WHERE identity_key=%s',
        (body['identity_key'],)).fetchone()['n']
    # Keep the original extraction/observation projection authoritative in CURRENT.
    # The latest revision restores BODY identity for source-version guards only.
    index_version=body['analyzer_version']+'/'+SOURCE_PRECEDENCE_POLICY
    row=c.execute("""INSERT INTO research_documents(
        id,identity_key,revision,analyzer_version,source_article_id,source_version,source_lead_id,
        source_hash,source_kind,title,url,publisher,author,published_at,record_type,metadata_only,
        body_complete,industry_relevant,startup_relevant,article_types,domains,topics,technology_routes,
        analysis,provenance,search_text)
        SELECT %s,identity_key,%s,%s,source_article_id,source_version,source_lead_id,
        source_hash,source_kind,title,url,publisher,author,published_at,record_type,metadata_only,
        body_complete,industry_relevant,startup_relevant,article_types,domains,topics,technology_routes,
        analysis,%s,search_text FROM research_documents WHERE id=%s RETURNING *""",
        (db.uid(),rev,index_version,db.Jsonb(provenance),body['id'])).fetchone()
    from wi_corpus_quality import gate_document
    gate_document(row['id'],c)
    if c.execute("SELECT 1 FROM cq_active_documents WHERE id=%s",(row['id'],)).fetchone() is None:
        raise ValueError('Restored body failed the unchanged quality gate')
    return row


def index_item(item,c):
    c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('industry-index:'+item['identity_key'],))
    source=_source_document(item,c)
    body=_current_fulltext(item,c)
    if body and (item['metadata_only'] or (
        body['source_hash']==item['source_hash']
        and body['analyzer_version'].split('/'+SOURCE_PRECEDENCE_POLICY,1)[0]==version())):
        latest=c.execute('SELECT * FROM research_documents WHERE identity_key=%s ORDER BY revision DESC LIMIT 1',
            (item['identity_key'],)).fetchone()
        if latest['metadata_only'] and latest['revision']>body['revision']:
            body=_restore_fulltext(body,latest,c)
        from wi_reference_index import index_document
        index_document(body,c)
        return body
    old=c.execute('SELECT * FROM research_documents WHERE identity_key=%s AND analyzer_version=%s AND source_hash=%s',
        (item['identity_key'],version(),item['source_hash'])).fetchone()
    if old:
        from wi_reference_index import index_document
        index_document(old,c)
        return old
    return _append_index(item,source,c,version())


def _append_index(item,source,c,index_version):
    from wi_industry_research import analyze_research,_paragraphs
    doc=source if not item['metadata_only'] else {**item['document'],'metadata':source.get('metadata',{})}
    analysis=analyze_research(doc,metadata_only=item['metadata_only'])
    paragraphs={str(p['id']):p['text'] for p in _paragraphs(source)}
    observations=analysis.get('observations',[])+analysis.get('quantitative_observations',[])
    if item['metadata_only'] and observations:raise ValueError('Metadata must not emit body observations')
    observations=[o for o in observations if o.get('quote') and o['quote'] in paragraphs.get(str(o.get('paragraph_id')),'')]
    unique={digest([o.get('field'),o['quote'],o.get('paragraph_id'),o.get('raw_value')]):o for o in observations}
    rev=c.execute('SELECT COALESCE(max(revision),0)+1 n FROM research_documents WHERE identity_key=%s',(item['identity_key'],)).fetchone()['n']
    did=db.uid();m=item['document'];tracks=analysis.get('tracks',{});search_text=_search_text(item,source)
    row=c.execute('''INSERT INTO research_documents(id,identity_key,revision,analyzer_version,source_article_id,source_version,source_lead_id,source_hash,source_kind,title,url,publisher,author,published_at,record_type,metadata_only,body_complete,industry_relevant,startup_relevant,article_types,domains,topics,technology_routes,analysis,provenance,search_text)
      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
      (did,item['identity_key'],rev,index_version,item.get('source_article_id'),item.get('source_version'),item.get('source_lead_id'),item['source_hash'],item['source_kind'],
       m.get('title',''),m.get('url',''),m.get('publisher',''),str(source.get('author') or ''),str(m['published_at']) if m.get('published_at') else None,
       item['record_type'],item['metadata_only'],item['body_complete'],bool(tracks.get('industry',{}).get('relevant')),bool(tracks.get('startup',{}).get('relevant')),
       db.Jsonb(analysis.get('article_types',[])),db.Jsonb(analysis.get('domains',[])),db.Jsonb(analysis.get('topics',[])),db.Jsonb(analysis.get('technology_routes',[])),
       db.Jsonb(analysis),db.Jsonb({k:v for k,v in item.items() if k!='document'}),search_text)).fetchone()
    for fp,o in unique.items():
        c.execute('INSERT INTO research_observations(id,document_id,field,quote,paragraph_id,assertion_kind,data_year,unit,scope,data) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
            (digest([did,fp])[:32],did,o.get('field','quantitative_data'),o['quote'],str(o['paragraph_id']),o.get('assertion_kind','REPORTED_FACT'),o.get('data_year'),o.get('unit'),db.Jsonb(o.get('scope',[])),db.Jsonb({**o,'verification_status':'UNVERIFIED'})))
    for cit in analysis.get('citation_candidates',[]):
        url=cit.get('url') if isinstance(cit,dict) else str(cit)
        if url and urlsplit(url).scheme in ('http','https'):c.execute('INSERT INTO research_citations(id,document_id,url,data) VALUES(%s,%s,%s,%s)',(db.uid(),did,url,db.Jsonb(cit)))
    from wi_corpus_quality import gate_document
    gate_document(row['id'],c)
    from wi_reference_index import index_document
    index_document(row,c)
    return row


def run_batch(job):
    p=job['payload'];rid=p['run_id'];count=0
    with db.connection() as c:
        frozen=c.execute('SELECT analyzer_version FROM research_runs WHERE id=%s',(rid,)).fetchone()
        if not frozen or frozen['analyzer_version']!=version():raise ValueError('Analyzer version changed; preserve this checkpoint and create a new versioned reclassification run')
        items=c.execute('SELECT * FROM research_index_items WHERE run_id=%s AND ordinal>=%s AND ordinal<%s ORDER BY ordinal FOR UPDATE',(rid,p['start'],p['start']+p['batch_size'])).fetchall()
        for entry in items:
            if entry['status']=='COMPLETED':continue
            row=index_item(entry['payload'],c)
            c.execute("UPDATE research_index_items SET status='COMPLETED',document_id=%s,processed_at=now() WHERE id=%s",(row['id'],entry['id']));count+=1
        counts=c.execute("SELECT count(*) FILTER(WHERE status='COMPLETED') completed,count(*) total FROM research_index_items WHERE run_id=%s",(rid,)).fetchone()
        complete=counts['completed']==counts['total']
        c.execute("UPDATE research_runs SET processed=GREATEST(processed,%s),status=CASE WHEN status='COMPLETED' THEN status ELSE %s END,finished_at=CASE WHEN %s THEN now() ELSE finished_at END WHERE id=%s",(counts['completed'],'COMPLETED' if complete else 'RUNNING',complete,rid))
    return {'run_id':rid,'indexed':count,'processed':counts['completed'],'total':counts['total'],'network_requests':0,'new_fulltexts':0}


def enqueue_article(article_id):
    row=db.one('SELECT id,version,content_hash FROM articles WHERE id=%s AND duplicate_of IS NULL',(article_id,))
    if row:return db.enqueue('research_index',{'article_id':row['id'],'version':row['version'],'channel_id':'local_processing'},'research-index:'+row['id']+':'+str(row['version'])+':'+row['content_hash']+':'+version())


def run_index(job):
    if job['payload'].get('lead_id'):
        lead=db.one('SELECT * FROM article_leads WHERE id=%s',(job['payload']['lead_id'],))
        if not lead:return {'source_missing':True,'network_requests':0}
        item=_lead_input(lead)
        with db.connection() as c:result=index_item(item,c)
        return {'document_id':result['id'],'metadata_only':result['metadata_only'],
            'source_precedence_applied':not result['metadata_only'],
            'incoming_lead_id':lead['id'],'incoming_source_hash':item['source_hash'],
            'incoming_observation_id':item.get('search_observation_id'),
            'metadata_observation_retained':True,'network_requests':0,'new_fulltexts':0}
    row=db.one('SELECT * FROM articles WHERE id=%s AND duplicate_of IS NULL',(job['payload']['article_id'],))
    if not row:return {'source_missing_or_alias':True,'network_requests':0}
    item=_article_input(row)
    with db.connection() as c:result=index_item(item,c)
    return {'document_id':result['id'],'metadata_only':result['metadata_only'],'network_requests':0,'new_fulltexts':0}


def _lead_input(lead):
    from wi_article_quality import url_key
    provider=lead.get('metadata') or {}
    provider_id=provider.get('provider_observation_id')
    identity=[lead['id'],lead['last_observation_id'],lead['title'],lead['snippet'],version()]
    if provider_id:identity.append(provider_id)
    return {'identity_key':url_key(lead['url']),'source_article_id':None,'source_version':None,'source_lead_id':lead['id'],
        'source_hash':digest(identity),
        'provider_observation_id':provider_id,'provider_batch_id':provider.get('provider_batch_id'),
        'source_kind':lead['source_kind'],'metadata_only':True,'body_complete':False,
        'record_type':(__import__('wi_article_search').normalize_result({'url':lead['url'],'title':lead['title']}) or {}).get('record_type','UNCLASSIFIED_PAGE'),
        'document':{'title':lead['title'],'url':lead['url'],'summary':lead['snippet'],'publisher':lead['account_name_hint'],
        'published_at':lead['published_at']},'search_observation_id':lead['last_observation_id']}


def schedule_incremental(limit=20):
    rows=db.rows('''SELECT a.id FROM articles a WHERE a.duplicate_of IS NULL AND NOT EXISTS
        (SELECT 1 FROM research_documents r WHERE r.source_article_id=a.id AND r.source_version=a.version AND r.analyzer_version=%s)
        ORDER BY a.analysis_allowed DESC,a.collected_at DESC LIMIT %s''',(version(),limit))
    queued=sum(bool(enqueue_article(r['id'])) for r in rows)
    leads=db.rows('''SELECT l.* FROM article_leads l WHERE NOT EXISTS (SELECT 1 FROM research_documents r
        WHERE r.source_lead_id=l.id AND (r.provenance->>'search_observation_id') IS NOT DISTINCT FROM l.last_observation_id
        AND (r.provenance->>'provider_observation_id') IS NOT DISTINCT FROM (l.metadata->>'provider_observation_id')
        AND r.analyzer_version=%s)
        ORDER BY l.last_seen_at DESC LIMIT %s''',(version(),limit))
    for lead in leads:
        p=_lead_input(lead)
        db.enqueue('research_index',{'lead_id':lead['id'],'channel_id':'local_processing'},'research-lead:'+lead['id']+':'+p['source_hash']);queued+=1
    return {'queued':queued,'network_requests':0}


# OFFSET 0 is an optimizer boundary after revision selection; it removes no rows.
CURRENT='''WITH chosen AS MATERIALIZED (SELECT DISTINCT ON (r.identity_key) r.id
 FROM research_documents r LEFT JOIN articles a ON a.id=r.source_article_id
 WHERE (a.id IS NULL OR a.duplicate_of IS NULL)
 AND NOT (r.metadata_only AND r.source_article_id IS NULL AND EXISTS (
   SELECT 1 FROM article_aliases known JOIN research_documents represented ON represented.source_article_id=known.article_id
   WHERE known.url=r.url))
 ORDER BY r.identity_key,r.body_complete DESC,COALESCE((regexp_match(r.analyzer_version,'([0-9]+)[.]([0-9]+)$'))::int[],ARRAY[0,0]) DESC,r.revision DESC),
 current AS (SELECT r.* FROM cq_active_documents r JOIN chosen ON chosen.id=r.id OFFSET 0) '''
SEARCH_EXPR="COALESCE(NULLIF(search_text,''),title||' '||analysis::text)"


def topic_terms(topic):
    from wi_research_search import related_topics
    terms=related_topics(topic)
    result=[]
    for term in terms:
        result.extend(re.split(r'与|及',term))
    if 'RSI模型自进化' in terms:result+=['RSI','self-improv','synthetic data','verifier','reward model','harness','automated research','parameter update']
    if 'AI算力' in terms:result+=['GPU','inference optim','data center','token cost','power supply','AI芯片']
    return list(dict.fromkeys(x for x in result if x))


def _where(filters):
    terms=[];args=[]
    for key,value in filters.items():
        if value in (None,''):continue
        if key=='topic':
            expanded=topic_terms(str(value));terms.append(SEARCH_EXPR+' ~* %s');args.append('|'.join((r'(?<![A-Za-z0-9])'+re.escape(term)+r'(?![A-Za-z0-9])') if term.lower() in ('rsi','gpu') else re.escape(term) for term in expanded))
        elif key=='track':
            if value not in ('industry','startup'):raise ValueError('track必须industry或startup')
            terms.append('industry_relevant' if value=='industry' else 'startup_relevant')
        elif key in ('q','institution','author','company','paper','source','technology_route','topic','sector','category'):
            col={'institution':'publisher','author':'author','source':'url','technology_route':'technology_routes::text','topic':'topics::text','sector':'domains::text','category':'article_types::text'}.get(key,SEARCH_EXPR)
            terms.append(col+' ILIKE %s');args.append('%'+str(value)+'%')
        elif key in ('published_after','published_before'):
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(value)):raise ValueError('日期必须YYYY-MM-DD')
            terms.append('published_at IS NOT NULL AND substring(published_at,1,10)'+('>=' if key=='published_after' else '<=')+'%s');args.append(str(value))
        elif key=='data_year':terms.append('EXISTS(SELECT 1 FROM cq_active_observations o WHERE o.document_id=current.id AND o.data_year=%s)');args.append(int(value))
        elif key=='verification_status':
            if value=='UNVERIFIED':terms.append("NOT EXISTS(SELECT 1 FROM cq_active_verification_links v JOIN cq_active_observations o ON o.id=v.observation_id WHERE o.document_id=current.id AND v.status='VERIFIED')")
            else:terms.append('EXISTS(SELECT 1 FROM cq_active_verification_links v JOIN cq_active_observations o ON o.id=v.observation_id WHERE o.document_id=current.id AND v.status=%s)');args.append(value)
    return (' WHERE '+' AND '.join(terms) if terms else ''),args


def documents(limit=50,offset=0,**filters):
    if not 1<=limit<=200 or offset<0:raise ValueError('分页超出范围')
    where,args=_where(filters)
    with db.connection() as c:
        total=c.execute(CURRENT+'SELECT count(*) n FROM current'+where,args).fetchone()['n']
        rows=c.execute(CURRENT+'''SELECT id,identity_key,title,url,publisher,author,published_at,source_kind,record_type,metadata_only,body_complete,article_types,domains,topics,technology_routes,industry_relevant,startup_relevant,source_article_id,source_version,source_lead_id,source_hash,analysis->'tracks' AS tracks,'UNVERIFIED' AS verification_status FROM current'''+where+' ORDER BY created_at DESC,id LIMIT %s OFFSET %s',(*args,limit,offset)).fetchall()
        from wi_source_attribution import attach_sources
        rows=attach_sources(rows,conn=c)
    return {'items':rows,'total':total,'limit':limit,'offset':offset}


def detail(document_id):
    row=db.one('SELECT * FROM research_documents WHERE id=%s',(document_id,))
    if not row:raise LookupError('研究记录不存在')
    row['observations']=db.rows('SELECT * FROM cq_active_observations WHERE document_id=%s ORDER BY id',(document_id,))
    with db.connection() as c:
        formal_quantity_ids={r['observation_id'] for r in c.execute('SELECT q.observation_id FROM cq_active_claims q JOIN cq_active_quantities n ON n.research_id=q.research_id WHERE q.document_id=%s',(document_id,)).fetchall()}
        quantity_states={r['observation_id']:r for r in c.execute("SELECT q.observation_id,s.quality_status,s.reason_code,s.reason FROM rq_claims q JOIN corpus_record_state s ON s.record_type='QUANTITY' AND s.record_id=q.research_id WHERE q.document_id=%s",(document_id,)).fetchall()}
    for observation in row['observations']:
        if 'raw_value' in observation['data']:
            observation['quantitative_quality']=quantity_states.get(observation['id'],{'quality_status':'NOT_REVIEWED','reason_code':'NOT_REVIEWED','reason':'数值尚未进入正式研究数据集合'})
            observation['formal_quantitative_record']=observation['id'] in formal_quantity_ids
    row['citation_candidates']=db.rows('SELECT * FROM cq_active_citations WHERE document_id=%s ORDER BY id',(document_id,))
    row['verification_links']=db.rows('SELECT v.* FROM cq_active_verification_links v JOIN cq_active_observations o ON o.id=v.observation_id WHERE o.document_id=%s ORDER BY v.created_at',(document_id,))
    from wi_corpus_quality import quality_state
    row['quality']=quality_state('DOCUMENT',document_id)
    row['quality_status']=row['quality']['quality_status']
    row['source_document']=None
    # Do not re-emit cleaned observations from stale analysis.fields fallback.
    if isinstance(row.get('analysis'),dict):
        row['analysis']=dict(row['analysis'])
        row['analysis']['fields']={}
        row['analysis']['observations']=[]
        row['analysis']['quantitative_observations']=[]
        row['analysis']['citation_candidates']=row['citation_candidates']
        for observation in row['observations']:
            is_numeric='raw_value' in observation['data']
            if is_numeric and not observation.get('formal_quantitative_record'):continue
            row['analysis']['fields'].setdefault(observation['field'],[]).append(observation)
            row['analysis']['quantitative_observations' if is_numeric else 'observations'].append(observation)
    if row['source_article_id'] and row['body_complete']:
        doc=db.one('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(row['source_article_id'],row['source_version']))
        row['source_document']=doc['document'] if doc else None
    from wi_source_attribution import attach_sources
    return attach_sources([row])[0]


def overview():
    from wi_industry_research import ARTICLE_TYPES
    with db.connection() as c:
        counts=c.execute(CURRENT+'''SELECT count(*) unique_documents,count(*) FILTER(WHERE record_type IN ('ARTICLE','ARTICLE_LEAD')) unique_articles,count(*) FILTER(WHERE body_complete) fulltext_documents,count(*) FILTER(WHERE body_complete AND record_type IN ('ARTICLE','ARTICLE_LEAD')) fulltext_article_documents,count(*) FILTER(WHERE body_complete AND record_type NOT IN ('ARTICLE','ARTICLE_LEAD')) fulltext_resource_documents,count(*) FILTER(WHERE metadata_only) metadata_only_documents,count(*) FILTER(WHERE industry_relevant AND body_complete) industry_relevant_fulltext,count(*) FILTER(WHERE industry_relevant AND metadata_only) industry_relevant_candidates,count(*) FILTER(WHERE startup_relevant AND body_complete) startup_relevant_fulltext,count(*) FILTER(WHERE startup_relevant AND metadata_only) startup_relevant_candidates FROM current''').fetchone()
        grouped=c.execute(CURRENT+"SELECT label->>'code' code,count(DISTINCT current.id) unique_documents,count(DISTINCT current.id) FILTER(WHERE body_complete) fulltext_documents,count(DISTINCT current.id) FILTER(WHERE metadata_only) metadata_candidates FROM current CROSS JOIN LATERAL jsonb_array_elements(article_types) label GROUP BY label->>'code'").fetchall()
        by_code={row['code']:row for row in grouped}
        categories=[{'code':code,'label':label,**{key:by_code.get(code,{}).get(key,0) for key in
            ('unique_documents','fulltext_documents','metadata_candidates')}} for code,label in ARTICLE_TYPES.items()]
    numeric=db.one(CURRENT+"SELECT count(*) n FROM current WHERE EXISTS(SELECT 1 FROM cq_active_observations o WHERE o.document_id=current.id AND o.data ? 'raw_value')")['n']
    reliable=db.one(CURRENT+"SELECT count(*) n FROM current WHERE EXISTS(SELECT 1 FROM cq_active_observations o JOIN cq_active_verification_links v ON v.observation_id=o.id WHERE o.document_id=current.id AND o.data ? 'raw_value' AND v.status='VERIFIED' AND v.relation='SUPPORTS')")['n']
    verified=db.one(CURRENT+"SELECT count(*) n FROM current WHERE EXISTS(SELECT 1 FROM cq_active_observations o WHERE o.document_id=current.id) AND NOT EXISTS(SELECT 1 FROM cq_active_observations o WHERE o.document_id=current.id AND NOT EXISTS(SELECT 1 FROM cq_active_verification_links v WHERE v.observation_id=o.id AND v.status='VERIFIED' AND v.relation='SUPPORTS'))")['n']
    return {**counts,'category_counts':categories,'reported_quantitative_documents':numeric,'reliable_quantitative_documents':reliable,'key_facts_verified_documents':verified,'quantitative_status':'Quote/numeric extraction is not independent factual verification','pending_runs':db.rows("SELECT * FROM research_runs WHERE status<>'COMPLETED' ORDER BY created_at DESC"),'latest_runs':db.rows('SELECT * FROM research_runs ORDER BY created_at DESC LIMIT 10'),'analyzer_version':version(),'multi_label_counts_are_not_additive':True,'source_articles_not_modified':True}


def topics():
    groups={}
    for row in db.rows(CURRENT+'SELECT id,topics,technology_routes,domains FROM current WHERE industry_relevant'):
        for item in row['topics']+row['domains']:
            code=(item.get('code') or item.get('topic') or item.get('label')) if isinstance(item,dict) else str(item)
            if not code:continue
            group=groups.setdefault(code,{'topic':code,'document_ids':[],'unique_documents':0})
            if row['id'] not in group['document_ids']:group['document_ids'].append(row['id']);group['unique_documents']+=1
    from wi_research_search import TOPIC_FAMILIES
    families=[]
    for name,children in TOPIC_FAMILIES.items():
        where,args=_where({'topic':name,'track':'industry'})
        ids=db.rows(CURRENT+'SELECT id FROM current'+where,args)
        families.append({'topic':name,'related_topics':list(children),'document_ids':[x['id'] for x in ids],'unique_documents':len(ids),'relation_type':'RULE_BASED_TOPIC_ASSOCIATION_NOT_CAUSAL_FACT'})
    return {'items':sorted(groups.values(),key=lambda r:(-r['unique_documents'],r['topic'])),'families':families,'conflicting_views_preserved':True}


def queue_verification(observation_id,url):
    from wi_acquisition import canonical_url
    url=canonical_url(url);key='research-verify:'+observation_id+':'+digest(url)
    with db.connection() as c:
        c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(key,))
        old=c.execute('SELECT * FROM jobs WHERE dedupe_key=%s',(key,)).fetchone()
        if old:return old
        if not c.execute('SELECT id FROM cq_active_observations WHERE id=%s',(observation_id,)).fetchone():raise LookupError('观察不存在')
        rid=db.uid()
        c.execute("INSERT INTO quality_runs(id,status,agent_version,window_start,window_end,parameters) VALUES(%s,'QUEUED',%s,now()-interval '1 second',now(),%s)",
            (rid,'industry-evidence-1.0',db.Jsonb({'purpose':'industry_citation_read','observation_id':observation_id})))
        payload={'observation_id':observation_id,'url':url,'quality_run_id':rid,'channel_id':'verification_reads'}
        return c.execute("INSERT INTO jobs(id,kind,payload,dedupe_key,channel_id) VALUES(%s,'research_verify',%s,%s,'verification_reads') RETURNING *",(db.uid(),db.Jsonb(payload),key)).fetchone()


def _source_stage(run_id,status,counts):
    return db.one("UPDATE quality_runs SET status=%s,counts=%s,finished_at=CASE WHEN %s='RUNNING' THEN NULL ELSE now() END WHERE id=%s AND parameters->>'purpose'='industry_citation_read' RETURNING id",
        (status,db.Jsonb(counts),status,run_id))


def run_verification(job):
    from wi_verification_net import read_source
    p=job['payload'];rid=p['quality_run_id']
    _source_stage(rid,'RUNNING',{'phase':'source_read','fact_verified':False})
    try:
        source=read_source(rid,p['url']);status='SOURCE_ACCESSED_PENDING_REVIEW' if source['access_status']=='READ' else source['access_status']
        row=db.one('INSERT INTO research_verification_links(id,observation_id,source_id,status,job_id,evidence) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *',
            (db.uid(),p['observation_id'],source['id'],status,job['id'],db.Jsonb({'http_status':source['http_status'],'text_hash':source['text_hash'],'access_status':source['access_status']})))
        _source_stage(rid,'COMPLETED',{'phase':'source_read_completed','source_id':source['id'],'access_status':source['access_status'],'fact_verified':False})
        return {'verification_link_id':row['id'],'source_id':source['id'],'verification_status':status,'fact_verified':False}
    except Exception as exc:
        _source_stage(rid,'FAILED',{'phase':'source_read_failed_or_paused','error_type':type(exc).__name__,'job_checkpoint_preserved':True,'fact_verified':False})
        raise


def record_evidence(observation_id,source_id,paragraph_id,quote,relation,reason):
    if relation not in ('SUPPORTS','CONFLICTS') or not reason.strip():raise ValueError('需要SUPPORTS/CONFLICTS及比较口径的说明')
    source=db.one('SELECT * FROM verification_sources WHERE id=%s',(source_id,))
    if not source or source['access_status']!='READ' or source['http_status']!=200:raise ValueError('需要真实已读取成功来源')
    proof=source['document'].get('access_proof',{})
    if proof.get('method') not in ('runtime_http','web_tool'):raise ValueError('来源缺实际访问凭证')
    paragraph=next((p for p in source['document'].get('paragraphs',[]) if str(p.get('id'))==str(paragraph_id)),None)
    if not paragraph or not quote or quote not in paragraph['text']:raise ValueError('引句必须精确存在于已存来源段落')
    observation=db.one('SELECT o.*,d.url FROM cq_active_observations o JOIN research_documents d ON d.id=o.document_id WHERE o.id=%s',(observation_id,))
    if not observation:raise LookupError('观察不存在')
    if urlsplit(source['url']).hostname==urlsplit(observation['url']).hostname:raise ValueError('原站自身不能作为独立交叉核验')
    return db.one('''INSERT INTO research_verification_links(id,observation_id,source_id,status,relation,quote,paragraph_id,reason,evidence) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',(db.uid(),observation_id,source_id,'AGENT_REVIEWED_SUPPORT' if relation=='SUPPORTS' else 'CONFLICT',relation,quote,str(paragraph_id),reason,db.Jsonb({'source_text_hash':source['text_hash'],'access_proof':proof,'not_automatically_fully_verified':True})))


def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['enqueue','overview','drain']);p.add_argument('--run-id');a=p.parse_args()
    if a.command=='enqueue':result=create_reclassification()
    elif a.command=='overview':result=overview()
    else:
        if not a.run_id:raise ValueError('--run-id required')
        import wi_worker as worker
        while True:
            job=db.one("""UPDATE jobs SET status='running',attempts=attempts+1,worker_token=%s,lease_until=now()+interval '5 minutes',updated_at=now()
              WHERE id=(SELECT id FROM jobs WHERE kind='research_reclassify' AND payload->>'run_id'=%s
                AND status IN ('queued','retry_wait') AND NOT paused AND attempts<max_attempts AND available_at<=now()
                ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *""",(worker.WORKER_TOKEN,a.run_id))
            if not job:break
            worker.run_job(job)
        result=db.one('SELECT * FROM research_runs WHERE id=%s',(a.run_id,))
    print(json.dumps(result,ensure_ascii=False,default=str))
if __name__=='__main__':main()

"""Durable authorized-feed bridge; upstream SQLite remains a tool cache."""
from __future__ import annotations
import hashlib,json,sqlite3
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit
import wi_db as db
from wi_reference_access import ReferenceError,consume_refresh_budget
from wi_wechat_agent_kit import RUNTIME,_safe_url
BATCH_SIZE=20
MAX_BODY=1000000
KIND='reference_feed_sync'

def _json(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,default=str,separators=(',',':'))
def _hash(v):return hashlib.sha256(_json(v).encode()).hexdigest()
def _jb(v):return db.Jsonb(json.loads(_json(v)))
def _error(code,message):
    e=ReferenceError(code,message,403);e.stop_requests=True;return e

def _source(source_id,require_authorized=True):
    if not isinstance(source_id,str) or not 1<=len(source_id)<=100:raise ValueError('Invalid existing source ID')
    row=db.one('SELECT id,name,kind,url,capabilities,store_content,enabled FROM sources WHERE id=%s',(source_id,))
    if not row:raise _error('FEED_SOURCE_NOT_FOUND','Existing feed source was not found')
    caps=row.get('capabilities') or {}
    if require_authorized and (not row['enabled'] or row['kind'] not in ('rss','authorized_api') or caps.get('feed_verified') is not True or caps.get('subscription_authorized') is not True):
        raise _error('FEED_AUTHORIZATION_REQUIRED','An enabled verified feed with explicit subscription authorization is required')
    return row

def _storage_allowed(source):
    caps=source.get('capabilities') or {}
    return bool(source.get('enabled') and source.get('store_content') and caps.get('subscription_authorized') is True and caps.get('content_storage_authorized') is True and str(caps.get('content_storage_rights_basis') or '').strip())

def _checkpoint(jid,patch):
    return db.one('UPDATE reference_jobs SET checkpoint=checkpoint || %s WHERE job_id=%s RETURNING checkpoint',(_jb(patch),jid))['checkpoint']

def enqueue_feed_sync(client,request_id,source_id,idempotency_key=None):
    source=_source(source_id)
    if not _storage_allowed(source):raise _error('FEED_STORAGE_AUTHORIZATION_REQUIRED','Upstream sync stores bodies in its cache; explicit body storage permission and rights basis are required')
    if 'refresh' not in client.get('scopes',[]):raise _error('SCOPE_REQUIRED','Feed sync requires refresh scope')
    if idempotency_key is not None and (not isinstance(idempotency_key,str) or not 1<=len(idempotency_key)<=128):raise ValueError('Invalid idempotency key')
    signature=_hash({'source_id':source_id,'source_revision':_hash(source['url'])})
    key='reference-feed:'+_hash([client['client_id'],idempotency_key or [signature,datetime.now(timezone.utc).strftime('%Y%m%d%H')]])
    with db.connection() as c:
        c.execute("SET LOCAL lock_timeout='2s'");c.execute("SET LOCAL statement_timeout='12s'")
        c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('reference-client:'+client['client_id'],))
        prior=c.execute('SELECT id,status,payload FROM jobs WHERE dedupe_key=%s',(key,)).fetchone()
        if prior:
            if prior['payload'].get('parameters_sha256')!=signature:raise ReferenceError('IDEMPOTENCY_CONFLICT','Key was already used for a different feed',409)
            return {'job_id':prior['id'],'status':prior['status'],'reused':True}
        from wi_reference_refresh import PENDING
        pending=c.execute('SELECT count(*) n FROM reference_jobs r JOIN jobs j ON j.id=r.job_id WHERE r.client_id=%s AND j.status=ANY(%s)',(client['client_id'],list(PENDING))).fetchone()['n']
        if pending>=3:raise ReferenceError('PENDING_LIMIT','There are already three pending reference jobs',429)
        consume_refresh_budget(client,conn=c)
        jid=db.uid();payload={'source_id':source_id,'client_id':client['client_id'],'request_id':request_id,'parameters_sha256':signature,'source_revision':_hash(source['url']),'channel_id':'authorized_rss','host':urlsplit(source['url']).hostname}
        c.execute("INSERT INTO jobs(id,kind,payload,dedupe_key,max_attempts,channel_id,channel_scope,source_id) VALUES(%s,%s,%s,%s,2,'authorized_rss',%s,%s)",(jid,KIND,_jb(payload),key,payload['host'],source_id))
        c.execute('INSERT INTO reference_jobs(job_id,client_id,request_id,query,topics,checkpoint) VALUES(%s,%s,%s,%s,%s,%s)',(jid,client['client_id'],request_id,'Authorized feed: '+source['name'],_jb([]),_jb({'phase':'QUEUED','source_id':source_id})))
    return {'job_id':jid,'status':'queued','reused':False,'new_articles':0,'new_complete_bodies':0,'note':'Queued only; no source request or new article has occurred.'}

def _cache_page(subscription_id,connector_id,after_id='',include_body=True):
    cache=(RUNTIME/'cache/wechat-agent.sqlite').resolve()
    if not cache.is_relative_to((RUNTIME/'cache').resolve()) or not cache.is_file():raise ValueError('Pinned tool cache is unavailable')
    with sqlite3.connect(cache.as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row;c.execute('PRAGMA query_only=ON')
        sub=c.execute('SELECT connector_id FROM subscriptions WHERE id=?',(subscription_id,)).fetchone()
        if not sub or sub['connector_id']!=connector_id:raise ValueError('Sync run connector does not match its subscription')
        rows=c.execute('''SELECT a.id,a.title,a.author,a.summary,a.published_at,a.canonical_url,a.content_hash,
          CASE WHEN ? AND length(COALESCE(a.content_html,''))<=? THEN a.content_html END content_html,
          CASE WHEN ? AND length(COALESCE(a.content_markdown,''))<=? THEN a.content_markdown END content_markdown,
          length(COALESCE(a.content_html,''))+length(COALESCE(a.content_markdown,'')) source_content_length
          FROM articles a WHERE a.id>? AND EXISTS(SELECT 1 FROM article_sources s WHERE s.article_id=a.id AND s.connector_id=?)
          ORDER BY a.id LIMIT ?''',(include_body,MAX_BODY,include_body,MAX_BODY,after_id,connector_id,BATCH_SIZE+1)).fetchall()
        return [dict(r) for r in rows[:BATCH_SIZE]],len(rows)>BATCH_SIZE

def _document(item,source,receipt,store_body=True):
    from bs4 import BeautifulSoup
    from wi_acquisition import parse_document,canonical_url
    link=_safe_url(item.get('canonical_url'))
    if not link or urlsplit(link).scheme!='https':raise ValueError('Feed item has no acceptable HTTPS public URL')
    link=canonical_url(link);text=''
    if store_body:
        if item.get('content_html'):
            soup=BeautifulSoup(item['content_html'],'html.parser')
            for node in soup.select('script,style,noscript,nav,footer,form'):node.decompose()
            text=soup.get_text('\n',strip=True)
        elif item.get('content_markdown'):text=item['content_markdown']
    if text.strip():
        doc=parse_document(text,link,source_kind='authorized_feed',format='text',title=item.get('title') or '')
        if doc['integrity_status']=='ACCESS_RESTRICTED':text=''
    if not text.strip():
        doc={'url':link,'title':item.get('title') or link,'source_kind':'authorized_feed','markdown':'','html':'','paragraphs':[],'assets':[],'links':[],
             'content_hash':hashlib.sha256(b'').hexdigest(),'integrity_checks':{}}
    doc.update(publisher=source['name'],author=item.get('author'),published_at=item.get('published_at'),summary=item.get('summary') or '',
               integrity_status='PARTIAL_CONTENT' if text.strip() else 'TITLE_ONLY',analysis_allowed=False,acquisition_method='authorized_feed_sync')
    doc['metadata']={'provider':'wechat_agent_kit','acquisition_method':'authorized_feed_sync','actual_fetch_url':_safe_url(source['url']),
      'feed_source_id':source['id'],'feed_upstream_article_id':item['id'],'upstream_content_sha256':item.get('content_hash'),
      'reference_body_read':False,'reference_export_allowed':False,'body_complete':False,'content_storage_allowed':bool(store_body),
      'record_type':'ARTICLE' if text.strip() else 'ARTICLE_LEAD','search_snippet_is_not_body':not bool(text.strip()),
      'acquisition_source_type':'AUTHORIZED_FEED','tool_receipt':receipt,'full_body_independently_checked':False}
    doc['integrity_checks']={**doc.get('integrity_checks',{}),'scope':'authorized_feed_text_only','full_body_independently_checked':False}
    return doc


def _existing(document):
    return db.one("""SELECT id,analysis_allowed,integrity_status,source_kind,
      length(COALESCE(document->>'markdown','')) body_length FROM articles
      WHERE duplicate_of IS NULL AND (url=%s OR id IN(SELECT article_id FROM article_aliases WHERE url=%s)
        OR(content_hash=%s AND source_kind='authorized_feed' AND title=%s))
      ORDER BY analysis_allowed DESC,collected_at LIMIT 1""",
      (document['url'],document['url'],document['content_hash'],document['title']))

def _continuation(owner,job,checkpoint,after_id):
    payload={**job['payload'],'channel_id':'local_processing','host':'','local_only':True}
    key='reference-feed-page:'+_hash([checkpoint['sync_response']['sync_run_id'],owner['client_id'],after_id])
    next_checkpoint={'phase':'SYNC_RECORDED','source_id':payload['source_id'],'subscription_id':checkpoint['subscription_id'],
      'sync_response':checkpoint['sync_response'],'after_id':after_id,'root_job_id':checkpoint.get('root_job_id') or job['id']}
    with db.connection() as c:
        queued=c.execute("""INSERT INTO jobs(id,kind,payload,dedupe_key,max_attempts,channel_id,channel_scope,source_id)
          VALUES(%s,%s,%s,%s,2,'local_processing','',%s)
          ON CONFLICT(dedupe_key) DO UPDATE SET dedupe_key=EXCLUDED.dedupe_key RETURNING id,status""",
          (db.uid(),KIND,_jb(payload),key,payload['source_id'])).fetchone()
        c.execute("""INSERT INTO reference_jobs(job_id,client_id,request_id,query,topics,checkpoint)
          VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(job_id) DO NOTHING""",
          (queued['id'],owner['client_id'],owner['request_id'],owner['query'],_jb([]),_jb(next_checkpoint)))
    return queued['id']

def run_feed_sync(job):
    from wi_reference_refresh import _authorize_external
    from wi_wechat_agent_kit import sync_authorized_feed
    from wi_industry_store import enqueue_article
    owner=db.one('SELECT * FROM reference_jobs WHERE job_id=%s',(job['id'],))
    if not owner or owner['client_id']!=job['payload']['client_id']:raise ValueError('Feed job ownership is missing')
    cp=owner.get('checkpoint') or {}
    if cp.get('phase')=='FINISHED':return cp['result']
    source=_source(job['payload']['source_id'],require_authorized=False)
    try:
        if not cp.get('sync_response'):
            source=_source(source['id'])
            if _hash(source['url'])!=job['payload']['source_revision']:raise _error('FEED_CONFIGURATION_CHANGED','Feed URL changed; submit a new explicitly authorized job')
            _authorize_external(owner)
            response=sync_authorized_feed(source['id'],subscription_id=cp.get('subscription_id'),
              progress_callback=lambda patch:_checkpoint(job['id'],patch))
            cp=_checkpoint(job['id'],{'phase':'SYNC_RECORDED','subscription_id':response['subscription_id'],'sync_response':response})
            # After a complete tool response, all remaining work is local and can
            # continue even when an unrelated network channel becomes blocked.
            db.one("""UPDATE jobs SET payload=payload || %s,channel_id='local_processing',channel_scope=''
              WHERE id=%s RETURNING id""",(_jb({'channel_id':'local_processing','host':'','local_only':True}),job['id']))
        response=cp['sync_response'];store_body=_storage_allowed(source)
        if not cp.get('snapshot_path'):
            rows,more=_cache_page(response['subscription_id'],response['connector_id'],cp.get('after_id',''),store_body)
            baseline={}
            for item in rows:
                try:
                    doc=_document(item,source,response['receipt'],store_body)
                    prior=_existing(doc);baseline[item['id']]=prior['id'] if prior else None
                except ValueError:baseline[item['id']]=None
            snapshot={'rows':rows,'has_more':more,'baseline':baseline,'source_id':source['id'],
                      'connector_id':response['connector_id'],'subscription_id':response['subscription_id']}
            encoded=_json(snapshot);sha=hashlib.sha256(encoded.encode()).hexdigest()
            folder=db.ROOT/'runtime/reference-feed'/job['id'];folder.mkdir(parents=True,exist_ok=True)
            path=folder/(sha+'.json')
            if not path.exists():
                with path.open('x',encoding='utf-8') as stream:stream.write(encoded)
            cp=_checkpoint(job['id'],{'phase':'IMPORT_PENDING','snapshot_path':str(path),'snapshot_sha256':sha,'processed':{},'rejected':{}})
        path=Path(cp['snapshot_path']).resolve()
        if not path.is_relative_to((db.ROOT/'runtime/reference-feed').resolve()):raise ValueError('Invalid feed checkpoint path')
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=cp['snapshot_sha256']:raise ValueError('Feed snapshot hash mismatch')
        snapshot=json.loads(raw);processed=dict(cp.get('processed') or {});rejected=dict(cp.get('rejected') or {})
        for item in snapshot['rows']:
            uid=item['id']
            if uid in processed or uid in rejected:continue
            try:
                doc=_document(item,source,response['receipt'],store_body)
            except ValueError as exc:
                rejected[uid]={'error':'INVALID_FEED_ITEM','reason':str(exc)}
                _checkpoint(job['id'],{'rejected':rejected});continue
            prior=_existing(doc)
            if prior and (prior['analysis_allowed'] or prior['body_length']>=len(doc.get('markdown',''))>0 or not doc.get('markdown')):
                saved=prior
            else:
                doc['metadata']['reference_feed_ingest_job_id']=job['id']
                saved=db.save_article(doc,job['id'])
                # save_article preserves existing source_kind on conflict; align
                # it only when this exact stored current version came from feed.
                corrected=db.one("""UPDATE articles SET source_kind='authorized_feed'
                  WHERE id=%s AND version=%s AND document->'metadata'->>'feed_source_id'=%s
                  AND document->'metadata'->>'acquisition_method'='authorized_feed_sync'
                  RETURNING id""",(saved['id'],saved.get('version'),source['id']))
            enqueue_article(saved['id'])
            created_here=db.one("SELECT EXISTS(SELECT 1 FROM article_versions WHERE article_id=%s AND version=1 AND document->'metadata'->>'reference_feed_ingest_job_id'=%s) owned",(saved['id'],job['id']))['owned']
            processed[uid]={'article_id':saved['id'],'new_article':bool(created_here),
                            'partial_body':bool(doc.get('markdown')) and not saved.get('analysis_allowed',False)}
            _checkpoint(job['id'],{'processed':processed,'last_upstream_article_id':uid,'phase':'IMPORTING'})
        ids={v['article_id'] for v in processed.values()}
        new_ids={v['article_id'] for v in processed.values() if v['new_article']}
        next_id=None
        if snapshot['has_more'] and snapshot['rows']:
            next_id=_continuation(owner,job,cp,snapshot['rows'][-1]['id'])
        result={'delivery_status':'PARTIAL','source_id':source['id'],'subscription_id':response['subscription_id'],
          'sync_run_id':response['sync_run_id'],'source_type':'AUTHORIZED_FEED','records_imported_or_reused':len(ids),
          'new_articles':len(new_ids),'new_article_ids':sorted(new_ids),'new_complete_bodies':0,
          'partial_body_records':sum(v['partial_body'] for v in processed.values()),'rejected_items':len(rejected),
          'continuation_job_id':next_id,'checkpoint':{'last_upstream_article_id':snapshot['rows'][-1]['id'] if snapshot['rows'] else cp.get('after_id'),
             'cursor_after':response.get('cursor_after'),'snapshot_sha256':cp['snapshot_sha256']},
          'count_basis':'Unique main-database article IDs whose immutable first version records this ingest job; tool articlesStored is not used.',
          'note':'Feed coverage only; stored partial feed text is neither full WeChat original nor verified factual evidence.'}
        _checkpoint(job['id'],{'phase':'FINISHED','result':result});return result
    except Exception as exc:
        from wi_channels import sanitize
        _checkpoint(job['id'],{'last_error_type':type(exc).__name__,'last_error':sanitize(str(exc)),
          'receipt':getattr(exc,'receipt',{}),'last_error_at':datetime.now(timezone.utc).isoformat()})
        if type(exc).__name__ in ('KitError','ReferenceError'):exc.stop_requests=True
        raise

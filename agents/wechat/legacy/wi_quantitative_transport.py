"""Actual public HTTP and immutable public archive proofs; no automatic fact decisions."""
from __future__ import annotations
import argparse,hashlib,inspect,io,json,re,sys
from collections import OrderedDict
from decimal import Decimal,ROUND_HALF_UP
from threading import RLock
from pathlib import Path
from datetime import datetime,timezone,timedelta
from urllib.parse import urlsplit,parse_qsl
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_channels as channels
import wi_acquisition as acquisition
import wi_verification_net as net
CAPTURE_METHOD='quantitative-public-http-v1'
PARSER_VERSION='quantitative-public-parser-1.0'
RAW_ROOT=ROOT/'runtime'/'quantitative-verification'
DEFAULT_RESPONSE_MAX_BYTES=12*1024*1024
PDF_RESPONSE_MAX_BYTES=32*1024*1024
_PARSED_CACHE=OrderedDict()
_PARSED_CACHE_LOCK=RLock()
PRIVATE=re.compile(r'password|secret|cookie|authorization|session|ticket|token|x-amz|signature|xsec|credential|api.?key|access.?key|^(?:sig|key)$',re.I)

def json_text(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,default=str,separators=(',',':'))
def sha(v):return hashlib.sha256(v if isinstance(v,bytes) else str(v).encode('utf-8')).hexdigest()
def now():return datetime.now(timezone.utc)
def canonical(value):
    value=str(value or '')
    p=urlsplit(value)
    if p.username or p.password or any(PRIVATE.search(k) for k,_ in parse_qsl(p.query,keep_blank_values=True)):
        raise ValueError('Credential-bearing URL is not a public verification source')
    return acquisition.canonical_url(value)

def _inside(path,base=RAW_ROOT):
    result=Path(path).resolve()
    if not result.is_relative_to(base.resolve()):raise ValueError('Receipt proof path outside D-disk capture root')
    return result

def _write_new(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        if path.read_bytes()!=data:raise ValueError('Never overwrite existing proof bytes')
        return
    with path.open('xb') as f:
        f.write(data);f.flush();__import__('os').fsync(f.fileno())

def parse_body(body,content_type,url):
    """Always hash actual bytes, but avoid parsing the identical 200-page PDF per claim."""
    key=(sha(body),str(content_type),url,PARSER_VERSION)
    with _PARSED_CACHE_LOCK:
        cached=_PARSED_CACHE.get(key)
        if cached is not None:_PARSED_CACHE.move_to_end(key)
    if cached is not None:return json.loads(cached[0]),cached[1]
    document,decoded_sha=_parse_body_uncached(body,content_type,url)
    serialized=json_text(document)
    with _PARSED_CACHE_LOCK:
        _PARSED_CACHE[key]=(serialized,decoded_sha)
        while len(_PARSED_CACHE)>16:_PARSED_CACHE.popitem(last=False)
    return json.loads(serialized),decoded_sha

def _parse_body_uncached(body,content_type,url):
    """Reproducible full saved bytes; cached only after a complete successful parse."""
    if re.search(rb'(?i)(?:X-Amz-(?:Credential|Security-Token)|X-Goog-Credential|Authorization:\s*Bearer)\s*(?:=|:|%3D)?',body):raise ValueError('Credential-bearing response not persisted; use a credential-free primary source')
    content_type=str(content_type or '').lower()
    if 'pdf' in content_type or body[:5]==b'%PDF-':
        from pypdf import PdfReader
        reader=PdfReader(io.BytesIO(body))
        if reader.is_encrypted:raise ValueError('Encrypted PDF requires its existing lawful authorization')
        if len(reader.pages)>500:raise ValueError('PDF over bounded parser limit; not truncated as complete')
        paras=[{'id':'page'+str(n+1),'page':n+1,'text':p.extract_text() or ''} for n,p in enumerate(reader.pages)]
        text='\n\n'.join(p['text'] for p in paras)
        if len(text.strip())<80:raise ValueError('PDF has no sufficient actual extractable text')
        return {'url':url,'title':'','paragraphs':paras,'text':text,'page_count':len(paras),'parser_version':PARSER_VERSION},sha(body)
    received_type=content_type
    inferred_html=not content_type.strip() and re.match(rb'(?is)^\s*(?:\xef\xbb\xbf)?\s*(?:<!doctype\s+html\b[^>]*>\s*)?<html\b',body[:2048]) is not None
    effective_type='text/html' if inferred_html else content_type
    if not any(k in effective_type for k in ('html','text/plain','xml')):raise ValueError('Unsupported public response type')
    decoded,_=acquisition.decode_public_text(body,effective_type)
    doc=net.text_document(decoded,url) if 'html' in effective_type else {'url':url,'title':'','paragraphs':[{'id':'p1','text':decoded}],'text':decoded}
    if inferred_html:
        # This derives a parser choice from the actual bytes. The HTTP receipt,
        # original header and prior failures remain unchanged.
        doc['response_type_evidence']={'received_content_type':received_type,'effective_parser_type':'text/html','inference_rule':'empty-mime-explicit-html-root-1.0','http_header_modified':False}
    if len(doc['text'].strip())<80:raise ValueError('Actual response has insufficient body text')
    failure=acquisition.failure_category(doc['text'][:700],200,url,True)
    if failure in ('AUTH_REQUIRED','ACCESS_RESTRICTED','AUTHORIZATION_REQUIRED','PAGE_DELETED'):
        error=channels.ChannelBlocked('verification_reads','AUTH_REQUIRED','Actual response requires authorized access',host=urlsplit(url).hostname)
        error.category=failure;raise error
    doc['parser_version']=PARSER_VERSION
    return doc,sha(decoded)

def _response_max_bytes(url):
    """Bound one public response by explicit URL suffix; quota and auth stay unchanged."""
    path=urlsplit(canonical(url)).path.lower()
    return PDF_RESPONSE_MAX_BYTES if path.endswith('.pdf') else DEFAULT_RESPONSE_MAX_BYTES

def _host_check(url):
    canonical(url)
    net.inherited_hold(url)
    host=(urlsplit(url).hostname or '').lower()
    platform='weread' if host=='weread.qq.com' or host.endswith('.weread.qq.com') else 'public_wechat' if host=='mp.weixin.qq.com' else None
    if platform:
        row=db.one("SELECT * FROM collection_channels WHERE channel_id=%s AND state IN ('AUTH_REQUIRED','RATE_LIMITED')",(platform,))
        if row:raise channels.ChannelBlocked('verification_reads',row['state'],'Existing official platform hold also applies to native verification',row.get('retry_at'),row.get('next_allowed_condition',''),host,admission_blocked=True)

def _event(receipt_id):
    return db.one("SELECT id FROM channel_events WHERE channel_id='verification_reads' AND evidence->>'qv_receipt_id'=%s ORDER BY id DESC LIMIT 1",(receipt_id,))

def _assert_task_lease(task):
    with db.connection() as c:
        current=c.execute('SELECT * FROM qv_source_tasks WHERE task_id=%s',(task['task_id'],)).fetchone()
        if not current or canonical(task.get('url'))!=current['url'] or task.get('run_id')!=current['run_id'] or current['status']!='RUNNING' or not current['worker_token'] or current['worker_token']!=task.get('worker_token') or current['lease_until']<=now() or not 1<=current['attempts']<=current['max_attempts']:
            raise ValueError('A current finite source-task lease is required before capture')

def _new_intent(task,mode,admission):
    _assert_task_lease(task)
    rid=db.uid();channel='verification_reads' if mode=='NEW_HTTP' else 'local_processing'
    db.one('''INSERT INTO qv_http_receipts(receipt_id,task_id,run_id,capture_method,parser_version,capture_mode,channel_id,requested_url,state,admission)
      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'ADMITTED',%s) RETURNING receipt_id''',
      (rid,task['task_id'],task['run_id'],CAPTURE_METHOD,PARSER_VERSION,mode,channel,canonical(task['url']),db.Jsonb(json.loads(json_text(admission)))))
    return rid

def _finish_files(receipt_id,task,body,content_type,final_url,mode,*,headers=None,original=None):
    doc,decoded_sha=parse_body(body,content_type,final_url)
    folder=RAW_ROOT/task['run_id']/receipt_id
    if original:body_path=Path(original['archive_path']).resolve()
    else:
        body_path=folder/'response.body';_write_new(body_path,body)
    body_sha=sha(body);text_sha=sha(doc['text'])
    envelope={'schema':CAPTURE_METHOD,'database_schema':db.SCHEMA,'receipt_id':receipt_id,'capture_mode':mode,'parser_version':PARSER_VERSION,
      'requested_url':canonical(task['url']),'final_url':canonical(final_url),'http_status':200,'content_type':content_type,
      'body_path':str(body_path),'body_sha256':body_sha,'decoded_sha256':decoded_sha,'parsed_text_sha256':text_sha,
      'captured_at':now().isoformat(),'document':doc,'original':original or {},
      'request_sent':mode=='NEW_HTTP','response_headers':{k:str(v)[:1000] for k,v in (headers or {}).items() if k.lower() in ('content-type','content-length','etag','last-modified','date')}}
    envelope_path=folder/'response-envelope.json';encoded=json_text(envelope).encode();_write_new(envelope_path,encoded)
    return {'doc':doc,'body_path':str(body_path),'body_sha':body_sha,'decoded_sha':decoded_sha,'text_sha':text_sha,
            'envelope_path':str(envelope_path),'envelope_sha':sha(encoded),'original':original or {}}

def _preserve_actual_response(receipt_id,task,raw,final_url):
    """Durable public response diagnostics before parsing; never a READ proof."""
    body=raw['body']
    if re.search(rb'(?i)(?:X-Amz-(?:Credential|Security-Token)|X-Goog-Credential|Authorization:\s*Bearer)\s*(?:=|:|%3D)?',body):
        raise ValueError('Credential-bearing response not persisted; use a credential-free primary source')
    folder=RAW_ROOT/task['run_id']/receipt_id
    body_path=folder/'response.body';_write_new(body_path,body)
    headers={k:str(v)[:1000] for k,v in (raw.get('headers') or {}).items() if k.lower() in ('content-type','content-length','etag','last-modified','date')}
    info={'receipt_id':receipt_id,'request_sent':True,'requested_url':canonical(task['url']),
      'final_url':canonical(final_url),'http_status':raw['status_code'],'response_type':raw['content_type'],
      'body_path':str(body_path),'body_sha256':sha(body),'body_bytes':len(body),
      'response_headers':headers,'actual_response_received':True,'parsed_successfully':False,
      'fact_verified':False,'recorded_at':now().isoformat()}
    _write_new(folder/'actual-response-diagnostics.json',json_text(info).encode())
    db.one("""UPDATE qv_http_receipts SET request_sent=true,final_url=%s,http_status=%s,response_type=%s,
      body_path=%s,body_sha256=%s WHERE receipt_id=%s AND state='ADMITTED' RETURNING receipt_id""",
      (canonical(final_url),raw['status_code'],raw['content_type'],str(body_path),sha(body),receipt_id))
    return info

def capture_http(task):
    """One admitted logical request, every redirect/robots hop still checks host holds."""
    _assert_task_lease(task)
    requested=canonical(task['url'])
    try:
        _host_check(requested)
        admitted=channels.consume_request('verification_reads',host=urlsplit(requested).hostname)
    except channels.ChannelBlocked as exc:
        # No HTTP was sent and no successful admission is implied. Preserve the
        # actual refusal immediately, rather than leaving a RUNNING lease.
        rid=_new_intent(task,'NEW_HTTP',{'channel_id':'verification_reads','admitted':False,'blocked_before_request':True})
        _capture_failure(task,rid,exc,False,response_received=False)
        return {'receipt_id':rid,'state':'BLOCKED','network_requests':0,'request_sent':False,'error_type':type(exc).__name__,'fact_verified':False}
    response_max_bytes=_response_max_bytes(requested)
    rid=_new_intent(task,'NEW_HTTP',{**admitted,'response_max_bytes':response_max_bytes,'response_size_policy':'explicit-pdf-32mib-v1'})
    response_received=False
    try:
        if 'admission_check' not in inspect.signature(acquisition.fetch_public).parameters:raise RuntimeError('Guarded redirect callback is required before native network capture')
        raw=acquisition.fetch_public(requested,respect_robots=True,timeout=24,max_bytes=response_max_bytes,admission_check=_host_check)
        response_received=True
        final=canonical(raw['url']);_host_check(final)
        if raw['status_code']!=200 or raw.get('transport_kind')!='validated_public_http':raise ValueError('Native proof requires the actual validated public HTTP200 transport')
        _preserve_actual_response(rid,task,raw,final)
        if acquisition.script_access_challenge(raw['body']):
            reason='Actual HTTP200 HTML access-control script interstitial; not the requested article/PDF, no script or challenge cookie executed'
            condition='Source must resume an ordinary authorized public response, or receive explicit authorized access; no automatic retry or challenge execution'
            channels.set_state('verification_reads','AUTH_REQUIRED',reason,
                evidence={'qv_receipt_id':rid,'http_status':200,'response_type':raw['content_type'],'response_sha256':sha(raw['body']),'request_sent':True,'restriction_category':'javascript_access_control'},
                host=urlsplit(final).hostname,next_allowed_condition=condition)
            error=channels.ChannelBlocked('verification_reads','AUTH_REQUIRED',reason,host=urlsplit(final).hostname,next_allowed_condition=condition)
            error.category='ACCESS_CONTROL_CHALLENGE';error.status_code=200;error.content_type=raw['content_type'];error.stage='actual_response_access_control'
            raise error
        saved=_finish_files(rid,task,raw['body'],raw['content_type'],final,'NEW_HTTP',headers=raw.get('headers'))
        channels.record_http_result('verification_reads',200,raw['content_type'],host=urlsplit(final).hostname,evidence={'qv_receipt_id':rid,'request_sent':True,'response_sha256':saved['body_sha']})
        event=_event(rid)
        if not event:raise RuntimeError('Actual HTTP result lacks its persisted channel event')
        db.one('''UPDATE qv_http_receipts SET state='READ',request_sent=true,final_url=%s,http_status=200,response_type=%s,completed_at=clock_timestamp(),
          body_path=%s,body_sha256=%s,decoded_sha256=%s,parsed_text_sha256=%s,envelope_path=%s,envelope_sha256=%s,channel_event_id=%s WHERE receipt_id=%s AND state='ADMITTED' RETURNING receipt_id''',
          (final,raw['content_type'],saved['body_path'],saved['body_sha'],saved['decoded_sha'],saved['text_sha'],saved['envelope_path'],saved['envelope_sha'],event['id'],rid))
        _task_read(task,rid)
        return {'receipt_id':rid,'state':'READ','capture_mode':'NEW_HTTP','network_requests':1,'fact_verified':False}
    except Exception as exc:
        stage=getattr(exc,'stage','')
        sent=True if response_received else False if getattr(exc,'admission_blocked',False) or stage=='robots_check' else True if getattr(exc,'status_code',None) is not None else None
        _capture_failure(task,rid,exc,sent,response_received=response_received)
        return {'receipt_id':rid,'state':'BLOCKED' if isinstance(exc,channels.ChannelBlocked) else 'READ_FAILED','error_type':type(exc).__name__,'fact_verified':False}

def _archive_origin(article_id,version,c):
    row=c.execute('SELECT article_id,version,content_hash,document FROM article_versions WHERE article_id=%s AND version=%s',(article_id,version)).fetchone()
    if not row:raise ValueError('Immutable archive article/version does not exist')
    doc=row['document'];meta=doc.get('metadata') or {};url=canonical(doc.get('url'))
    if doc.get('source_kind')=='manual' or meta.get('provider')=='manual_import' or meta.get('imported_filename'):raise ValueError('Manual/user-provided metadata is not external public HTTP acquisition proof')
    original=row
    if doc.get('acquisition_method')=='public_snapshot_reparse':
        import wi_article_quality as aq
        actual={'id':article_id,'url':url,'document':doc}
        sources=aq._load_source_versions([actual],c);proof=aq.validate_offline_source_response(actual,sources)
        if proof.get('verified') is not True:raise ValueError('Immutable public archive validation failed: '+str(proof.get('reason')))
        original=next(x for x in sources if x['version']==proof['source_version'] and x['article_id']==article_id)
        oldmeta=original['document'].get('metadata') or {}
    else:oldmeta=meta
    if original['document'].get('source_kind')=='manual' or oldmeta.get('imported_filename'):raise ValueError('Original archive version is a manual/user document, not actual external acquisition')
    if oldmeta.get('provider')!='public_url' or oldmeta.get('http_status')!=200 or oldmeta.get('content_storage_allowed') is not True:
        raise ValueError('Archive does not bind original authorized public HTTP200')
    if oldmeta.get('public_response_archive_scope')!='public_html_without_session_credentials; not_fulltext_success':raise ValueError('Archive was not produced by the public response recorder')
    path=Path(oldmeta.get('public_response_path') or '').resolve()
    if not path.is_relative_to((ROOT/'runtime/public-responses').resolve()) or not path.is_file():raise ValueError('Immutable public response file missing or outside public archive root')
    body=path.read_bytes()
    if sha(body)!=oldmeta.get('response_sha256'):raise ValueError('Immutable archived response SHA256 mismatch')
    observed=original['document'].get('collected_at')
    if not observed:raise ValueError('Original actual acquisition date is required')
    if canonical(original['document'].get('url'))!=url:raise ValueError('Original acquisition URL differs from immutable source')
    obs=c.execute("SELECT id FROM article_acquisition_observations WHERE article_id=%s AND actual_request_sent=true AND http_status=200 AND (evidence->>'response_sha256'=%s OR raw_evidence_path=%s) ORDER BY observed_at LIMIT 1",(article_id,sha(body),str(path))).fetchone()
    return {'article_id':article_id,'article_version':version,'content_hash':row['content_hash'],'document_hash':sha(json_text(doc)),
      'original_version':original['version'],'original_content_hash':original['content_hash'],'response_observed_at':str(observed),
      'archive_path':str(path),'response_sha256':sha(body),'url':url,'response_type':oldmeta.get('content_type') or 'text/html',
      'acquisition_observation_id':obs['id'] if obs else None,'observation_presence':'BOUND' if obs else 'NO_MATCHING_HISTORICAL_OBSERVATION',
      'proof_basis':'IMMUTABLE_ARTICLE_VERSION_AND_ACTUAL_PUBLIC_RESPONSE_BYTES'},body

def capture_archive(task,article_id,version):
    """Re-read existing lawful public bytes, preserving original date, with zero new HTTP."""
    _assert_task_lease(task)
    with db.connection() as c:original,body=_archive_origin(article_id,version,c)
    if canonical(task['url'])!=original['url']:raise ValueError('Source task URL does not match the immutable archive')
    rid=_new_intent(task,'IMMUTABLE_PUBLIC_ARCHIVE',{'network_requests':0,'request_sent':False,'scope':'reread_original_public_response'})
    try:
        saved=_finish_files(rid,task,body,original['response_type'],original['url'],'IMMUTABLE_PUBLIC_ARCHIVE',original=original)
        db.one('''UPDATE qv_http_receipts SET state='READ',request_sent=false,final_url=%s,http_status=200,response_type=%s,completed_at=clock_timestamp(),
          body_path=%s,body_sha256=%s,decoded_sha256=%s,parsed_text_sha256=%s,envelope_path=%s,envelope_sha256=%s,
          original_article_id=%s,original_article_version=%s,original_content_hash=%s,original_document_hash=%s,original_observed_at=%s,original_observation_id=%s
          WHERE receipt_id=%s AND state='ADMITTED' RETURNING receipt_id''',
          (original['url'],original['response_type'],saved['body_path'],saved['body_sha'],saved['decoded_sha'],saved['text_sha'],saved['envelope_path'],saved['envelope_sha'],article_id,version,original['content_hash'],original['document_hash'],original['response_observed_at'],original['acquisition_observation_id'],rid))
        _task_read(task,rid)
        return {'receipt_id':rid,'state':'READ','capture_mode':'IMMUTABLE_PUBLIC_ARCHIVE','network_requests':0,'original_observed_at':original['response_observed_at'],'fact_verified':False}
    except Exception as exc:
        _capture_failure(task,rid,exc,False)
        return {'receipt_id':rid,'state':'READ_FAILED','network_requests':0,'error_type':type(exc).__name__,'fact_verified':False}

def _task_read(task,rid):
    db.one("UPDATE qv_source_tasks SET status='READ_PENDING_REVIEW',receipt_id=%s,lease_until=NULL,worker_token=NULL,last_error='',updated_at=now() WHERE task_id=%s RETURNING task_id",(rid,task['task_id']))
    with db.connection() as c:c.execute("UPDATE qv_items i SET status='SOURCE_READ_PENDING_REVIEW',checkpoint=checkpoint||jsonb_build_object('latest_receipt_id',%s::text),updated_at=now() FROM qv_source_item_links l WHERE l.task_id=%s AND l.run_id=i.run_id AND l.research_id=i.research_id AND i.reviewed_at IS NULL",(rid,task['task_id']))

def _capture_failure(task,rid,error,request_sent,*,response_received=False):
    state=getattr(error,'channel_state','');code=getattr(error,'status_code',None)
    if code in (401,403,429):
        channels.record_http_result('verification_reads',code,getattr(error,'content_type',''),retry_after=getattr(error,'retry_after',None),host=urlsplit(task['url']).hostname,evidence={'qv_receipt_id':rid,'request_sent':request_sent})
        state='RATE_LIMITED' if code==429 else 'AUTH_REQUIRED'
    retry=getattr(error,'retry_at',None)
    terminal=state in ('AUTH_REQUIRED','QUOTA_EXHAUSTED') or state=='RATE_LIMITED' and not retry
    newstatus='ACCESS_BLOCKED' if terminal or state else 'FAILED_RETRYABLE'
    if task.get('attempts',0)>=task.get('max_attempts',2) and not terminal:newstatus='FAILED_LIMIT_REACHED'
    with db.connection() as c:
        c.execute("UPDATE qv_http_receipts SET state=%s,request_sent=%s,http_status=COALESCE(%s,http_status),response_type=COALESCE(%s,response_type),completed_at=clock_timestamp(),error_type=%s,error=%s WHERE receipt_id=%s AND state='ADMITTED'",('BLOCKED' if state else 'READ_FAILED',request_sent,code,getattr(error,'content_type',None),type(error).__name__,channels.sanitize(str(error)),rid))
        c.execute("UPDATE qv_source_tasks SET status=%s,receipt_id=%s,blocked_state=%s,last_error=%s,available_at=%s,lease_until=NULL,worker_token=NULL,checkpoint=checkpoint||%s,updated_at=now() WHERE task_id=%s",(newstatus,rid,state,channels.sanitize(str(error)),retry or now()+timedelta(minutes=15),db.Jsonb({'retry_condition':getattr(error,'next_allowed_condition','finite retry after local delay'),'request_sent':request_sent,'failure_stage':getattr(error,'stage','unknown'),'actual_source_response_received':response_received,'retry_at_authorized':retry.isoformat() if retry else None}),task['task_id']))


def validate_native_source(source,evidence,conn=None):
    """Root importer calls this for native proofs; self-reported JSON200 is insufficient."""
    if conn is None:
        with db.connection() as c:return validate_native_source(source,evidence,c)
    rid=source.get('receipt_id')
    if rid:
        row=conn.execute('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(rid,)).fetchone()
    else:
        matches=conn.execute("SELECT * FROM qv_http_receipts WHERE envelope_path=%s AND envelope_sha256=%s AND final_url=%s AND state='READ' LIMIT 2",
          (str(Path(source.get('raw_path') or '').resolve()),source.get('raw_sha256'),canonical(source.get('url')))).fetchall()
        row=matches[0] if len(matches)==1 else None
        rid=row['receipt_id'] if row else None
    if not row or row['state']!='READ' or row['http_status']!=200 or row['capture_method']!=CAPTURE_METHOD or row['parser_version']!=PARSER_VERSION:raise ValueError('Native source requires a completed app-owned HTTP/archive receipt')
    task=conn.execute('SELECT run_id,url FROM qv_source_tasks WHERE task_id=%s',(row['task_id'],)).fetchone()
    if not task or task['run_id']!=row['run_id'] or task['url']!=row['requested_url']:raise ValueError('Native receipt is not bound to its immutable source task URL')
    mode=row['capture_mode'];expected_method='runtime_http' if mode=='NEW_HTTP' else 'runtime_http_archive'
    if source.get('method')!=expected_method or source.get('capture_mode',mode)!=mode:raise ValueError('Native proof method/capture mode mismatch')
    if canonical(source.get('url'))!=row['final_url']:raise ValueError('Native proof URL is not the actually captured final URL')
    envelope_path=_inside(source.get('raw_path',''))
    if str(envelope_path)!=row['envelope_path'] or sha(envelope_path.read_bytes())!=row['envelope_sha256'] or source.get('raw_sha256')!=row['envelope_sha256']:raise ValueError('Native proof envelope path/SHA does not match DB receipt')
    envelope=json.loads(envelope_path.read_text('utf-8'))
    checks={'schema':CAPTURE_METHOD,'database_schema':db.SCHEMA,'receipt_id':rid,'capture_mode':mode,'parser_version':PARSER_VERSION,'requested_url':row['requested_url'],'final_url':row['final_url'],'http_status':200,'body_sha256':row['body_sha256'],'parsed_text_sha256':row['parsed_text_sha256']}
    if any(envelope.get(k)!=v for k,v in checks.items()):raise ValueError('Native source envelope does not match durable receipt fields')
    if mode=='NEW_HTTP':
        if not row['request_sent'] or row['channel_id']!='verification_reads':raise ValueError('New HTTP receipt lacks actual request admission')
        body_path=_inside(row['body_path'])
        event=conn.execute('SELECT * FROM channel_events WHERE id=%s',(row['channel_event_id'],)).fetchone()
        if not event or event['channel_id']!='verification_reads' or event['evidence'].get('qv_receipt_id')!=rid or event['evidence'].get('http_status')!=200 or event['evidence'].get('request_sent') is not True:raise ValueError('Native HTTP receipt lacks bound actual HTTP channel event')
        if event['evidence'].get('response_sha256')!=row['body_sha256']:raise ValueError('Native channel response SHA mismatch')
        if row['admission'].get('channel_id')!='verification_reads':raise ValueError('Native capture lacks budget admission')
        fetched=row['started_at']
        if datetime.fromisoformat(str(source.get('fetched_at')).replace('Z','+00:00'))!=fetched:raise ValueError('HTTP proof read date differs from actual DB admission time')
    else:
        if row['request_sent'] is not False or row['channel_id']!='local_processing' or row['channel_event_id'] is not None:raise ValueError('Archive reread cannot claim a new HTTP request/event')
        original,body=_archive_origin(row['original_article_id'],row['original_article_version'],conn)
        if original['content_hash']!=row['original_content_hash'] or original['document_hash']!=row['original_document_hash'] or original['response_sha256']!=row['body_sha256']:raise ValueError('Archive receipt original immutable proof changed')
        if envelope.get('original')!=original:raise ValueError('Archive envelope differs from immutable original proof')
        body_path=Path(original['archive_path']);fetched=datetime.fromisoformat(original['response_observed_at'].replace('Z','+00:00'))
        if datetime.fromisoformat(str(source.get('fetched_at')).replace('Z','+00:00'))!=fetched:raise ValueError('Archive proof must preserve original actual read date')
    if str(body_path)!=row['body_path'] or str(body_path)!=envelope.get('body_path'):raise ValueError('Native original body path mismatch')
    body=body_path.read_bytes()
    if sha(body)!=row['body_sha256']:raise ValueError('Native actual response body SHA mismatch')
    doc,decoded_sha=parse_body(body,row['response_type'],row['final_url'])
    if sha(doc['text'])!=row['parsed_text_sha256'] or decoded_sha!=row['decoded_sha256'] or doc!=envelope.get('document'):raise ValueError('Native parser/full-text provenance mismatch')
    if source.get('text')!=doc['text'] or evidence.get('quote') not in doc['text'] or not evidence.get('quote'):raise ValueError('Native external quote is not in the full actually read source')
    if source.get('http_status')!=200 or source.get('access_status')!='READ':raise ValueError('Native source status does not match completed READ receipt')
    return {'receipt_id':rid,'capture_mode':mode,'request_sent':row['request_sent'],'fetched_at':str(fetched),'full_text_sha256':row['parsed_text_sha256'],'independently_verified':False}


def source_for_packet(receipt_id,source_type='UNCLASSIFIED',publisher=''):
    row=db.one('SELECT * FROM qv_http_receipts WHERE receipt_id=%s',(receipt_id,))
    if not row or row['state']!='READ':raise ValueError('Receipt has no completed actual source text')
    envelope=json.loads(_inside(row['envelope_path']).read_text('utf-8'))
    return {'url':row['final_url'],'title':envelope['document'].get('title',''),'publisher':publisher,'source_type':source_type,
      'method':'runtime_http' if row['capture_mode']=='NEW_HTTP' else 'runtime_http_archive','capture_mode':row['capture_mode'],
      'receipt_id':row['receipt_id'],'fetched_at':str(row['started_at'] if row['capture_mode']=='NEW_HTTP' else row['original_observed_at']),
      'access_status':'READ','http_status':200,'raw_path':row['envelope_path'],'raw_sha256':row['envelope_sha256'],'text':envelope['document']['text']}

def seed_cohort(path,run_id=None):
    """Persist every frozen ID once; source groups never change the denominator."""
    path=Path(path).resolve()
    if not path.is_relative_to(ROOT/'acceptance'):raise ValueError('Cohort must be a preserved D-disk acceptance snapshot')
    raw=path.read_bytes();data=json.loads(raw.decode('utf-8-sig'));rows=data['items']
    ids=[r['research_id'] for r in rows]
    if len(ids)!=len(set(ids)) or len(ids)!=data['total']:raise ValueError('Frozen cohort has duplicate/missing IDs')
    fingerprint=sha('\n'.join(sorted(ids)))
    if fingerprint!=data['ids_sha256']:raise ValueError('Frozen cohort ID SHA256 mismatch')
    run_id=run_id or data['cohort_id']
    with db.connection() as c:
        c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('quantitative-cohort:'+run_id,))
        existing=c.execute('SELECT * FROM qv_runs WHERE run_id=%s',(run_id,)).fetchone()
        if existing:
            if existing['cohort_sha256']!=fingerprint or existing['metadata'].get('snapshot_file_sha256')!=sha(raw):raise ValueError('Preserve existing frozen run; a new snapshot cannot overwrite it')
        else:c.execute('INSERT INTO qv_runs(run_id,cohort_sha256,cohort_path,expected_count,metadata) VALUES(%s,%s,%s,%s,%s)',(run_id,fingerprint,str(path),len(rows),db.Jsonb({'snapshot_file_sha256':sha(raw),'scope':'all frozen quantitative records','new_verifications':0})))
        c.execute('UPDATE qv_runs SET metadata=metadata||%s WHERE run_id=%s',(db.Jsonb({'baseline_observed_at':data.get('observed_at'),'baseline_case_ids':[r['id'] for r in data.get('historical_cases_before',[])]}),run_id))
        for ordinal,row in enumerate(rows):
            c.execute('''INSERT INTO qv_items(run_id,research_id,ordinal,original_status,priority,body_complete,source_url,source_snapshot)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
              (run_id,row['research_id'],ordinal,row['verification_status'],row['priority'],row['body_complete'],row['source_url'],db.Jsonb(row)))
            try:url=canonical(row['source_url'])
            except (ValueError,acquisition.AcquisitionError):
                c.execute("UPDATE qv_items SET status='INPUT_REVIEW_REQUIRED',checkpoint=checkpoint||%s WHERE run_id=%s AND research_id=%s",(db.Jsonb({'reason':'Original URL cannot be admitted as a credential-free public source'}),run_id,row['research_id']));continue
            task_id=sha(json_text([run_id,url,'ORIGINAL_ARTICLE']))[:32]
            c.execute('INSERT INTO qv_source_tasks(task_id,run_id,url,source_role) VALUES(%s,%s,%s,\'ORIGINAL_ARTICLE\') ON CONFLICT DO NOTHING',(task_id,run_id,url))
            c.execute('INSERT INTO qv_source_item_links(task_id,run_id,research_id) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',(task_id,run_id,row['research_id']))
    return progress(run_id)

def ensure_source_task(run_id,url,research_ids,role='PRIMARY_VERIFICATION'):
    """Register a real evidence destination for 1..500 already-frozen claims."""
    purposes={'PRIMARY_VERIFICATION','INDEPENDENT_CORROBORATION','EXTERNAL_CANDIDATE'}
    if role not in purposes:raise ValueError('Explicit external verification purpose required')
    ids=list(dict.fromkeys(research_ids));url=canonical(url)
    if not 1<=len(ids)<=500:raise ValueError('External source registration requires 1..500 distinct frozen IDs')
    import ipaddress
    host=urlsplit(url).hostname or ''
    if host in ('localhost','localhost.localdomain') or host.endswith(('.local','.internal')):raise ValueError('Source must be a public origin')
    try:
        address=ipaddress.ip_address(host)
        if not address.is_global:raise ValueError('Source must be a public origin')
    except ValueError as exc:
        if str(exc)=='Source must be a public origin':raise
    with db.connection() as c:
        c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('qv-source-register:'+run_id+':'+url,))
        found={r['research_id'] for r in c.execute('SELECT research_id FROM qv_items WHERE run_id=%s AND research_id=ANY(%s)',(run_id,ids))}
        if found!=set(ids):raise ValueError('Every source-linked claim must belong to the exact frozen cohort')
        old=c.execute("SELECT * FROM qv_source_tasks WHERE run_id=%s AND url=%s ORDER BY (status='READ_PENDING_REVIEW') DESC,created_at LIMIT 1",(run_id,url)).fetchone()
        if old:task_id=old['task_id']
        else:
            task_id=sha(json_text([run_id,url,'EXTERNAL_CANDIDATE']))[:32]
            c.execute("INSERT INTO qv_source_tasks(task_id,run_id,url,source_role,checkpoint) VALUES(%s,%s,%s,'EXTERNAL_CANDIDATE',%s)",
              (task_id,run_id,url,db.Jsonb({'requested_purposes':[role],'registration_scope':'source candidate only, not authority verified'})))
        for rid in ids:c.execute('INSERT INTO qv_source_item_links(task_id,run_id,research_id) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',(task_id,run_id,rid))
        if old and role not in old['checkpoint'].get('requested_purposes',[]):c.execute('UPDATE qv_source_tasks SET checkpoint=checkpoint||%s WHERE task_id=%s',(db.Jsonb({'requested_purposes':old['checkpoint'].get('requested_purposes',[])+[role]}),task_id))
        task=c.execute('SELECT * FROM qv_source_tasks WHERE task_id=%s',(task_id,)).fetchone()
    return {'task_id':task_id,'url':url,'requested_role':role,'stored_source_role':task['source_role'],'status':task['status'],'receipt_id':task['receipt_id'],'linked_frozen_claims':len(ids),'claim_denominator_changed':False}

def claim_task(run_id,task_id=None):
    with db.connection() as c:
        # Leases are finite. A crashed task can be reclaimed, and attempts remain bounded.
        row=c.execute('''SELECT t.* FROM qv_source_tasks t WHERE t.run_id=%s AND (%s::text IS NULL OR t.task_id=%s) AND t.attempts<t.max_attempts
          AND (((t.status IN ('QUEUED','FAILED_RETRYABLE') OR (%s::text IS NOT NULL AND t.status='NEEDS_NEW_LEGAL_READ')) AND t.available_at<=now()) OR (t.status='ACCESS_BLOCKED' AND t.blocked_state='RATE_LIMITED' AND t.available_at<=now() AND t.checkpoint->>'retry_at_authorized' IS NOT NULL) OR (t.status='RUNNING' AND t.lease_until<now()))
          ORDER BY t.url,t.task_id FOR UPDATE SKIP LOCKED LIMIT 1''',(run_id,task_id,task_id,task_id)).fetchone()
        if not row:return None
        token=db.uid()
        return c.execute("UPDATE qv_source_tasks SET status='RUNNING',attempts=attempts+1,worker_token=%s,lease_until=now()+interval '15 minutes',updated_at=now() WHERE task_id=%s RETURNING *",(token,row['task_id'])).fetchone()

def _archive_candidates(task):
    rows=db.rows('''SELECT i.source_snapshot FROM qv_source_item_links l JOIN qv_items i USING(run_id,research_id)
       WHERE l.task_id=%s ORDER BY i.ordinal''',(task['task_id'],))
    seen=set()
    for row in rows:
        snap=row['source_snapshot'];key=(snap.get('article_id'),snap.get('article_version'))
        if key[0] and key[1] and key not in seen:
            seen.add(key);yield key
    # An external primary URL may already have a legitimate public archive even
    # if its own article was not one of the 5,138 quantitative parents.
    existing=db.rows('SELECT id FROM articles WHERE url=%s',(task['url'],))
    for article in existing:
        versions=db.rows("SELECT article_id,version FROM article_versions WHERE article_id=%s AND coalesce(document->>'source_kind','')<>'manual' AND document->'metadata' ? 'public_response_path' ORDER BY version DESC LIMIT 12",(article['id'],))
        for source in versions:
            key=(source['article_id'],source['version'])
            if key not in seen:seen.add(key);yield key

def run_sources(run_id,max_sources=50,allow_network=False):
    if not 1<=max_sources<=1000:raise ValueError('Finite source batch 1..1000 required')
    receipts=[]
    for _ in range(max_sources):
        task=claim_task(run_id)
        if not task:break
        archive_errors=[];result=None
        for aid,version in _archive_candidates(task):
            try:
                with db.connection() as c:_archive_origin(aid,version,c)
                result=capture_archive(task,aid,version)
                if result['state']=='READ':break
            except Exception as exc:archive_errors.append({'article_id':aid,'version':version,'error_type':type(exc).__name__,'reason':channels.sanitize(str(exc))})
        if result:receipts.append(result);continue
        if not allow_network:
            with db.connection() as c:c.execute("UPDATE qv_source_tasks SET status='NEEDS_NEW_LEGAL_READ',attempts=GREATEST(0,attempts-1),lease_until=NULL,worker_token=NULL,checkpoint=checkpoint||%s,updated_at=now() WHERE task_id=%s",(db.Jsonb({'archive_candidates_checked':archive_errors,'network_requests':0}),task['task_id']))
            receipts.append({'task_id':task['task_id'],'state':'NEEDS_NEW_LEGAL_READ','network_requests':0,'fact_verified':False});continue
        try:result=capture_http(task)
        except Exception as exc:
            _capture_failure(task,None,exc,False)
            result={'task_id':task['task_id'],'state':'ACCESS_BLOCKED' if isinstance(exc,channels.ChannelBlocked) else 'READ_FAILED','network_requests':0,'error_type':type(exc).__name__,'fact_verified':False}
        receipts.append(result)
    return {'run_id':run_id,'processed_source_tasks':len(receipts),'source_receipts':receipts,'progress':progress(run_id),'reading_is_not_verification':True}

def enqueue_legal_reads(run_id):
    """Explicit operator step to admit archive misses to ordinary bounded HTTP."""
    with db.connection() as c:return {'run_id':run_id,'queued':len(c.execute("UPDATE qv_source_tasks SET status='QUEUED',available_at=now(),updated_at=now() WHERE run_id=%s AND status='NEEDS_NEW_LEGAL_READ' RETURNING task_id",(run_id,)).fetchall())}

def mark_case_reviewed(run_id,research_id,case_id):
    with db.connection() as c:
        case=c.execute('''SELECT k.* FROM rq_cases k JOIN qv_runs r ON r.run_id=%s
          WHERE k.id=%s AND k.research_id=%s AND k.created_at>=coalesce((r.metadata->>'baseline_observed_at')::timestamptz,r.created_at) AND NOT(k.id IN (SELECT jsonb_array_elements_text(coalesce(r.metadata->'baseline_case_ids','[]'::jsonb))))''',(run_id,case_id,research_id)).fetchone()
        if not case:raise ValueError('A new actual evidence case binding this cohort claim is required')
        state={'PRIMARY_DISCLOSURE_CONFIRMED':'ORIGINAL_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED':'INDEPENDENTLY_CONFIRMED','FORECAST_SOURCE_CONFIRMED':'FORECAST_ORIGIN_CONFIRMED','CONFLICT':'CONFLICT','OPINION_ATTRIBUTED':'OPINION_ORIGIN_CONFIRMED'}.get(case['outcome'],'REVIEWED_UNRESOLVED')
        c.execute('UPDATE qv_items SET status=%s,reviewed_outcome=%s,case_id=%s,reviewed_at=now(),updated_at=now() WHERE run_id=%s AND research_id=%s',(state,case['outcome'],case_id,run_id,research_id))
    return {'research_id':research_id,'status':state,'actual_case_id':case_id}

def progress(run_id):
    with db.connection() as c:
        run=c.execute('SELECT * FROM qv_runs WHERE run_id=%s',(run_id,)).fetchone()
        if not run:raise LookupError('Frozen quantitative run missing')
        items=c.execute('SELECT status,count(*) records FROM qv_items WHERE run_id=%s GROUP BY status ORDER BY status',(run_id,)).fetchall()
        sources=c.execute('SELECT status,count(*) source_groups FROM qv_source_tasks WHERE run_id=%s GROUP BY status ORDER BY status',(run_id,)).fetchall()
        receipts=c.execute('SELECT capture_mode,state,count(*) actual_source_receipts FROM qv_http_receipts WHERE run_id=%s GROUP BY capture_mode,state ORDER BY capture_mode,state',(run_id,)).fetchall()
        reviewed=c.execute('SELECT k.outcome AS reviewed_outcome,count(*) records FROM qv_items i JOIN rq_cases k ON k.id=i.case_id WHERE i.run_id=%s AND i.reviewed_at IS NOT NULL GROUP BY k.outcome ORDER BY k.outcome',(run_id,)).fetchall()
        current=c.execute('SELECT reviewed_outcome,count(*) records FROM qv_items WHERE run_id=%s AND reviewed_at IS NOT NULL GROUP BY reviewed_outcome ORDER BY reviewed_outcome',(run_id,)).fetchall()
        local=c.execute("SELECT l.decision AS reviewed_outcome,count(*) records FROM qv_items i JOIN qv_local_reviews l ON l.review_id=i.checkpoint->>'local_review_id' WHERE i.run_id=%s AND i.status IN ('REVIEWED_NON_FACTUAL','REVIEWED_CORRECTION_PENDING_PRIMARY','REVIEWED_UNRESOLVED','REVIEWED_CALCULATION') GROUP BY l.decision ORDER BY l.decision",(run_id,)).fetchall()
        remaining=c.execute("SELECT count(*) FILTER(WHERE reviewed_at IS NULL) not_reviewed,count(*) FILTER(WHERE status IN ('REVIEWED_UNRESOLVED','REVIEWED_CORRECTION_PENDING_PRIMARY','REVIEWED_CALCULATION')) unresolved FROM qv_items WHERE run_id=%s",(run_id,)).fetchone()
        ids=c.execute('SELECT research_id FROM qv_items WHERE run_id=%s ORDER BY research_id',(run_id,)).fetchall()
        actual_id_sha=sha('\n'.join(x['research_id'] for x in ids))
        if len(ids)!=run['expected_count'] or actual_id_sha!=run['cohort_sha256']:raise ValueError('Frozen cohort count or exact IDs changed; refuse misleading progress')
    return {'current_review_outcomes':current,'actual_frozen_count':len(ids),'actual_ids_sha256':actual_id_sha,'reviewed_unique_records':len(ids)-remaining['not_reviewed'],'counts_are_records_not_independent_facts':True,'case_and_local_review_counts_may_overlap':True,'local_review_outcomes':local,'remaining':remaining,'run_id':run_id,'frozen_count':run['expected_count'],'cohort_ids_sha256':run['cohort_sha256'],'items':items,'source_groups':sources,'actual_receipts':receipts,'actual_new_review_cases':reviewed,'source_read_is_not_fact_verified':True,'denominator_frozen':True}

def validate_calculation(calculation,review,source_document):
    """Reproduce arithmetic under stated inputs; never certify the inputs or a forecast."""
    if not isinstance(calculation,dict) or not calculation.get('formula') or calculation.get('units_compatible') is not True or len(str(calculation.get('unit_basis','')))<10:
        raise ValueError('Calculation requires explicit formula, compatible unit basis and assumptions')
    inputs=calculation.get('inputs') or []
    if not 2<=len(inputs)<=8:raise ValueError('Calculation requires 2..8 evidence-bound original inputs')
    from wi_industry_research import _paragraphs
    paragraphs={str(p['id']):p['text'] for p in _paragraphs(source_document)}
    values=[]
    for item in inputs:
        literal=str(item.get('literal') or item.get('value') or '');quote=str(item.get('source_quote') or '')
        if len(literal)>60 or not quote:raise ValueError('Each arithmetic input needs its literal original source expression')
        if not re.search(r'(?<![0-9.])'+re.escape(literal)+r'(?![0-9.])',quote):raise ValueError('Calculation input not literally present in its evidence quote')
        if item.get('source'):
            from wi_research_quality import _source_proof
            evidence={'quote':quote,'relation':'CONTEXT','reason':'Actual cited arithmetic input for an attributed calculation'}
            if 'source_evidence_location' in item:evidence['location']=item['source_evidence_location']
            if _source_proof(item['source'],evidence)['access_status']!='READ':raise ValueError('Arithmetic external input source was not actually read')
        else:
            context=paragraphs.get(str(item.get('paragraph_id'))) if item.get('paragraph_id') else review['full_context']
            if not context or quote not in context:raise ValueError('Arithmetic input quote not in the stated immutable source location')
        number=Decimal(literal.replace(',',''))
        if not number.is_finite():raise ValueError('Arithmetic inputs must be finite decimal literals')
        values.append(number)
    operation=calculation.get('operation')
    if operation in ('ratio_percent','divide_by_percentage'):
        units=calculation.get('input_units')
        if len(values)!=2 or not isinstance(units,list) or len(units)!=2 or any(not isinstance(u,str) or not u.strip() for u in units):raise ValueError('Percentage arithmetic requires two explicitly bound input units')
        if values[1]<=0:raise ValueError('Percentage arithmetic denominator must be positive')
        if operation=='ratio_percent':
            if units[0]!=units[1] or calculation.get('result_unit')!='%':raise ValueError('Ratio percent requires matching input units and percent result')
            computed=values[0]/values[1]*100
        else:
            if units[1]!='%' or calculation.get('result_unit')!=units[0] or values[1]>100:raise ValueError('Divide by share percentage requires 0 < share <= 100 and same amount unit')
            computed=values[0]/(values[1]/100)
    elif operation in ('ratio','divide') and len(values)==2:computed=values[0]/values[1]
    elif operation=='multiply':
        computed=Decimal(1)
        for value in values:computed*=value
    elif operation=='add':computed=sum(values,Decimal(0))
    elif operation=='subtract' and len(values)==2:computed=values[0]-values[1]
    elif operation=='percentage_change' and len(values)==2:computed=(values[1]/values[0]-1)*100
    else:raise ValueError('Only explicit bounded arithmetic operations are allowed; no eval')
    places=calculation.get('rounding_places',2)
    if not isinstance(places,int) or not 0<=places<=12:raise ValueError('Explicit bounded decimal rounding required')
    result=Decimal(str(calculation.get('result')))
    if not result.is_finite() or computed.quantize(Decimal(1).scaleb(-places),rounding=ROUND_HALF_UP)!=result:raise ValueError('Calculation does not reproduce its stated rounded result')
    original_numbers=re.findall(r'[-+]?[0-9]+(?:[.,][0-9]+)*',str(review['original_value']))
    if len(original_numbers)!=1 or Decimal(original_numbers[0].replace(',',''))!=result:raise ValueError('Reproduced result must bind the frozen single numeric expression')
    return {**calculation,'computed_unrounded':str(computed),'verified_input_values':False,'independently_verified':False,'scope':'AUTHOR_CALCULATION_REPRODUCED_UNDER_REPORTED_INPUTS'}

def quality_source_digest(document):
    from wi_industry_store import digest
    return digest(document)

def record_local_review(run_id,research_id,decision,reason,review_path):
    """Append a substantive original-context review; never an external fact confirmation."""
    allowed={'NON_FACTUAL_MEASUREMENT','INVALID_COMPOUND_EXTRACTION','METRIC_ROLE_CORRECTED','UNRESOLVED_NEEDS_PRIMARY','CALCULATION_REPRODUCED'}
    if decision not in allowed or len(reason.strip())<20:raise ValueError('Explicit local decision and substantive reason are required')
    path=Path(review_path).resolve()
    if not path.is_relative_to(ROOT/'acceptance') or not path.is_file():raise ValueError('Review file must exist in D-disk acceptance')
    content=path.read_bytes();review=json.loads(content.decode('utf-8-sig'))
    if review.get('run_id')!=run_id or review.get('research_id')!=research_id or review.get('decision')!=decision or review.get('reason')!=reason:
        raise ValueError('Actual review document must bind run, original ID, decision and complete reason')
    with db.connection() as c:
        item=c.execute('SELECT * FROM qv_items WHERE run_id=%s AND research_id=%s FOR UPDATE',(run_id,research_id)).fetchone()
        if not item:raise ValueError('Review ID is not part of the frozen cohort')
        frozen=item['source_snapshot'];article_id=frozen['article_id'];version=frozen['article_version']
        source=c.execute('SELECT * FROM article_versions WHERE article_id=%s AND version=%s',(article_id,version)).fetchone()
        if not source:raise ValueError('Immutable source version missing')
        from wi_industry_research import _paragraphs
        location=frozen['evidence_location'];quote=frozen['original_evidence'];paragraph=next((p['text'] for p in _paragraphs(source['document']) if str(p['id'])==str(location['paragraph_id'])),None)
        if not paragraph or quote not in paragraph:raise ValueError('Frozen quote not found in immutable paragraph')
        if quality_source_digest(source['document'])!=location['article_document_sha256']:raise ValueError('Immutable original document hash mismatch')
        if source['content_hash']!=location['article_content_hash'] or sha(paragraph)!=location['paragraph_sha256'] or sha(quote)!=location['quote_sha256']:
            raise ValueError('Immutable local evidence/version/paragraph SHA mismatch')
        start=location['character_start'];end=location['character_end']
        if paragraph[start:end]!=quote:raise ValueError('Frozen quote character position mismatch')
        if review.get('original_evidence')!=quote or review.get('full_context')!=paragraph or review.get('evidence_location')!=location:
            raise ValueError('Review file must preserve exact evidence, full paragraph and original location')
        if review.get('original_value')!=frozen['value']:raise ValueError('Review original value differs from the frozen quantity')
        calculation=validate_calculation(review.get('calculation'),review,source['document']) if decision=='CALCULATION_REPRODUCED' else {}
        rid=sha(json_text([run_id,research_id,sha(content)]))[:32]
        c.execute('''INSERT INTO qv_local_reviews(review_id,run_id,research_id,decision,reason,original_value,corrected_value,original_evidence,full_context,evidence_location,review_path,review_file_sha256,original_snapshot_sha256,calculation)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
          (rid,run_id,research_id,decision,reason,db.Jsonb(review['original_value']),db.Jsonb(review.get('corrected_value')),quote,paragraph,db.Jsonb(location),str(path),sha(content),sha(json_text(frozen)),db.Jsonb(calculation)))
        state='REVIEWED_NON_FACTUAL' if decision in ('NON_FACTUAL_MEASUREMENT','INVALID_COMPOUND_EXTRACTION') else 'REVIEWED_CORRECTION_PENDING_PRIMARY' if decision=='METRIC_ROLE_CORRECTED' else 'REVIEWED_CALCULATION' if decision=='CALCULATION_REPRODUCED' else 'REVIEWED_UNRESOLVED'
        c.execute("UPDATE qv_items SET status=%s,reviewed_outcome=%s,reviewed_at=now(),checkpoint=checkpoint||jsonb_build_object('local_review_id',%s::text,'external_fact_confirmed',false),updated_at=now() WHERE run_id=%s AND research_id=%s",(state,decision,rid,run_id,research_id))
    return {'review_id':rid,'research_id':research_id,'decision':decision,'external_fact_confirmed':False,'quantity_original_value_changed':False,'formal_evidence_withdrawn':False}

def record_local_reviews(review_path):
    """Finite batch wrapper; every row keeps its own exact immutable review artifact."""
    batch_path=Path(review_path).resolve()
    if not batch_path.is_relative_to(ROOT/'acceptance'):raise ValueError('Review batch must remain on D in acceptance')
    raw=batch_path.read_bytes();batch=json.loads(raw.decode('utf-8-sig'));reviews=batch['reviews'];run_id=batch['run_id']
    if not 1<=len(reviews)<=1000 or len({r['research_id'] for r in reviews})!=len(reviews):raise ValueError('Finite unique local-review batch of 1..1000 required')
    folder=ROOT/'acceptance/quantitative-all-5138-20261106/local-review-transcripts'/sha(raw)
    result=[]
    for review in reviews:
        item={**review,'run_id':run_id,'parent_review_path':str(batch_path),'parent_review_sha256':sha(raw)}
        path=folder/(item['research_id']+'.json');_write_new(path,json_text(item).encode())
        result.append(record_local_review(run_id,item['research_id'],item['decision'],item['reason'],path))
    return {'run_id':run_id,'local_reviews_recorded':len(result),'reviews':result,'external_fact_confirmations':0,'formal_evidence_withdrawals':0,'progress':progress(run_id)}

def sync_case_reviews(run_id):
    with db.connection() as c:
        run=c.execute('SELECT * FROM qv_runs WHERE run_id=%s',(run_id,)).fetchone()
        if not run:raise LookupError('Frozen quantitative run missing')
        baseline=run['metadata'].get('baseline_case_ids',[]);after=run['metadata'].get('baseline_observed_at') or run['created_at']
        rows=c.execute('''WITH latest AS MATERIALIZED (
          SELECT DISTINCT ON(k.research_id) k.id,k.research_id FROM rq_cases k JOIN qv_items i ON i.research_id=k.research_id AND i.run_id=%s
          WHERE NOT(k.id=ANY(%s)) AND k.created_at>=%s ORDER BY k.research_id,k.review_sequence DESC)
          SELECT l.id,l.research_id FROM latest l JOIN qv_items i ON i.research_id=l.research_id AND i.run_id=%s WHERE i.case_id IS DISTINCT FROM l.id''',(run_id,baseline,after,run_id)).fetchall()
    results=[mark_case_reviewed(run_id,r['research_id'],r['id']) for r in rows]
    return {'run_id':run_id,'new_actual_case_links':len(results),'case_links':results,'progress':progress(run_id)}

def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['seed','progress','read','enqueue-legal-reads']);p.add_argument('--cohort');p.add_argument('--run-id');p.add_argument('--max-sources',type=int,default=50);p.add_argument('--allow-network',action='store_true');p.add_argument('--output');a=p.parse_args()
    if a.command=='seed':result=seed_cohort(a.cohort,a.run_id)
    elif a.command=='progress':result=progress(a.run_id)
    elif a.command=='enqueue-legal-reads':result=enqueue_legal_reads(a.run_id)
    else:result=run_sources(a.run_id,a.max_sources,a.allow_network)
    if a.output:
        target=Path(a.output).resolve()
        if not target.is_relative_to(ROOT/'acceptance'):raise ValueError('Evidence must remain on D within application acceptance')
        if target.exists():raise ValueError('Preserve old receipt; choose a new file')
        target.parent.mkdir(parents=True,exist_ok=True);target.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),'utf-8')
        print(json.dumps({'output':str(target),'run_id':result.get('run_id'),'source_read_is_not_fact_verified':True},ensure_ascii=False))
    else:print(json.dumps(result,ensure_ascii=False,default=str))
if __name__=='__main__':main()
"""Authenticated, budgeted reference access. Stores only hashes of API keys."""
from __future__ import annotations
import hashlib,hmac,json,secrets
from datetime import datetime,timezone,timedelta
from pathlib import Path
import wi_db as db

class ReferenceError(RuntimeError):
    def __init__(self,code,message,status=400,details=None):
        self.code=code;self.status=status;self.details=details or {}
        super().__init__(message)

def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()

def issue_key(name,scopes=('search','read','refresh'),minute_limit=30,daily_limit=1000):
    scopes=list(dict.fromkeys(scopes))
    if not scopes or not set(scopes)<=set(('search','read','refresh','full')):
        raise ValueError('Invalid reference API scopes')
    key='yxref_'+secrets.token_urlsafe(40)
    client=db.one('''INSERT INTO reference_clients(client_id,name,token_hash,scopes,minute_limit,daily_limit)
        VALUES(%s,%s,%s,%s,%s,%s) RETURNING client_id,name,scopes,created_at''',
        (db.uid(),name,digest(key),db.Jsonb(scopes),minute_limit,daily_limit))
    return client,key

def authenticate(authorization,scope):
    if not authorization or not authorization.startswith('Bearer '):
        raise ReferenceError('AUTH_REQUIRED','需要研究检索服务的 Bearer API Key。',401)
    token=authorization[7:].strip()
    if len(token)>512 or not token.startswith('yxref_'):
        raise ReferenceError('INVALID_API_KEY','API Key 无效或已撤销。',401)
    hashed=digest(token)
    client=db.one('SELECT * FROM reference_clients WHERE token_hash=%s',(hashed,))
    if not client or not hmac.compare_digest(client['token_hash'],hashed) or not client['active']:
        raise ReferenceError('INVALID_API_KEY','API Key 无效或已撤销。',401)
    if client.get('expires_at') and client['expires_at']<=datetime.now(timezone.utc):
        raise ReferenceError('API_KEY_EXPIRED','API Key 已过期。',401)
    if scope not in client['scopes']:
        raise ReferenceError('SCOPE_REQUIRED','API Key 未授予此操作权限。',403,{'required_scope':scope})
    return {k:v for k,v in client.items() if k!='token_hash'}

def quota_reset(bucket,current=None):
    current=current or datetime.now(timezone.utc)
    reset=(current.replace(second=0,microsecond=0)+timedelta(minutes=1) if bucket.startswith('minute:')
           else current.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1))
    return {'window':'minute' if bucket.startswith('minute:') else 'UTC_day',
            'reset_at':reset.isoformat(),'retry_after':max(1,int((reset-current).total_seconds())+1)}


def consume_budget(client,operation):
    current=datetime.now(timezone.utc)
    buckets=[('minute:'+current.strftime('%Y%m%d%H%M'),client['minute_limit']),
             ('day:'+current.strftime('%Y%m%d'),client['daily_limit'])]
    with db.connection() as conn:
        conn.execute("SET LOCAL lock_timeout='2s'")
        for bucket,limit in buckets:
            if limit<=0:
                raise ReferenceError('CLIENT_QUOTA_EXHAUSTED','此调用方没有可用增量检索额度。',429)
            row=conn.execute('''INSERT INTO reference_request_budgets(client_id,bucket,used)
              VALUES(%s,%s,1) ON CONFLICT(client_id,bucket) DO UPDATE
              SET used=reference_request_budgets.used+1,updated_at=now()
              WHERE reference_request_budgets.used<%s RETURNING used''',
              (client['client_id'],bucket,limit)).fetchone()
            if not row:
                raise ReferenceError('CLIENT_RATE_LIMITED','调用方请求额度已用尽；请等待相应窗口重置。',429,
                                     quota_reset(bucket,current))

def begin_request(client,operation,parameters=None):
    parameters=parameters or {};rid=db.uid()
    db.one('''INSERT INTO reference_requests(request_id,client_id,operation,query,parameters)
      VALUES(%s,%s,%s,%s,%s) RETURNING request_id''',
      (rid,client['client_id'] if client else None,operation,str(parameters.get('query',''))[:1200],db.Jsonb(parameters)))
    return rid

def finish_request(rid,response=None,status=200,error_code='',elapsed_ms=0,cache_hit=False,external_calls=0):
    response=response or {}
    db.one('''UPDATE reference_requests SET response=%s,http_status=%s,error_code=%s,
       result_count=%s,elapsed_ms=%s,cache_hit=%s,external_calls=%s,completed_at=now()
       WHERE request_id=%s RETURNING request_id''',
       (db.Jsonb(json.loads(json.dumps(response,ensure_ascii=False,default=str))),status,error_code,
        len(response.get('results',[])),max(0,int(elapsed_ms)),cache_hit,max(0,int(external_calls)),rid))

def can_export_full(client,article_id):
    if 'full' not in client['scopes']:
        return False
    grant=db.one('''SELECT fulltext_export_allowed FROM reference_content_grants
       WHERE article_id=%s AND (valid_until IS NULL OR valid_until>now())''',(article_id,))
    return bool(grant and grant['fulltext_export_allowed'])

def persist_evidence(request_id,results):
    """Immutable reference pointers; original article/claim rows are never rewritten."""
    saved=0
    with db.connection() as conn:
        for result in results:
            for item in result.get('evidence_items',[]):
                eid=item.get('evidence_id')
                quote=item.get('evidence_excerpt') or item.get('original_evidence') or item.get('quote') or ''
                location=item.get('evidence_location') or item.get('location') or {}
                if isinstance(location,str):location={'location':location}
                aid=item.get('article_id') or result.get('article_id')
                version=item.get('article_version') or location.get('article_version') or result.get('article_version')
                url=item.get('source_url') or result.get('source_url') or result.get('original_url')
                if not eid or not aid or not version or not quote or not url:continue
                row=conn.execute('''INSERT INTO reference_evidence(evidence_id,article_id,article_version,
                  research_topic,claim_text,evidence_excerpt,evidence_location,source_url,verification_status,
                  content_sha256,provenance,payload,first_request_id)
                  VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT(evidence_id) DO NOTHING RETURNING evidence_id''',
                  (eid,aid,int(version),str(item.get('research_topic') or ''),
                   item.get('claim_text') or quote,quote,db.Jsonb(location),url,
                   item.get('verification_status') or 'UNVERIFIED',digest(quote),
                   db.Jsonb({'method':'retrieval_exact_source_pointer','source_record':item.get('research_id'),
                             'not_independent_verification':True}),db.Jsonb(json.loads(json.dumps(item,default=str,ensure_ascii=False))),request_id)).fetchone()
                saved+=bool(row)
    return saved

def corpus_watermark():
    row=db.one('''SELECT
      (SELECT max(last_checked_at) FROM articles) articles_at,
      (SELECT max(created_at) FROM research_documents) documents_at,
      (SELECT max(updated_at) FROM corpus_record_state) quality_at,
      (SELECT max(created_at) FROM rq_cases) cases_at,
      (SELECT max(verified_at) FROM rq_claims) claims_verified_at,
      (SELECT md5(string_agg(research_id||':'||verification_status,',' ORDER BY research_id)) FROM rq_claims) claim_states,
      (SELECT md5(string_agg(id||':'||outcome,',' ORDER BY id)) FROM rq_cases) case_states,
      (SELECT max(created_at) FROM rq_external_evidence) evidence_at,
      (SELECT max(created_at) FROM rq_sources) sources_at,
      (SELECT max(updated_at) FROM research_topics) topics_at,
      (SELECT max(updated_at) FROM trusted_sources) trusted_at,
      (SELECT max(indexed_at) FROM reference_term_index) term_index_at''')
    # New append-only field reviews invalidate cached evidence without changing
    # any compound quotation's fact-verification state. Older schemas stay readable.
    schema=db.one("SELECT to_regclass('reference_field_reviews') AS name")
    row['field_reviews']=db.one('SELECT count(*) records,max(created_at) reviewed_at,max(id) review_id FROM reference_field_reviews') if schema['name'] else None
    return digest(json.dumps(row,sort_keys=True,default=str))

def read_cache(key,watermark):
    row=db.one('SELECT response FROM reference_cache WHERE cache_key=%s AND corpus_watermark=%s AND expires_at>now()',
               (key,watermark))
    return row['response'] if row else None

def write_cache(key,watermark,response):
    db.one('''INSERT INTO reference_cache(cache_key,corpus_watermark,response,expires_at)
       VALUES(%s,%s,%s,now()+interval '5 minutes') ON CONFLICT(cache_key) DO UPDATE
       SET corpus_watermark=EXCLUDED.corpus_watermark,response=EXCLUDED.response,
       created_at=now(),expires_at=EXCLUDED.expires_at RETURNING cache_key''',
       (key,watermark,db.Jsonb(json.loads(json.dumps(response,default=str,ensure_ascii=False)))))


def consume_refresh_budget(client,conn=None):
    """Applies equally to explicit refresh and hybrid search's external fallback."""
    limit=client['refresh_daily_limit'];bucket='refresh:'+datetime.now(timezone.utc).strftime('%Y%m%d')
    if limit<=0:raise ReferenceError('CLIENT_QUOTA_EXHAUSTED','调用方没有外部补充检索额度。',429)
    sql='''INSERT INTO reference_request_budgets(client_id,bucket,used) VALUES(%s,%s,1)
       ON CONFLICT(client_id,bucket) DO UPDATE SET used=reference_request_budgets.used+1,updated_at=now()
       WHERE reference_request_budgets.used<%s RETURNING used'''
    args=(client['client_id'],bucket,limit)
    row=conn.execute(sql,args).fetchone() if conn is not None else db.one(sql,args)
    if not row:raise ReferenceError('CLIENT_QUOTA_EXHAUSTED','调用方今日外部补充检索额度已用尽。',429,quota_reset(bucket))

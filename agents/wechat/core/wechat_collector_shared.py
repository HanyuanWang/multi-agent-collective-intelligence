"""Shared deterministic acquisition primitives for both WeChat business agents.

Uses the existing AlphaPai adapter, request ledger, body admission and article
store. Business relevance deliberately belongs outside this module.
"""
import hashlib,json,re,os
from pathlib import Path
from datetime import datetime,timezone,timedelta
import wi_db as db
import wi_alphapai as alpha
from wi_collection_ui import request as provider_request,body_admission_reason,source_matches
from psycopg.types.json import Jsonb

BATCH_SIZE=20
ROOT=db.ROOT.parent/'wechat-collector-core'
CACHE=ROOT/'runtime/pages'
BJ=timezone(timedelta(hours=8))

def request_key(args,epoch=None):
    # Reuse within an explicit refresh epoch (normally Beijing day), never forever.
    value={'provider':'RABYTE_ALPHAPAI','epoch':epoch or datetime.now(BJ).date().isoformat(),'arguments':args}
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def page(account,start_date,end_date,page_number,epoch=None,cache_only=False,plan_id=None):
    args={'sourceName':account['matched_name'],'word':'','startDate':start_date,
          'endDate':end_date,'pageNum':page_number,'pageSize':BATCH_SIZE,'excludeContent':False}
    key=request_key(args,epoch);CACHE.mkdir(parents=True,exist_ok=True);cache=CACHE/(key+'.json')
    # Session lock spans the network request. Two agents cannot both pay for this page.
    with db.connection() as guard:
        guard.execute('SELECT pg_advisory_lock(hashtextextended(%s,0))',('wechat-shared-page:'+key,))
        try:
            state=db.one('SELECT * FROM wechat_agent_business.shared_requests WHERE request_key=%s',(key,))
            if state and state['status'] in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):
                raise RuntimeError(state['status']+': '+(state['error'] or ''))
            # A process can die after the adapter saves its paid response but
            # before the shared ledger commits SUCCEEDED. Reuse that response;
            # never charge again simply because the ledger still says RUNNING.
            if cache.exists():
                try:
                    text=json.loads(cache.read_text('utf-8'))['text']
                    items,counts=alpha.metadata(text)
                    if counts[1]!=page_number or (not items and counts[0]>0):
                        raise ValueError('Page metadata does not match checkpoint')
                except (ValueError,KeyError,TypeError,OSError) as exc:
                    raise RuntimeError('CACHE_REPAIR_REQUIRED: saved response must be inspected before any paid retry') from exc
                if not state or state['status']!='SUCCEEDED':
                    db.one("""INSERT INTO wechat_agent_business.shared_requests(request_key,arguments,status,attempts,response_path)
                        VALUES(%s,%s,'SUCCEEDED',0,%s) ON CONFLICT(request_key) DO UPDATE SET
                        status='SUCCEEDED',response_path=excluded.response_path,error=NULL,updated_at=now() RETURNING request_key""",
                        (key,Jsonb(args),str(cache)))
                return key,text,True
            if state and state['status']=='SUCCEEDED':
                raise RuntimeError('CACHE_REPAIR_REQUIRED: successful paid response file is missing')
            if cache_only:
                raise RuntimeError('CACHE_ONLY_PAUSED: no saved response; paid request not permitted by this plan')
            if state and state['attempts']>=3:raise RuntimeError('RETRY_LIMIT: shared page attempts exhausted')
            channel=db.one("SELECT state FROM collection_channels WHERE channel_id='alphapai'")
            if channel and channel['state'] in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):
                raise RuntimeError(channel['state'])
            db.one("""INSERT INTO wechat_agent_business.shared_requests(request_key,arguments,status,attempts)
                VALUES(%s,%s,'RUNNING',1) ON CONFLICT(request_key) DO UPDATE SET status='RUNNING',
                attempts=wechat_agent_business.shared_requests.attempts+1,updated_at=now() RETURNING request_key""",(key,Jsonb(args)))
            try:
                # Existing adapter enforces the global daily call budget and records each call.
                text=provider_request(args,cache,request_key=key,plan_id=plan_id)
                db.one("UPDATE wechat_agent_business.shared_requests SET status='SUCCEEDED',response_path=%s,error=NULL,updated_at=now() WHERE request_key=%s RETURNING request_key",(str(cache),key))
                return key,text,False
            except Exception as exc:
                from wi_channels import sanitize
                error=sanitize(str(exc))[:700];status='FAILED'
                if 'BUDGET_PAUSED' in error:
                    db.one("UPDATE wechat_agent_business.shared_requests SET status='BUDGET_PAUSED',attempts=GREATEST(0,attempts-1),error=%s,updated_at=now() WHERE request_key=%s RETURNING request_key",(error,key))
                    raise

                for name,pattern in [('AUTH_REQUIRED','401|403|授权|登录|expired|AUTH_REQUIRED'),('QUOTA_EXHAUSTED','额度|积分|quota|QUOTA_EXHAUSTED'),('RATE_LIMITED','429|限流|RATE_LIMITED')]:
                    if re.search(pattern,error,re.I):status=name;break
                db.one('UPDATE wechat_agent_business.shared_requests SET status=%s,error=%s,updated_at=now() WHERE request_key=%s RETURNING request_key',(status,error,key))
                raise
        finally:guard.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))',('wechat-shared-page:'+key,))

def parse_page(text):
    items,counts=alpha.metadata(text);bodies={}
    ids={item['provider_article_id'] for item in items};boundaries=[]
    for heading in re.finditer(r'^## [^\n]+(?:\n|$)',text,re.M):
        # Only a contiguous metadata preamble with an actual response article
        # id opens a new record. Markdown headings inside the body are content.
        lines=text[heading.end():].splitlines();index=0;pid=None
        while index<len(lines) and not lines[index].strip():index+=1
        while index<len(lines):
            m=re.match(r'^- (id|supplierId|公众号|发布时间|原文链接|股票|标签|作者)：(.*)$',lines[index])
            if not m:break
            if m[1]=='id':pid=m[2].strip()
            index+=1
        if pid in ids:boundaries.append((heading.start(),heading.end(),pid,index))
    if len(boundaries)!=len(items):raise ValueError('ARTICLE_BOUNDARY_MISMATCH: preserve response for review')
    for i,(_,content_start,pid,index) in enumerate(boundaries):
        end=boundaries[i+1][0] if i+1<len(boundaries) else len(text)
        lines=text[content_start:end].splitlines()
        bodies[pid]='\n'.join(lines[index:]).strip()
    return [{**item,'body':bodies.get(item['provider_article_id'],'')} for item in items],counts

def save_body(account,item,start_date,end_date,evidence):
    if not source_matches(account,item):return {'status':'SOURCE_MISMATCH'}
    if not start_date<=item['published_at'][:10]<=end_date:return {'status':'OUT_OF_RANGE'}
    body=item.get('body','');reason=body_admission_reason(item['title'],body)
    url=alpha.stable(item['original_url'])
    with db.connection() as guard:
        guard.execute('SELECT pg_advisory_lock(hashtextextended(%s,0))',('wechat-shared-article:'+url,))
        try:
            old=db.one('SELECT id FROM articles WHERE url IN (%s,%s)',(url,url.replace('https:','http:',1)))
            if old:
                old_body=db.one("SELECT document->>'markdown' body,title FROM articles WHERE id=%s",(old['id'],))
                if not body_admission_reason(old_body['title'],old_body['body']):return {'status':'EXISTING','article_id':old['id']}
            if reason:
                from wechat_public_body import retrieve
                fetched=retrieve(account,{**item,'original_url':url})
                if 'article' not in fetched:return fetched
                doc=fetched['article']
                doc['url']=url
                doc.setdefault('metadata',{})['directory_evidence']=evidence
                saved=db.save_article(doc)
                return {'status':'BODY_UPDATED' if old else 'SAVED','article_id':saved['id']}
            saved=db.save_article(dict(url=url,title=item['title'],publisher=account['matched_name'],published_at=item['published_at'],
                source_kind='wechat',integrity_status='PARTIAL_CONTENT',analysis_allowed=False,markdown=body,paragraphs=[],
                metadata={'whitelist_id':account['whitelist_id'],'content_source':'ALPHAPAI_AUTHORIZED_MCP',
                          'completeness':'UNVERIFIED_PROVIDER_BODY','evidence':evidence,'collector':'wechat-collector-core'}))
            return {'status':'BODY_UPDATED' if old else 'SAVED','article_id':saved['id']}
        finally:guard.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))',('wechat-shared-article:'+url,))

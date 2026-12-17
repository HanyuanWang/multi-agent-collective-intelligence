"""Rabyte AlphaPai metadata history in the existing PostgreSQL queue. No LLM."""
from __future__ import annotations
import asyncio,base64,calendar,csv,hashlib,json,os,re,sys,time
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
import wi_db as db
from psycopg.types.json import Jsonb
ROOT=db.ROOT
RUNTIME=ROOT/'runtime'/'alphapai-lite'
sys.path.insert(0,str(RUNTIME))
try:
 from oauth_connection import load,RESOURCE
 ALPHAPAI_AVAILABLE=True
except ImportError:
 # Alpha派 的 OAuth 客户端由本机授权流程生成在 runtime/alphapai-lite/。
 # 没有完成授权时该通道不可用，但不应该影响工作台其他功能启动。
 ALPHAPAI_AVAILABLE=False
 RESOURCE=''
 def load():
  raise RuntimeError('Alpha派 通道未授权：缺少 runtime/alphapai-lite/oauth_connection.py，请先在本机完成授权')
RUN='alphapai-2026-20261114'
START='2026-01-01'; END='2026-11-14'
EXPORT=ROOT/'deliveries'/RUN
BUDGET=300
ALIASES={'晚点 LatePost':'晚点LatePost','红杉中国（HongShan）':'红杉中国','金沙江创投 GSR Ventures':'金沙江创投'}
def norm(s):return re.sub(r'\s+','',s).casefold()
def manifest():return json.loads((ROOT/'alpha_whitelist.json').read_text('utf-8'))['entries']
def records(text):
    out=[]
    for line in text.splitlines():
        if not line.startswith('|'):continue
        cells=[s.strip() for s in line.strip('|').split('|')]
        if cells and re.match(r'^RWX',cells[0]) and len(cells)>=4:
            out.append(dict(account_id=cells[0],supplier_id=cells[1],name=cells[2],description=cells[3]))
    return out
def metadata(text):
    rows=[]
    for section in re.split(r'^## ',text,flags=re.M)[1:]:
        fields={}
        for line in section.splitlines()[1:12]:
            m=re.match(r'^- ([^：]+)：(.*)$',line)
            if m:fields[m[1]]=m[2].strip()
        if not fields.get('id'):continue
        rows.append({'provider_article_id':fields['id'],'title':re.sub(r'^\d+\.\s*','',section.splitlines()[0]),
          'account_name':fields.get('公众号',''),'published_at':fields.get('发布时间',''),
          'original_url':fields.get('原文链接','')})
    m=re.search(r'共\s*(\d+)\s*条，当前第\s*(\d+)/(\d+)\s*页',text)
    if not m and not any(s in text for s in ('未找到','暂无','共 0 条')):
        raise ValueError('Unrecognized provider metadata response; checkpoint not advanced')
    return rows,([int(x) for x in m.groups()] if m else [0,1,1])
def permitted(url,biz):
    p=urlsplit(url)
    return p.scheme in ('https','http') and p.hostname=='mp.weixin.qq.com' and not p.username and parse_qs(p.query).get('__biz')==[biz]
def stable(url):
    from wi_acquisition import canonical_url
    return canonical_url(re.sub(r'^http:','https:',url))
async def _call(tool,args):
    from wi_alphapai_transport import call as transport_call
    return await transport_call(RESOURCE,load()['access_token'],tool,args)

def call(tool,args,job_id=None):
    from wi_channels import ChannelBlocked,sanitize
    assert tool in ('search_wechat_accounts','search_wechat_articles','hello')
    with db.connection() as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtext('alphapai-budget'))")
        used=c.execute("SELECT count(*) AS n FROM alphapai_calls WHERE (started_at AT TIME ZONE 'Asia/Shanghai')::date=(now() AT TIME ZONE 'Asia/Shanghai')::date").fetchone()['n']
        if used>=BUDGET:
            raise ChannelBlocked('alphapai','QUOTA_EXHAUSTED','本地 Alpha派日调用预算300次已用完',next_allowed_condition='次日预算窗口或明确调整本地预算')
        cid=db.uid()
        c.execute("INSERT INTO alphapai_calls(id,job_id,tool,arguments) VALUES(%s,%s,%s,%s)",(cid,job_id,tool,Jsonb(args)))
    try:
        result=asyncio.run(_call(tool,args))
        txt='\n'.join(x.text for x in result.content if x.type=='text')
        if result.isError:
            error=sanitize(txt)[:800]
            state='AUTH_REQUIRED' if re.search(r'授权|登录|401|403|expired|unauthorized',error,re.I) else 'QUOTA_EXHAUSTED' if re.search(r'积分|余额|额度|quota|credit',error,re.I) else 'RATE_LIMITED' if re.search(r'频繁|限流|429|rate.limit',error,re.I) else None
            if state:raise ChannelBlocked('alphapai',state,error,next_allowed_condition='依服务商条件恢复；不自动重试')
            raise RuntimeError(error)
        output=records(txt) if tool=='search_wechat_accounts' else metadata(txt) if tool=='search_wechat_articles' else {'ok':True}
        db.one("UPDATE alphapai_calls SET status='SUCCEEDED',response_metadata=%s,finished_at=now() WHERE id=%s RETURNING id",(Jsonb(output),cid))
        return output
    except Exception as e:
        msg=sanitize(str(e))[:1200]
        db.one("UPDATE alphapai_calls SET status='FAILED',error=%s,finished_at=now() WHERE id=%s RETURNING id",(msg,cid))
        if re.search(r'HTTP 401|invalid_grant|AUTH_REQUIRED',msg):raise ChannelBlocked('alphapai','AUTH_REQUIRED','Alpha派授权失效',next_allowed_condition='恢复官方授权后重试') from None
        raise
def initialize():
    db.migrate()
    EXPORT.mkdir(parents=True,exist_ok=True)
    originals=ROOT.parent/'integrations/ai_info_agent/registry/original-20260826'
    src=json.loads((originals/'sources.json').read_text('utf-8'))
    assert hashlib.sha256((originals/src['provenance']['archive']).read_bytes()).hexdigest()==src['provenance']['sha256']
    assert len({entry['whitelist_id'] for entry in manifest()}) == len(manifest()), 'Duplicate whitelist IDs'
    snapshot={'at':datetime.now(timezone.utc).isoformat(),'registry_provenance':src['provenance'],
       'articles':db.rows('SELECT integrity_status,count(*) FROM articles GROUP BY 1'),
       'alpha_accounts':db.rows('SELECT * FROM alpha_whitelist_accounts'),
       'channels':db.rows("SELECT * FROM collection_channels WHERE channel_id IN ('weread','public_wechat')")}
    path=EXPORT/'baseline.json'
    if not path.exists():path.write_text(json.dumps(snapshot,ensure_ascii=False,indent=2,default=str),'utf-8')
def match_accounts():
    old=json.loads((ROOT.parent/'integrations/ai_info_agent/config/wechat_accounts.json').read_text('utf-8'))['accounts']
    known={norm(a['name']):a for a in old if a.get('identity_verification')}
    pilot=json.loads((ROOT/'acceptance/alphapai-lite-pilot-20261114/report.json').read_text('utf-8'))['accounts']
    for ent in manifest():
        row=db.one('SELECT * FROM alpha_whitelist_accounts WHERE whitelist_id=%s',(ent['whitelist_id'],))
        if row['last_checked_at']:continue
        name=ALIASES.get(ent['account_name'],ent['account_name'])
        cached=[p for p in pilot if norm(p['whitelist_name'])==norm(ent['account_name'])]
        candidates=[{'account_id':p['account_id'],'supplier_id':p['supplier_id'],'name':p['matched_name'],'description':p['description']} for p in cached] if cached else call('search_wechat_accounts',{'word':name,'pageNum':1,'pageSize':20})
        exact=[c for c in candidates if norm(c['name'])==norm(name)]
        selected=exact[0] if len(exact)==1 else None
        history=known.get(norm(name))
        expected=base64.b64encode(history['book_id'].removeprefix('MP_WXS_').encode()).decode() if history else None
        name_only=json.loads((ROOT/'alpha_whitelist.json').read_text('utf-8')).get('identity_policy')=='NAME_ONLY'
        status='MATCHED' if selected and (name_only or expected==selected['supplier_id']) else 'IDENTITY_PENDING' if candidates else 'NOT_FOUND'
        evidence={'candidates':candidates,'historical_identity':history,'expected_biz':expected,'provider':'ALPHAPAI','cached_pilot':bool(cached),'reason':'历史已核实标识与Alpha派同名标识一致' if status=='MATCHED' else '需要原始主体归属证据或标识冲突复核'}
        if name_only:evidence.update(identity_policy='NAME_ONLY',ownership_verified=False,reason='按用户授权以精确账号名称匹配，不要求主体归属证明')
        db.one('''UPDATE alpha_whitelist_accounts SET matched_name=%s,biz=%s,identity_status=%s,enabled=%s,
            last_checked_at=now(),identity_evidence=%s WHERE whitelist_id=%s RETURNING whitelist_id''',
            ((selected or {}).get('name'),(selected or {}).get('supplier_id'),status,status=='MATCHED',Jsonb(evidence),ent['whitelist_id']))
        print(json.dumps({'account':name,'status':status},ensure_ascii=False),flush=True)
        if not cached:time.sleep(2)
def queue_window(account,start,end,page=1):
    payload={'collection_run':RUN,'whitelist_id':account['whitelist_id'],'start_date':start,'end_date':end,'page':page,'collection_only':True}
    return db.enqueue('alphapai_history',payload,'alphapai:'+account['whitelist_id']+':'+start+':'+end+':'+str(page))
def seed(limit=0):
    accounts=db.rows("SELECT * FROM alpha_whitelist_accounts WHERE enabled AND identity_status='MATCHED' ORDER BY stage,created_at,whitelist_id")
    if limit:accounts=accounts[:limit]
    for a in accounts:
        for month in range(1,12):
            start=f'2026-{month:02d}-01';end=min(END,f'2026-{month:02d}-{calendar.monthrange(2026,month)[1]}')
            db.one('''INSERT INTO alphapai_history_windows(whitelist_id,start_date,end_date) VALUES(%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING whitelist_id''',(a['whitelist_id'],start,end))
            queue_window(a,start,end)
def save_link(item,account,job):
    url=stable(item['original_url'])
    existing=db.one('SELECT * FROM articles WHERE url IN (%s,%s) AND duplicate_of IS NULL ORDER BY analysis_allowed DESC LIMIT 1',(url,url.replace('https:','http:',1)))
    new=False
    if not existing:
        document={'url':url,'title':item['title'],'publisher':account['matched_name'],'published_at':item['published_at'],
          'source_kind':'wechat','integrity_status':'TITLE_ONLY','analysis_allowed':False,'markdown':'','paragraphs':[],
          'metadata':{'source_provider':'ALPHAPAI','whitelist_id':account['whitelist_id'],'provider_article_id':item['provider_article_id'],'collection_job_id':job['id']}}
        existing=db.save_article(document,job['id']);new=True
    inserted=db.one('''INSERT INTO alphapai_article_links(id,article_id,whitelist_id,account_name,account_identifier,
        title,published_at,original_url,canonical_url,provider_article_id,collection_job_id)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id''',
        (db.uid(),existing['id'],account['whitelist_id'],account['matched_name'],account['biz'],item['title'],item['published_at'],
         item['original_url'],url,item['provider_article_id'],job['id']))
    return bool(inserted),new
def body_batch_gate():
    policy=EXPORT/'batch-policy.json'
    if not policy.exists():return None
    pending=db.one("""SELECT count(*) AS n FROM alphapai_article_links l JOIN articles a ON a.id=l.article_id
        WHERE NOT (a.analysis_allowed AND a.integrity_status IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'))""")['n']
    active=db.one("""SELECT count(*) AS n FROM alphapai_article_links l JOIN articles a ON a.id=l.article_id
        JOIN jobs j ON j.id=l.fetch_job_id WHERE j.payload ? 'body_batch_id'
        AND NOT (a.analysis_allowed AND a.integrity_status IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'))""")['n']
    if active or pending>=100:
        return {'business_state':'BLOCKED','reason':'BODY_BATCH_REQUIRED: finish the current 100-article body batch before more links',
                'remaining_body_articles':pending,'current_batch_remaining':active,'request_sent':False}
    return None

def history_page(job):
    gate=body_batch_gate()
    if gate:return gate
    p=job['payload'];a=db.one('SELECT * FROM alpha_whitelist_accounts WHERE whitelist_id=%s',(p['whitelist_id'],))
    if not a or not a['enabled'] or a['identity_status']!='MATCHED':return {'business_state':'BLOCKED','reason':'IDENTITY_PENDING'}
    window=db.one('SELECT * FROM alphapai_history_windows WHERE whitelist_id=%s AND start_date=%s AND end_date=%s',(a['whitelist_id'],p['start_date'],p['end_date']))
    if window['next_page']>p['page'] or window['state']=='PROVIDER_EXHAUSTED':
        if window['state']=='RUNNING':queue_window(a,p['start_date'],p['end_date'],window['next_page'])
        return {'cached_checkpoint':True}
    args={'sourceName':a['matched_name'],'startDate':p['start_date'],'endDate':p['end_date'],'excludeContent':True,'pageNum':p['page'],'pageSize':20}
    cached=db.one("SELECT response_metadata FROM alphapai_calls WHERE job_id=%s AND tool='search_wechat_articles' AND status='SUCCEEDED' ORDER BY started_at DESC LIMIT 1",(job['id'],))
    items,counts=cached['response_metadata'] if cached else call('search_wechat_articles',args,job['id'])
    total,page,pages=counts
    if page!=p['page']:raise ValueError('Provider page mismatch')
    if total>0 and not items:raise ValueError('Provider advertised articles but returned an empty parsed page; checkpoint retained')
    for item in items:
        if not item['title'] or not p['start_date']<=item['published_at'][:10]<=p['end_date']:raise ValueError('Provider date/title validation failed')
        if norm(item['account_name'])!=norm(a['matched_name']) or not permitted(item['original_url'],a['biz']):
            db.one("UPDATE alphapai_history_windows SET state='IDENTITY_PENDING',stop_reason='returned account/link identity mismatch' WHERE whitelist_id=%s AND start_date=%s AND end_date=%s RETURNING whitelist_id",(a['whitelist_id'],p['start_date'],p['end_date']))
            return {'business_state':'BLOCKED','reason':'Returned account/link identity mismatch; no page saved'}
    added=new=0
    for item in items:
        x,y=save_link(item,a,job);added+=x;new+=y
    previous=db.one("SELECT response_metadata FROM alphapai_calls WHERE tool='search_wechat_articles' AND status='SUCCEEDED' AND arguments->>'sourceName'=%s AND arguments->>'startDate'=%s AND arguments->>'endDate'=%s AND (arguments->>'pageNum')::integer=%s ORDER BY started_at DESC LIMIT 1",(a['matched_name'],p['start_date'],p['end_date'],page-1)) if page>1 else None
    repeated=bool(previous and {x['provider_article_id'] for x in previous['response_metadata'][0]}=={x['provider_article_id'] for x in items})
    if repeated and items and page<pages:
        db.one("UPDATE alphapai_history_windows SET state='PAGINATION_STALLED',stop_reason='page returned no new article IDs' WHERE whitelist_id=%s AND start_date=%s AND end_date=%s RETURNING whitelist_id",(a['whitelist_id'],p['start_date'],p['end_date']))
        return {'business_state':'PARTIAL','reason':'Pagination stalled; checkpoint retained'}
    state='PROVIDER_EXHAUSTED' if page>=pages or not items else 'RUNNING'
    # Provider exhaustion is not proof of complete platform history.
    db.one('''UPDATE alphapai_history_windows SET next_page=%s,pages_done=pages_done+1,returned_count=returned_count+%s,
       total_reported=%s,provider_pages=%s,state=%s,stop_reason=%s,updated_at=now()
       WHERE whitelist_id=%s AND start_date=%s AND end_date=%s RETURNING whitelist_id''',
       (page+1,len(items),total,pages,state,'provider pages exhausted; absolute history coverage unproven' if state=='PROVIDER_EXHAUSTED' else '',a['whitelist_id'],p['start_date'],p['end_date']))
    if state=='RUNNING':queue_window(a,p['start_date'],p['end_date'],page+1)
    return {'returned':len(items),'new_links':added,'new_articles':new,'page':page,'provider_pages':pages,'coverage':state,'llm_calls':0}
def queue_bodies():
    batch_mode=(EXPORT/'batch-policy.json').exists()
    if batch_mode:
        active=db.one('''SELECT count(*) AS n FROM alphapai_article_links l JOIN articles a ON a.id=l.article_id
            JOIN jobs j ON j.id=l.fetch_job_id WHERE j.payload ? 'body_batch_id'
            AND NOT (a.analysis_allowed AND a.integrity_status IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'))''')['n']
        if active:return {'current_batch_remaining':active,'created':0}
    batch_id='alpha-body-'+db.uid() if batch_mode else None
    query='''SELECT l.*,a.analysis_allowed,a.integrity_status FROM alphapai_article_links l JOIN articles a ON a.id=l.article_id
        WHERE l.fetch_job_id IS NULL AND NOT (a.analysis_allowed AND a.integrity_status IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'))
        ORDER BY l.discovered_at,l.id'''+(' LIMIT 100' if batch_mode else '')
    for r in db.rows(query):
        if r['analysis_allowed'] and r['integrity_status'] in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'):continue
        payload={'url':r['canonical_url'],'source_kind':'wechat','store_content':True,'allow_model':False,
          'collection_only':True,'collection_run':RUN,'title':r['title'],'publisher':r['account_name'],'published_at':r['published_at']}
        if batch_mode:payload.update(body_batch_id=batch_id,body_batch_size=100)
        job=db.enqueue('acquire',payload,'alphapai-body:'+r['article_id'])
        db.one('UPDATE alphapai_article_links SET fetch_job_id=%s WHERE id=%s RETURNING id',(job['id'],r['id']))
def export():
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        return _export_snapshot(conn)

def _export_snapshot(conn):
    def rows(sql,args=()):return conn.execute(sql,args).fetchall()
    def one(sql,args=()):return conn.execute(sql,args).fetchone()
    EXPORT.mkdir(parents=True,exist_ok=True)
    links=rows('SELECT article_id,account_name,account_identifier,whitelist_id,title,published_at,original_url,provider_article_id,discovered_at,source_provider,collection_job_id FROM alphapai_article_links ORDER BY account_name,published_at')
    fields=['article_id','account_name','account_identifier','whitelist_id','title','published_at','original_url','provider_article_id','discovered_at','source_provider','collection_job_id']
    def csvfile(name,rows,columns):
        temp=EXPORT/(name+'.'+db.uid()+'.tmp')
        with temp.open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=columns);w.writeheader();w.writerows(rows)
        os.replace(temp,EXPORT/name)
    csvfile('wechat_article_links.csv',links,fields)
    bodies=rows('''SELECT l.article_id,l.account_name,l.title,l.original_url,a.integrity_status,a.analysis_allowed,
      length(COALESCE(a.document->>'markdown','')) AS text_length,
      CASE WHEN a.integrity_status<>'TITLE_ONLY' THEN a.last_checked_at ELSE NULL END AS fetched_at,
      COALESCE(j.error,'') AS fetch_error,j.status AS job_status FROM alphapai_article_links l JOIN articles a ON a.id=l.article_id
      LEFT JOIN jobs j ON j.id=l.fetch_job_id ORDER BY l.account_name,l.published_at''')
    mapping={'FULL_VERIFIED':'FULL_TEXT','TEXT_COMPLETE_ASSETS_PARTIAL':'FULL_TEXT','PARTIAL_CONTENT':'PARTIAL_TEXT','TITLE_ONLY':'TITLE_ONLY','ACCESS_RESTRICTED':'ACCESS_RESTRICTED','PARSE_FAILED':'FETCH_FAILED'}
    for b in bodies:
        b['content_status']=mapping.get(b.pop('integrity_status'),'FETCH_FAILED')
        b.pop('analysis_allowed')
        job_status=b.pop('job_status')
        if b['content_status']=='TITLE_ONLY' and job_status in ('auth_required','rate_limited'):b['content_status']='ACCESS_RESTRICTED'
        elif b['content_status']=='TITLE_ONLY' and job_status=='failed':b['content_status']='FETCH_FAILED'
    csvfile('wechat_fulltext_results.csv',bodies,['article_id','account_name','title','original_url','text_length','fetched_at','fetch_error','content_status'])
    baseline=json.loads((EXPORT/'baseline.json').read_text('utf-8'))['at']
    write_counts=one('''SELECT count(DISTINCT l.article_id) AS linked_article_records,
      count(DISTINCT l.article_id) FILTER (WHERE EXISTS (SELECT 1 FROM article_versions v
        WHERE v.article_id=l.article_id AND v.version=1 AND v.document->'metadata'->>'source_provider'='ALPHAPAI')) AS inserted_article_records,
      count(DISTINCT l.article_id) FILTER (WHERE EXISTS (SELECT 1 FROM article_versions v
        WHERE v.article_id=l.article_id AND v.created_at<%s::timestamptz
          AND v.document->>'integrity_status' IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'))) AS existing_fulltext_records,
      count(DISTINCT l.article_id) FILTER (WHERE a.integrity_status IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL')
        AND NOT EXISTS (SELECT 1 FROM article_versions v WHERE v.article_id=l.article_id AND v.created_at<%s::timestamptz
          AND v.document->>'integrity_status' IN ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'))) AS new_fulltext_records
      FROM alphapai_article_links l JOIN articles a ON a.id=l.article_id''',(baseline,baseline))
    progress={'at':datetime.now(timezone.utc).isoformat(),'run_id':RUN,'target_start':START,'target_end':END,
      'whitelist_count':len(manifest()),'call_budget_per_day':BUDGET,
      'accounts':rows('SELECT whitelist_id,account_name,matched_name,biz,identity_status FROM alpha_whitelist_accounts ORDER BY stage,account_name'),
      'windows':rows('SELECT * FROM alphapai_history_windows ORDER BY whitelist_id,start_date'),
      'article_links':len(links),'months':rows("SELECT substring(published_at,1,7) AS month,count(*) FROM alphapai_article_links GROUP BY 1 ORDER BY 1"),
      'database_writes':write_counts,
      'missing_identity':rows("SELECT identity_status,count(*) FROM alpha_whitelist_accounts GROUP BY 1"),
      'coverage':rows('SELECT account_name,min(published_at),max(published_at),count(*) FROM alphapai_article_links GROUP BY 1'),
      'body_counts':{s:sum(b['content_status']==s for b in bodies) for s in set(mapping.values())},
      'jobs':rows("SELECT kind,status,count(*) FROM jobs WHERE payload->>'collection_run'=%s GROUP BY 1,2",(RUN,)),
      'calls':rows("SELECT tool,status,count(*),sum(cost) AS known_cost FROM alphapai_calls GROUP BY 1,2"),
      'cost_note':'费用接口未返回时记录null；不等同免费','absolute_history_complete':False}
    temp=EXPORT/('wechat_collection_progress.'+db.uid()+'.tmp')
    temp.write_text(json.dumps(progress,ensure_ascii=False,indent=2,default=str),'utf-8')
    os.replace(temp,EXPORT/'wechat_collection_progress.json')
    return progress
def run(limit,kinds=None):
    kinds=kinds or ['alphapai_history','acquire']
    import wi_worker as worker
    completed=0
    while completed<limit:
        with db.connection() as c:
            c.execute("""UPDATE jobs SET status='retry_wait',worker_token=NULL,lease_until=NULL WHERE
                payload->>'collection_run'=%s AND status='running' AND lease_until<now() AND attempts<max_attempts""",(RUN,))
            job=c.execute("""UPDATE jobs SET status='running',attempts=attempts+1,worker_token=%s,lease_until=now()+interval '5 minutes',updated_at=now()
              WHERE id=(SELECT id FROM jobs WHERE payload->>'collection_run'=%s AND kind=ANY(%s)
                AND status IN ('queued','retry_wait') AND NOT paused AND available_at<=now() AND attempts<max_attempts
                ORDER BY CASE WHEN kind='alphapai_history' THEN 0 ELSE 1 END,created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *""",(worker.WORKER_TOKEN,RUN,kinds)).fetchone()
        if not job:break
        worker.run_job(job);completed+=1
        result=db.one('SELECT status,error,result FROM jobs WHERE id=%s',(job['id'],))
        print(json.dumps({'job':job['id'],'kind':job['kind'],**result},ensure_ascii=False,default=str),flush=True)
        export()
        if job['kind']=='alphapai_history' and result['status'] in ('auth_required','quota_exhausted','rate_limited'):break
        time.sleep(2)
    return completed
if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['init','match','seed','run','bodies','export']);parser.add_argument('--limit',type=int,default=5);args=parser.parse_args()
    if args.command=='init':initialize()
    elif args.command=='match':match_accounts()
    elif args.command=='seed':seed(args.limit)
    elif args.command=='run':run(args.limit)
    elif args.command=='bodies':queue_bodies()
    result=export()
    print(json.dumps({'links':result['article_links'],'body_counts':result['body_counts'],'calls':result['calls']},ensure_ascii=False,default=str))

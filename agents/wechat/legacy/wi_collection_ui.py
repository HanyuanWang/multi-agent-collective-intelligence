"""Explicit user-submitted collection only; never consumes legacy jobs."""
import asyncio,json,threading,time,re,os,subprocess,sys
from datetime import datetime,timedelta,timezone
from fastapi import APIRouter,HTTPException
from pydantic import BaseModel,Field
import wi_db as db
import wi_alphapai as alpha
from psycopg.types.json import Jsonb
from wi_channels import sanitize
router=APIRouter(prefix='/api/collection-ui');STOP=threading.Event();WAKE=threading.Event();START_LOCK=threading.Lock();THREAD=None;WORKER_ERROR=None
BJ=timezone(timedelta(hours=8))
# 讯兔 Alpha派 本机授权：只在本机弹一次 OAuth，凭据落在 runtime/alphapai-lite/credentials.dpapi。
ALPHA_DIR=db.ROOT/'runtime'/'alphapai-lite'
ALPHA_STATUS=ALPHA_DIR/'status.json'
ALPHA_CREDS=ALPHA_DIR/'credentials.dpapi'
ALPHA_URL_FILE=ALPHA_DIR/'authorization-url.txt'
AUTH_LOCK=threading.Lock()
AUTH={'proc':None,'started_at':0.0,'url':''}
AUTH_WINDOW=900
def _alpha_auth_file():
 try:return json.loads(ALPHA_STATUS.read_text('utf-8'))
 except Exception:return {}
def _alpha_auth_phase():
 st=_alpha_auth_file();proc=AUTH['proc'];alive=bool(proc and proc.poll() is None)
 started=float(st.get('started_at') or AUTH['started_at'] or 0)
 creds=ALPHA_CREDS.exists()
 if alive and time.time()-started<AUTH_WINDOW:return 'WAITING',st,creds,started,alive
 if creds:return ('CONNECTED' if st.get('status')=='AUTHORIZED' else 'CONNECTED_STALE'),st,creds,started,alive
 if st.get('status')=='FAILED':return 'FAILED',st,creds,started,alive
 return 'DISCONNECTED',st,creds,started,alive
@router.get('/alpha-auth')
def alpha_auth_state():
 phase,st,creds,started,alive=_alpha_auth_phase()
 return {'phase':phase,'credential_present':creds,'status':st.get('status') or '','error':st.get('error') or '','started_at':started or None,'authorize_url':(AUTH['url'] if alive else ''),'can_authorize':not alive}
@router.post('/alpha-auth')
def alpha_auth_start():
 with AUTH_LOCK:
  proc=AUTH['proc']
  if proc and proc.poll() is None:
   try:proc.terminate()
   except Exception:pass
   deadline=time.time()+3
   while proc.poll() is None and time.time()<deadline:time.sleep(0.1)
   if proc.poll() is None:
    try:proc.kill()
    except Exception:pass
   AUTH['url']=''
  started=time.time();env=dict(os.environ)
  env['ALPHA_NO_BROWSER']='1';env['PYTHONIOENCODING']='utf-8'
  flags=getattr(subprocess,'CREATE_NO_WINDOW',0) if os.name=='nt' else 0
  AUTH['proc']=subprocess.Popen([sys.executable,'-B',str(ALPHA_DIR/'oauth_connection.py'),'login'],
   cwd=str(ALPHA_DIR),env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)
  AUTH['started_at']=started;AUTH['url']=''
 url=''
 deadline=time.time()+8
 while time.time()<deadline:
  try:
   if ALPHA_URL_FILE.stat().st_mtime>=started-2:
    url=ALPHA_URL_FILE.read_text('utf-8').strip()
    if url.startswith('https://'):break
  except OSError:pass
  time.sleep(0.2)
 AUTH['url']=url if url.startswith('https://') else ''
 if not AUTH['url']:
  alive=AUTH['proc'].poll() is None
  return {'phase':'WAITING' if alive else 'FAILED','authorize_url':'','message':'授权链接尚未生成，请稍后再点一次'}
 return {'phase':'WAITING','authorize_url':AUTH['url'],'message':'已生成授权链接，请在新页面用讯兔账号登录并同意'}
def init():
 with db.connection() as c:
  c.execute("CREATE TABLE IF NOT EXISTS ui_collection_runs(id text PRIMARY KEY,status text NOT NULL,payload jsonb NOT NULL,checkpoint jsonb NOT NULL DEFAULT '{}',result jsonb NOT NULL DEFAULT '{}',error text,created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now())")
def accounts():
 return db.rows("SELECT whitelist_id,account_name,matched_name,identity_status,enabled FROM alpha_whitelist_accounts ORDER BY stage,whitelist_id")
class Request(BaseModel):
 mode:str='keyword'
 keyword:str=Field(default='',max_length=50)
 account_ids:list[str]=Field(default_factory=list,max_length=1000)
 match_scope:str='title'
 start_date:str=''
 end_date:str=''
 max_calls:int=Field(default=10,ge=1,le=100)
@router.get('/state')
def state():return {'accounts':accounts(),'runs':db.rows('SELECT * FROM ui_collection_runs ORDER BY created_at DESC LIMIT 30'),'today':datetime.now(BJ).date().isoformat(),'daily_call_budget':alpha.BUDGET,'worker_alive':bool(THREAD and THREAD.is_alive()),'worker_error':WORKER_ERROR}
@router.post('/runs')
def submit(r:Request):
 if r.mode not in ('keyword','today'):raise HTTPException(422,'无效采集模式')
 if r.match_scope not in ('title','body'):raise HTTPException(422,'无效匹配范围')
 r.keyword=r.keyword.strip()
 today=datetime.now(BJ).date().isoformat()
 if r.mode=='today':
  r.start_date=r.end_date=today;r.keyword='' 
 try:
  start=datetime.strptime(r.start_date,'%Y-%m-%d');end=datetime.strptime(r.end_date,'%Y-%m-%d')
  if not '2026-01-01'<=r.start_date<=r.end_date<=today:raise ValueError()
 except ValueError:raise HTTPException(422,'日期须在2026年1月1日至今天之间')
 ac=accounts();valid={a['whitelist_id']:a for a in ac if a['identity_status']=='MATCHED' and a['enabled']}
 ids=list(valid) if r.mode=='today' else list(dict.fromkeys(r.account_ids))
 if not ids or any(i not in valid for i in ids):raise HTTPException(422,'请选择已确认身份的白名单公众号')
 if r.mode=='keyword' and not r.keyword.strip():raise HTTPException(422,'请输入关键词')
 start_worker()
 payload=r.model_dump();payload['account_ids']=ids
 # Deduplicate only active identical submissions; subsequent clicks can see newer articles.
 with db.connection() as c:
  c.execute("SELECT pg_advisory_xact_lock(hashtext('ui-collection-submit'))")
  old=c.execute("SELECT id FROM ui_collection_runs WHERE payload=%s AND status IN ('QUEUED','RUNNING')",(Jsonb(payload),)).fetchone()
  if old:WAKE.set();return {**old,'status':'QUEUED','message':'已有相同任务，正在跟踪进度'}
  rid=db.uid();c.execute("INSERT INTO ui_collection_runs(id,status,payload) VALUES(%s,'QUEUED',%s)",(rid,Jsonb(payload)))
 WAKE.set()
 return {'id':rid,'status':'QUEUED','message':'已提交，等待采集器接手'}
@router.post('/runs/{rid}/resume')
def resume(rid:str):
 row=db.one("UPDATE ui_collection_runs SET status='QUEUED',error=NULL,updated_at=now() WHERE id=%s AND status='BUDGET_PAUSED' RETURNING id",(rid,))
 if not row:raise HTTPException(409,'只有批次预算暂停任务可续跑；授权、限流或失败需先解决原因')
 start_worker();WAKE.set()
 return row

def update(rid,**values):
 for k in values:
  assert k in ('status','checkpoint','result','error')
 with db.connection() as c:c.execute('UPDATE ui_collection_runs SET '+','.join(k+'=%s' for k in values)+',updated_at=now() WHERE id=%s',tuple(Jsonb(v) if isinstance(v,dict) else v for v in values.values())+(rid,))
def request(args,cache,request_key=None,plan_id=None):
 unlimited=False
 with db.connection() as c:
  c.execute("SELECT pg_advisory_xact_lock(hashtext('alphapai-budget'))")
  used=c.execute("SELECT count(*) n FROM alphapai_calls WHERE (started_at AT TIME ZONE 'Asia/Shanghai')::date=(now() AT TIME ZONE 'Asia/Shanghai')::date").fetchone()['n']
  if plan_id:
   owner=c.execute("SELECT agent_id FROM wechat_agent_business.collection_plans WHERE plan_id=%s",(plan_id,)).fetchone()
   if owner and owner['agent_id']=='investment':
    config=c.execute("SELECT config->'weekly' config FROM wechat_agent_business.agents WHERE agent_id='investment'").fetchone()['config'] or {}
    limit=config.get('call_budget')
    if type(limit) is not int or limit<=0:raise RuntimeError('BUDGET_PAUSED: investment weekly budget not configured')
    weekly_used=c.execute("""SELECT count(*) n FROM alphapai_calls ac JOIN wechat_agent_business.collection_plans cp ON cp.plan_id=ac.collection_plan_id
     WHERE cp.agent_id='investment' AND (ac.started_at AT TIME ZONE 'Asia/Shanghai')>=date_trunc('week',now() AT TIME ZONE 'Asia/Shanghai')
      AND (ac.started_at AT TIME ZONE 'Asia/Shanghai')<date_trunc('week',now() AT TIME ZONE 'Asia/Shanghai')+interval '7 days'""").fetchone()['n']
    unlimited=config.get('budget_unlimited') is True
    if not unlimited and weekly_used>=limit:raise RuntimeError(f'BUDGET_PAUSED: investment weekly calls {weekly_used}/{limit}; resumes next Beijing Monday or after explicit budget change')
  if not unlimited and used>=alpha.BUDGET:raise RuntimeError('QUOTA_EXHAUSTED: local daily budget')
  cid=db.uid();c.execute("INSERT INTO alphapai_calls(id,tool,arguments,source_request_key,collection_plan_id) VALUES(%s,'search_wechat_articles',%s,%s,%s)",(cid,Jsonb(args),request_key,plan_id))
 try:
  response=asyncio.run(alpha._call('search_wechat_articles',args));txt='\n'.join(x.text for x in response.content if x.type=='text')
  if response.isError:raise RuntimeError(sanitize(txt)[:500])
  alpha.metadata(txt);cache.write_text(json.dumps({'text':txt},ensure_ascii=False),'utf-8')
  db.one("UPDATE alphapai_calls SET status='SUCCEEDED',response_metadata=%s,finished_at=now() WHERE id=%s RETURNING id",(Jsonb({'evidence':str(cache),'actual_cost':None}),cid));return txt
 except Exception as e:
  db.one("UPDATE alphapai_calls SET status='FAILED',error=%s,finished_at=now() WHERE id=%s RETURNING id",(sanitize(str(e))[:500],cid));raise

def keyword_matches(title,body,keyword,scope='title'):
 if not keyword:return True
 text=title if scope=='title' else title+'\n'+body
 # Comma-separated topics are alternatives; components of RSI综述 must all match.
 for group in re.split(r'[,，、;；]+',keyword):
  tokens=re.findall(r'[A-Za-z0-9_]+|[\u3400-\u9fff]+',group)
  if tokens and all(bool(re.search(r'(?<![A-Za-z0-9_])'+re.escape(t)+r'(?![A-Za-z0-9_])',text,re.I)) if t.isascii() else t in text for t in tokens):return True
 return False

def body_admission_reason(title,body):
 text=(body or '').strip()
 if not text:return 'NO_BODY'
 plain=re.sub(r'[#*_\s]+','',text)
 if plain==re.sub(r'[#*_\s]+','',title or ''):return 'TITLE_ONLY'
 if re.fullmatch(r'(?:暂无(?:正文|内容)|正文未提供|无正文|N/A|null|[-—]+)[。.!！]?',text,re.I):return 'NO_BODY'
 if re.match(r'^https?://\S+$',text):return 'LINK_ONLY'
 if re.match(r'^(?:#{1,6}\s*)?(?:摘要|内容摘要|文章摘要|Summary|Abstract)\s*[:：\n]',text,re.I) and not re.search(r'(?:^|\n)(?:#{1,6}\s*)?(?:正文|全文)\s*[:：\n]',text):return 'SUMMARY_ONLY'
 if any(x in text for x in ('环境异常，请完成验证','访问过于频繁，请稍后再试','该内容已被发布者删除')):return 'ACCESS_PAGE'
 return None

def source_matches(ac,item):
 from urllib.parse import urlsplit
 if alpha.norm(item['account_name'])!=alpha.norm(ac['matched_name']):return False
 if (ac.get('identity_evidence') or {}).get('identity_policy')=='NAME_ONLY':
  u=urlsplit(item['original_url'])
  return u.scheme in ('http','https') and u.hostname=='mp.weixin.qq.com' and not u.username
 return alpha.permitted(item['original_url'],ac['biz'])

def execute(run):
 p=run['payload'];cp=dict(run['checkpoint'] or {'account':0,'page':1,'item':0});result=dict(run['result'] or {});used=0
 for key,value in {'returned':0,'matched':0,'existing_articles':0,'filtered':0,'new_articles':0,'provider_bodies':0,'confirmed_full_text':0,'skipped_no_body':0,'calls':0,'article_ids':[],'hits':[],'seen_urls':[],'cost':None,'events':[]}.items():result.setdefault(key,value)
 seen=set(result['seen_urls']);folder=db.ROOT/'deliveries'/'ui-collection'/run['id'];folder.mkdir(parents=True,exist_ok=True)
 def progress(message,phase='RUNNING',**info):
  result['progress']={'message':message,'phase':phase,'at':datetime.now(BJ).isoformat(),'account_index':cp['account']+1,'account_total':len(p['account_ids']),'page':cp['page'],**info}
  result['events']=(result['events']+[result['progress']])[-30:]
  update(run['id'],checkpoint=cp,result=result)
 while cp['account']<len(p['account_ids']) and not STOP.is_set():
  if used>=p['max_calls']:
   progress('已达到本批调用上限，分页检查点已保存','BUDGET_PAUSED');update(run['id'],status='BUDGET_PAUSED');return
  ac=db.one("SELECT * FROM alpha_whitelist_accounts WHERE whitelist_id=%s AND enabled AND identity_status='MATCHED'",(p['account_ids'][cp['account']],))
  if not ac:raise ValueError('IDENTITY_PENDING: account changed')
  channel=db.one("SELECT state FROM collection_channels WHERE channel_id='alphapai' LIMIT 1")
  if channel and channel['state'] in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):raise RuntimeError(channel['state'])
  args={'sourceName':ac['matched_name'],'word':p['keyword'],'startDate':p['start_date'],'endDate':p['end_date'],'pageNum':cp['page'],'pageSize':20,'excludeContent':p.get('match_scope','body')=='title'}
  cache=folder/f"{cp['account']}-{cp['page']}.json"
  if cache.exists():
   progress('读取已保存的分页，继续处理','READING_CACHE',account=ac['matched_name']);txt=json.loads(cache.read_text('utf-8'))['text']
  else:
   used+=1;result['calls']+=1
   progress('正在采集 '+ac['matched_name']+' · 第 '+str(cp['page'])+' 页，等待 Alpha派返回','FETCHING',account=ac['matched_name'])
   txt=request(args,cache)
  items,counts=alpha.metadata(txt)
  if items and counts[1]!=cp['page']:raise ValueError('PAGE_MISMATCH')
  if not items and counts[0]>0:raise ValueError('EMPTY_ADVERTISED_PAGE: 服务商返回空分页，检查点未推进')
  bodies={}
  for section in re.split(r'^## ',txt,flags=re.M)[1:]:
   records,_=alpha.metadata('共 1 条，当前第 1/1 页\n## '+section)
   if not records:continue
   lines=section.splitlines()[1:];idx=0
   while idx<len(lines) and (not lines[idx].strip() or lines[idx].startswith('- ')):idx+=1
   bodies[records[0]['provider_article_id']]='\n'.join(lines[idx:]).strip()
  progress('已返回 '+str(len(items))+' 条，正在核对来源、关键词和入库','PROCESSING',account=ac['matched_name'],page_items=len(items))
  for offset,item in enumerate(items):
   if offset<cp.get('item',0):continue
   if STOP.is_set():break
   result['returned']+=1;body=bodies.get(item['provider_article_id'],'');url=alpha.stable(item['original_url'])
   valid=source_matches(ac,item) and p['start_date']<=item['published_at'][:10]<=p['end_date']
   if not valid or not keyword_matches(item['title'],body,p['keyword'],p.get('match_scope','body')):result['filtered']+=1
   elif body_admission_reason(item['title'],body):
    result['skipped_no_body']+=1
    result.setdefault('body_skip_reasons',{}).setdefault(body_admission_reason(item['title'],body),0)
    result['body_skip_reasons'][body_admission_reason(item['title'],body)]+=1
   elif url not in seen:
    old=db.one('SELECT id,integrity_status FROM articles WHERE url IN (%s,%s)',(url,url.replace('https:','http:',1)))
    if old:
     saved=old;disposition='已在库';result['existing_articles']+=1
    else:
     saved=db.save_article(dict(url=url,title=item['title'],publisher=ac['matched_name'],published_at=item['published_at'],source_kind='wechat',integrity_status='PARTIAL_CONTENT' if body else 'TITLE_ONLY',analysis_allowed=False,markdown=body,paragraphs=[],metadata={'collection_run':run['id'],'whitelist_id':ac['whitelist_id'],'content_source':'ALPHAPAI_AUTHORIZED_MCP','completeness':'UNVERIFIED_PROVIDER_BODY','evidence':str(cache)}))
     disposition='新增入库';result['new_articles']+=1;result['provider_bodies']+=bool(body)
    result['matched']+=1;result['article_ids'].append(saved['id']);result['hits'].append({'id':saved['id'],'title':item['title'],'account':ac['matched_name'],'published_at':item['published_at'],'url':item['original_url'],'disposition':disposition,'content_status':saved['integrity_status']});seen.add(url);result['seen_urls'].append(url)
   cp['item']=offset+1
   progress('已处理 '+str(offset+1)+'/'+str(len(items))+' 条：'+item['title'],'SAVING',account=ac['matched_name'],page_items=len(items))
  if STOP.is_set():break
  if not items or cp['page']>=counts[2]:cp={'account':cp['account']+1,'page':1,'item':0}
  else:cp={'account':cp['account'],'page':cp['page']+1,'item':0}
  update(run['id'],checkpoint=cp,result=result)
  STOP.wait(0.3)
 done=cp['account']>=len(p['account_ids'])
 message=('本次采集结束：新增 '+str(result['new_articles'])+' 篇，已在库 '+str(result['existing_articles'])+' 篇，过滤 '+str(result['filtered'])+' 条') if done else '服务退出，已保存检查点等待继续'
 progress(message,'COMPLETED' if done else 'QUEUED');update(run['id'],status='COMPLETED' if done else 'QUEUED')
 (folder/'result.json').write_text(json.dumps({'result':result,'checkpoint':cp,'coverage':'仅本次服务商可返回范围，不保证全量'},ensure_ascii=False),'utf-8')

def loop():
 global WORKER_ERROR
 try:
  with db.connection() as guard:
   if not guard.execute("SELECT pg_try_advisory_lock(hashtext('ui-collection-worker')) ok").fetchone()['ok']:
    WORKER_ERROR='已有采集器持有队列锁';return
   db.one("UPDATE ui_collection_runs SET status='QUEUED' WHERE status='RUNNING' RETURNING id")
   while not STOP.is_set():
    WAKE.wait(1);WAKE.clear()
    if STOP.is_set():break
    run=db.one("UPDATE ui_collection_runs SET status='RUNNING',updated_at=now() WHERE id=(SELECT id FROM ui_collection_runs WHERE status='QUEUED' ORDER BY created_at LIMIT 1) RETURNING *")
    if not run:continue
    try:execute(run)
    except Exception as e:
     error=sanitize(str(e))[:700];status='FAILED'
     for state,pattern in [('AUTH_REQUIRED','401|403|授权|登录|expired|AUTH_REQUIRED'),('QUOTA_EXHAUSTED','额度|积分|quota|QUOTA_EXHAUSTED'),('RATE_LIMITED','429|限流|RATE_LIMITED')]:
      if re.search(pattern,error,re.I):status=state;break
     update(run['id'],status=status,error=error)
 except Exception as e:WORKER_ERROR=sanitize(str(e))[:500]

def start_worker():
 global THREAD,WORKER_ERROR
 with START_LOCK:
  if THREAD and THREAD.is_alive():return
  init();STOP.clear();WORKER_ERROR=None;THREAD=threading.Thread(target=loop,name='explicit-ui-collection',daemon=True);THREAD.start()

def start():start_worker()

# Display and whitelist controls; collector execution remains unchanged.
import collection_dashboard_api

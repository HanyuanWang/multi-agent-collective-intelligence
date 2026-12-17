"""Durable AI startup AMA collection, ordinary authorized browser interaction only."""
import json,re,uuid,time,hashlib,urllib.request,urllib.parse,threading
import pg_store as s
from fastapi import APIRouter,HTTPException
from browser_cdp import CDP,BrowserBlocked
from browser_executor import SEARCH_JS,DETAIL_JS,browser_status,register_author
from durable_pipeline import persist_discovery
router=APIRouter(prefix='/api/ama')
AMA=re.compile(r'(?<![a-z0-9])ama(?![a-z0-9])|ask\s*me\s*anything|有问必答|问我任何问题|随便问|你问我答|期待.{0,8}提问|带着.{0,8}问题来问',re.I)
AI=re.compile(r'(?<![a-z])AI(?![a-z])|人工智能|大模型|智能体|机器人|具身|(?<![a-z0-9])(?:AI4S|RSI|VLA|LLM)(?![a-z0-9])|模型自进化|端侧|推理|AI创业',re.I)
QUERIES=['AI创业 AMA','AI创业 Ask Me Anything','AI 创始人 AMA','AI 创业者 AMA','AI 投资人 AMA','AI 技术团队 AMA','AI Agent AMA','AI Coding AMA','RSI Ask me anything','模型自进化 AMA','具身智能 AMA','AI for Science AMA','大模型 AMA','清华 AI 创业 AMA','独立开发者 AI AMA','AI产品 AMA','AI创业 有问必答','人工智能 创业 问我任何问题','Ask Me Anything 创业','AMA 融资','端侧模型 AMA','机器人 创业 AMA']
DDL='''
CREATE TABLE IF NOT EXISTS ama_runs(id uuid PRIMARY KEY,label text,status text default 'running',created_at timestamptz default now(),updated_at timestamptz default now(),scope jsonb,baseline jsonb,error text);
CREATE TABLE IF NOT EXISTS ama_tasks(id uuid PRIMARY KEY,run_id uuid REFERENCES ama_runs,kind text,target text,status text default 'queued',priority int default 0,attempts int default 0,cursor jsonb default '{}',metrics jsonb default '{}',next_run timestamptz default now(),lease_until timestamptz,started_at timestamptz,finished_at timestamptz,error text,UNIQUE(run_id,kind,target));
CREATE TABLE IF NOT EXISTS ama_notes(run_id uuid REFERENCES ama_runs,note_id text REFERENCES raw_notes,was_new boolean default false,origin text,classification text default 'PENDING',body_reused boolean default false,comment_coverage text default 'NOT_FETCHED',image_coverage text default 'UNKNOWN',created_at timestamptz default now(),PRIMARY KEY(run_id,note_id));
CREATE TABLE IF NOT EXISTS ama_comments(note_id text REFERENCES raw_notes,comment_key text,platform_comment_id text,author_id text,author_name text,is_note_author boolean default false,content text,date_display text,source_url text,observed_at timestamptz default now(),metadata jsonb,PRIMARY KEY(note_id,comment_key));
CREATE TABLE IF NOT EXISTS ama_steps(id bigserial PRIMARY KEY,task_id uuid REFERENCES ama_tasks,at timestamptz default now(),status text,metrics jsonb,error text);
ALTER TABLE ama_tasks ADD COLUMN IF NOT EXISTS retry_failures int default 0;
'''
from ama_comment_threads import COMMENTS_JS
STATE_JS="""(()=>({url:location.href,text:document.body?.innerText?.slice(0,2000)||'',notes:!!document.querySelector('#detail-desc,section.note-item'),login:[...document.querySelectorAll('.login-container,.login-modal')].some(e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden')}))()"""

def classify(title,body):
 text=(title or '')+'\n'+(body or '')
 if not AMA.search(text):return 'NO_EXPLICIT_AMA'
 if not AI.search(text):return 'AMA_AI_SCOPE_UNCONFIRMED'
 if AMA.search(title or ''):return 'AI_AMA_TITLE_CONFIRMED'
 return 'AI_AMA_BODY_MENTION'

def date_fields(display):
 from text_analysis import date_from_display
 raw=display or '';parsed=date_from_display(raw)
 edited=bool(re.search(r'编辑|修改|edited|updated',raw,re.I))
 state='NOT_DISPLAYED' if not raw else 'EDITED_TIME_ONLY' if edited else 'PUBLICATION_DAY_VISIBLE' if parsed else 'RELATIVE_DATE_UNRESOLVED' if re.search(r'天前|小时前|分钟前|昨天|前天|刚刚',raw) else 'YEAR_UNKNOWN'
 return {'published_at':parsed if not edited else None,'edited_at_display':parsed if edited else None,'date_interpretation':state,'date_precision':'DAY' if parsed else 'UNRESOLVED','date_display':raw}

def enqueue(c,run,kind,target,priority=0):
 scope=c.execute('select scope from ama_runs where id=%s',(run,)).fetchone()['scope'] or {}
 if scope.get('daily'):
  if kind=='fetch' and scope.get('exclude_existing_notes'):
   membership=c.execute('select was_new from ama_notes where run_id=%s and note_id=%s',(run,target)).fetchone()
   if membership and not membership['was_new']:return
   priority=max(priority,750)
  if kind=='fetch':
   meta=c.execute('select payload from raw_notes where note_id=%s',(target,)).fetchone()['payload']
   if not AMA.search(meta.get('title') or ''):
    c.execute("insert into ama_tasks(id,run_id,kind,target,priority,status) values(%s,%s,%s,%s,%s,'deferred_relevance') on conflict(run_id,kind,target) do nothing",(uuid.uuid4(),run,kind,target,priority));return
   priority=max(priority,300)
  if kind=='fetch' and c.execute("select 1 from raw_notes where note_id=%s and length(coalesce(body,''))>0",(target,)).fetchone():return
  exists=c.execute('select 1 from ama_tasks where run_id=%s and kind=%s and target=%s',(run,kind,target)).fetchone()
  used=c.execute("select count(*) n from ama_tasks where run_id=%s and kind=%s and status not in ('deferred_relevance','deferred_budget','reused')",(run,kind)).fetchone()['n']
  if not exists and used>=scope['budgets'].get(kind,100):return

 c.execute('insert into ama_tasks(id,run_id,kind,target,priority) values(%s,%s,%s,%s,%s) on conflict(run_id,kind,target) do update set priority=greatest(ama_tasks.priority,excluded.priority)',(uuid.uuid4(),run,kind,target,priority))

def start():
 with s.db() as c:
  c.execute(DDL);c.execute("select pg_advisory_xact_lock(hashtext('ama_campaign_create'))")
  old=c.execute("select id from ama_runs where label='AI startup AMA 2026-11-13' order by created_at desc limit 1").fetchone()
  if old:return str(old['id'])
  run=uuid.uuid4();baseline=c.execute('select count(*) raw_notes,count(*) filter(where length(body)>0) bodies from raw_notes').fetchone()
  c.execute('insert into ama_runs(id,label,scope,baseline) values(%s,%s,%s,%s)',(run,'AI startup AMA 2026-11-13',s.Jsonb({'topics':'AI founders investors technical teams','queries':QUERIES,'scope_start':'2025-01-01','coverage':'public_search_subsets_not_global_complete','comments':'publicly_loaded_only','qovia':False,'model_calls':False}),s.Jsonb(baseline)))
  for q in QUERIES:enqueue(c,run,'keyword',q,20)
  rows=c.execute("select note_id,body,payload from raw_notes where (coalesce(payload->>'title','')||' '||coalesce(body,'')) ilike any(%s)",(['%ama%','%ask%anything%','%有问必答%'],)).fetchall()
  for n in rows:
   if not AMA.search((n['payload'].get('title') or '')+'\n'+(n['body'] or '')):continue
   cl=classify(n['payload'].get('title'),n['body'])
   c.execute('insert into ama_notes(run_id,note_id,origin,classification,body_reused) values(%s,%s,%s,%s,%s) on conflict do nothing',(run,n['note_id'],'existing_database',cl,bool(n['body'])))
   enqueue(c,run,'fetch',n['note_id'],110 if AMA.search(n['payload'].get('title') or '') else 80)
  return str(run)

def page_for(cursor,url,selector):
 tab=cursor.get('tab')
 if tab:
  try:
   p=CDP(tab);p.evaluate('location.href');return p,False
  except Exception:pass
 p=CDP();cursor['tab']=p.tab
 try:p.navigate(url,selector)
 except BrowserBlocked:
  p.call('Page.bringToFront');p.ws.close();raise
 except Exception:
  try:observed=p.evaluate('location.href')
  except Exception:observed=None
  cursor['navigation_failure']={'url':observed,'observed_at_epoch':time.time()}
  try:p.close()
  except Exception:pass
  from ama_source_guard import is_unavailable_redirect
  if is_unavailable_redirect(observed):raise ValueError('SOURCE_UNAVAILABLE_404_REDIRECT')
  raise
 return p,True

def progress(t,cursor,metrics,status='queued',error=None):
 with s.db() as c:
  c.execute("update ama_tasks set status=%s,cursor=%s,metrics=metrics||%s,error=%s,lease_until=null,next_run=now()+interval '12 seconds',finished_at=case when %s in ('succeeded','partial','failed','blocked') then now() else null end where id=%s",(status,s.Jsonb(cursor),s.Jsonb(metrics),error,status,t['id']))
  c.execute('insert into ama_steps(task_id,status,metrics,error) values(%s,%s,%s,%s)',(t['id'],status,s.Jsonb(metrics),error))

def discover(t):
 cur=t['cursor'];p=None;keep=False
 try:
  if t['kind']=='keyword':url='https://www.xiaohongshu.com/search_result?keyword='+urllib.parse.quote(t['target'])
  else:
   with s.db() as c:url=c.execute('select profile_url from source_accounts where id=%s',(t['target'],)).fetchone()['profile_url']
  p,fresh=page_for(cur,url,'section.note-item')
  source_state=p.evaluate(STATE_JS);p.check(source_state)
  from ama_source_guard import validate_source
  if fresh:cur['visit_new_pages']=0
  cur['observed_source_url']=source_state.get('url')
  validate_source(t['kind'],url,cur['observed_source_url'])
  if fresh and t['kind']=='keyword':
   from browser_sort import newest
   with s.db() as c:search_scope=c.execute('select scope from ama_runs where id=%s',(t['run_id'],)).fetchone()['scope'] or {}
   cur['sort']='platform_default_sort' if search_scope.get('keyword_sort')=='platform_default' else newest(p)
   # Observe the current page while sorting refreshes; do not repeat navigation.
   settle_deadline=time.monotonic()+8
   visible_results=bool(p.evaluate("document.querySelectorAll('section.note-item').length"))
   while not visible_results and time.monotonic()<settle_deadline:
    p.check(p.evaluate(STATE_JS))
    time.sleep(1)
    visible_results=bool(p.evaluate("document.querySelectorAll('section.note-item').length"))
   cur['initial_results_visible_after_wait']=visible_results
   source_state=p.evaluate(STATE_JS);p.check(source_state)
   cur['observed_source_url']=source_state.get('url')
   validate_source(t['kind'],url,cur['observed_source_url'])
  items=p.evaluate(SEARCH_JS) or [];added=0
  with s.db() as c:
   c.execute("insert into collection_jobs(id,scope_id,kind,target,status,cursor) values(%s,'scope-20250101-v1',%s,%s,'paused',%s) on conflict do nothing",(t['id'],'ama_'+t['kind'],t['target'],s.Jsonb({'owner':'ama_campaign','run':str(t['run_id']),'coverage':'unknown'})))
   collection_job=c.execute("select id from collection_jobs where id=%s or (scope_id='scope-20250101-v1' and kind=%s and target=%s) order by (id=%s) desc limit 1",(t['id'],'ama_'+t['kind'],t['target'],t['id'])).fetchone()
   if not collection_job:raise RuntimeError('COLLECTION_JOB_NOT_PERSISTED')
   job_id=collection_job['id'];cur['collection_job_id']=str(job_id)
   for rank,item in enumerate(items,1):
    existed=c.execute('select body,payload from raw_notes where note_id=%s',(item['note_id'],)).fetchone()
    seen=c.execute('select 1 from discovery_records where job_id=%s and note_id=%s',(job_id,item['note_id'])).fetchone()
    nid=persist_discovery(c,{'id':job_id,'target':t['target']},item,rank);register_author(c,item,job_id);added+=not bool(seen)
    cl=classify(item.get('title'),existed['body'] if existed else '')
    c.execute('insert into ama_notes(run_id,note_id,was_new,origin,classification,body_reused) values(%s,%s,%s,%s,%s,%s) on conflict do nothing',(t['run_id'],nid,not bool(existed),t['kind']+':'+t['target'],cl,bool(existed and existed['body'])))
    explicit=bool(AMA.search(item.get('title') or ''))
    # AMA may appear only in the body or images, including on an author's profile.
    from ama_relevance_schedule import fetch_priority
    body_priority=fetch_priority(item.get('title'),existed['body'] if existed else '')
    profile_basis=cur.get('profile_priority_evidence') if t['kind']=='account' else None
    if profile_basis and profile_basis.get('source_notes'):
     body_priority=max(60,body_priority)
    enqueue(c,t['run_id'],'fetch',nid,body_priority)
    if profile_basis and profile_basis.get('source_notes'):
     c.execute("update ama_tasks set cursor=cursor||%s where run_id=%s and kind='fetch' and target=%s",(s.Jsonb({'priority_source_account':t['target'],'priority_source_notes':profile_basis['source_notes'],'identity_verified':False}),t['run_id'],nid))
   total=c.execute('select count(*) n from discovery_records d join ama_notes a on a.note_id=d.note_id where d.job_id=%s and a.run_id=%s',(job_id,t['run_id'])).fetchone()['n']
  cur['visit_new_pages']=cur.get('visit_new_pages',min(cur.get('steps',0),3))+(1 if added else 0)
  cur['steps']=cur.get('steps',0)+1;cur['stalls']=0 if added else cur.get('stalls',0)+1
  with s.db() as c:daily_scope=c.execute('select scope from ama_runs where id=%s',(t['run_id'],)).fetchone()['scope'] or {}
  if daily_scope.get('daily') and cur['steps']>=daily_scope.get('page_budget',2):
   progress(t,cur,{'unique_discovered':total,'new_this_step':added,'coverage':'DAILY_PAGE_BUDGET_PARTIAL'},'partial');return
  end=p.evaluate("(()=>[...document.querySelectorAll('.end-container,.end-text,.no-more,.feeds-footer')].some(e=>e.getClientRects().length&&/没有更多|THE END|到底了|已显示全部/.test(e.innerText)))()")
  from search_traversal import SCROLL_JS
  if not end:
   cur['last_scroll']=p.evaluate(SCROLL_JS)
   movement=cur['last_scroll'] or {}
   # Duplicate observations during replay are not exhaustion while the page advances.
   if isinstance(movement.get('after'),(int,float)) and isinstance(movement.get('before'),(int,float)) and movement['after']>movement['before']+1:
    cur['stalls']=0
  if end or cur['stalls']>=3:
   coverage='visible_end_observed_not_global_complete' if end else 'stalled_history_unknown'
   with s.db() as c:c.execute("update collection_jobs set status='completed',coverage_status=%s,finished_at=now(),cursor=cursor||%s where id=%s",(coverage,s.Jsonb({'unique_discovered':total,'scroll_steps':cur['steps']}),job_id))
   progress(t,cur,{'unique_discovered':total,'new_this_step':added,'coverage':coverage},'succeeded' if end else 'partial');return
  yielded=cur['visit_new_pages']>=3
  if yielded:
   cur.pop('tab',None);cur['source_yields']=cur.get('source_yields',0)+1;cur['visit_new_pages']=0
   cur['resume_mode']='NORMAL_PAGE_REPLAY_WITH_PERSISTED_NOTE_DEDUP'
  progress(t,cur,{'unique_discovered':total,'new_this_step':added,'scroll_steps':cur['steps'],'yielded_for_source_fairness':yielded});keep=not yielded
 except BrowserBlocked:
  if p:p.call('Page.bringToFront');keep=True
  raise
 finally:
  if p:
   if keep:p.ws.close()
   else:p.close()

def fetch(t):
 cur=t['cursor'];p=None;keep=False
 try:
  with s.db() as c:
   n=c.execute('select * from raw_notes where note_id=%s',(t['target'],)).fetchone()
   latest=c.execute('select url from discovery_records where note_id=%s order by observed_at desc limit 1',(n['note_id'],)).fetchone()
  p,fresh=page_for(cur,latest['url'] if latest else n['original_url'],'#detail-desc');p.check(p.evaluate(STATE_JS))
  detail=p.evaluate(DETAIL_JS)
  cur['observed_note_url']=detail.get('original_url')
  from note_identifiers import note_id_from_url
  if note_id_from_url(detail.get('original_url',''))!=n['note_id']:raise ValueError('DETAIL_NOTE_MISMATCH')
  detail['note_id']=n['note_id']
  if not detail.get('body'):raise ValueError('BODY_MISSING')
  detail.update(date_fields(detail.get('date_display','')))
  if not cur.get('date_proofs_saved'):
   from ama_publication import capture as capture_publication
   date_proof=capture_publication(p,detail);cur['date_proof_status']=date_proof['status']
   cur['date_proofs_saved']=bool(date_proof.get('published_at')) or date_proof['status'].startswith(('CONFLICTED','INVALID'))
   if date_proof.get('published_at'):
    detail['published_at']=date_proof['published_at'];detail['publication_time_source']='page_note_metadata:time'
  if not cur.get('body_saved'):
   from ama_media_capture import capture as capture_images
   image_capture=capture_images(p);detail['images']=image_capture['urls'];detail['image_discovery_status']=image_capture['status'];detail['image_order_basis']=image_capture.get('ordering')
   detail['media_policy']='authorized_images';s.store(detail)
   cur['body_saved']=True;cur['new_body']=not bool(n['body'])
   register_ama_images(t,detail)
   cl=classify(detail.get('title'),detail.get('body'))
   with s.db() as c:
    c.execute('update ama_notes set classification=%s where run_id=%s and note_id=%s',(cl,t['run_id'],n['note_id']))
    from daily_leads import save_score
    save_score(c,c.execute('select * from raw_notes where note_id=%s',(n['note_id'],)).fetchone())
    if cl.startswith('AI_AMA') and detail.get('author_id'):
     account=c.execute('select id from source_accounts where id=%s and profile_url is not null',(detail['author_id'],)).fetchone()
     if account:enqueue(c,t['run_id'],'account',account['id'],60 if cl=='AI_AMA_TITLE_CONFIRMED' else 25)
   if cl=='NO_EXPLICIT_AMA':
    with s.db() as c:c.execute("update ama_notes set comment_coverage='NOT_AMA_NOT_REQUESTED' where run_id=%s and note_id=%s",(t['run_id'],n['note_id']))
    progress(t,cur,{'new_body':int(cur['new_body']),'classification':cl,'comments':0},'succeeded');return
  if t['kind']=='fetch':
   with s.db() as c:
    enqueue(c,t['run_id'],'comments',n['note_id'],90 if AMA.search(detail.get('title') or '') else 70)
    comments_queued=bool(c.execute("select 1 from ama_tasks where run_id=%s and kind='comments' and target=%s",(t['run_id'],n['note_id'])).fetchone())
    c.execute("update ama_tasks set cursor=%s where run_id=%s and kind='comments' and target=%s and cursor='{}'::jsonb",(s.Jsonb({'body_saved':True}),t['run_id'],n['note_id']))
   progress(t,cur,{'new_body':int(cur.get('new_body',False)),'comments_queued':comments_queued},'succeeded');return
  comments=p.evaluate(COMMENTS_JS) or [];added=0
  with s.db() as c:
   for x in comments:
    key=x.get('id') or hashlib.sha256(((x.get('author_id') or '')+'|'+x['text']).encode()).hexdigest()
    added+=c.execute('insert into ama_comments(note_id,comment_key,platform_comment_id,author_id,author_name,is_note_author,content,date_display,source_url,metadata) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing',(n['note_id'],key,x.get('id'),x.get('author_id'),x.get('author_name'),bool(x.get('author_id') and x.get('author_id')==detail.get('author_id')),x['text'],x.get('date_display'),detail['original_url'],s.Jsonb({'is_reply':x.get('is_reply'),'reply_parent':'unknown','evidence_type':'PUBLIC_COMMENT','identity_not_inferred':True}))).rowcount
   from ama_comment_threads import enrich
   thread_metrics=enrich(c,n['note_id'],comments)
   total=c.execute('select count(*) n from ama_comments where note_id=%s',(n['note_id'],)).fetchone()['n']
   c.execute("update ama_notes set comment_coverage='IN_PROGRESS_PUBLIC_VISIBLE' where run_id=%s and note_id=%s",(t['run_id'],n['note_id']))
  bottom=p.evaluate("(()=>{const e=document.querySelector('.note-scroller');return !!e&&e.scrollTop+e.clientHeight>=e.scrollHeight-8})()")
  cur['comment_steps']=cur.get('comment_steps',0)+1;cur['stalls']=cur.get('stalls',0)+1 if not added and bottom else 0
  end=p.evaluate("(()=>[...document.querySelectorAll('.note-scroller .end-container,.comments-container .end-text,.comments-container .no-comments')].some(e=>e.getClientRects().length&&/没有更多|THE END|暂无评论|没有评论/.test(e.innerText)))()")
  # Expand only the site's public 'more replies' control; never click like/reply/post.
  expanded=p.evaluate("(()=>{const e=[...document.querySelectorAll('.show-more,.show-more-replies,.more-replies')].find(e=>e.getClientRects().length&&/展开.*回复|更多回复/.test(e.innerText));if(!e)return false;e.click();return true})()")
  if (end and not expanded) or (cur['stalls']>=3 and not expanded) or cur['stalls']>=5:
   coverage='public_end_observed_nested_replies_not_guaranteed' if end else 'visible_comments_stalled_incomplete_or_unknown'
   with s.db() as c:c.execute('update ama_notes set comment_coverage=%s where run_id=%s and note_id=%s',(coverage,t['run_id'],n['note_id']))
   progress(t,cur,{'new_body':0,'comments':total,'coverage':coverage,**thread_metrics},'succeeded' if end else 'partial');return
  cur['comment_scroll']=p.evaluate("(()=>{const e=document.querySelector('.note-scroller');if(!e)return null;const before=e.scrollTop;e.scrollTop=e.scrollHeight;return {before,after:e.scrollTop,height:e.scrollHeight,viewport:e.clientHeight}})()")
  progress(t,cur,{'new_body':0,'comments':total,'new_comments_this_step':added,**thread_metrics});keep=True
 except BrowserBlocked:
  if p:p.call('Page.bringToFront');keep=True
  raise
 finally:
  if p:
   if keep:p.ws.close()
   else:p.close()

def register_ama_images(t,p):
 from research_evidence.service import jid
 with s.db() as c:
  for i,url in enumerate(p.get('images',[])):
   aid=uuid.uuid5(uuid.NAMESPACE_URL,'xhs:'+p['note_id']+':image:'+str(i))
   c.execute("insert into image_assets(image_id,note_id,image_index,image_url,access_status,metadata) values(%s,%s,%s,%s,'URL_ONLY',%s) on conflict do nothing",(aid,p['note_id'],i,url,s.Jsonb({'origin':'authorized_ama_browser','order_basis':'unique_swiper_dom','completeness':'unknown'})))
   for stage in ['FETCH','IMAGE_SCREEN','IMAGE_EXTRACT']:c.execute('insert into image_stage_jobs(id,note_id,image_id,stage) values(%s,%s,%s,%s) on conflict do nothing',(jid(aid,stage),p['note_id'],aid,stage))
   from ama_quality import assess as assess_quality
   decision,reason=assess_quality({'note_id':p['note_id'],'body':p.get('body'),'payload':p})
   if decision=='EXCLUDE':
    c.execute("insert into ama_tasks(id,run_id,kind,target,priority,status,error) values(%s,%s,'ocr',%s,0,'deferred_relevance',%s) on conflict(run_id,kind,target) do nothing",(uuid.uuid4(),t['run_id'],str(aid),'Text quality excluded; image retained for possible review: '+reason))
   else:enqueue(c,t['run_id'],'ocr',str(aid),180 if decision=='KEEP' else 60)
  c.execute("update ama_notes set image_coverage=%s where run_id=%s and note_id=%s",('URLS_REGISTERED' if p.get('images') else 'NO_IMAGES_OBSERVED',t['run_id'],p['note_id']))

def tick(image_only=False):
 with s.db() as lock:
  if not lock.execute("select pg_try_advisory_lock(hashtext(%s)) ok",('ama_image_worker' if image_only else 'daily_lead_worker',)).fetchone()['ok']:return
  with s.db() as c:
   c.execute("update ama_tasks set status='queued',error='lease expired',lease_until=null,retry_failures=retry_failures+1 where status='running' and lease_until<now() and retry_failures<2")
   c.execute("update ama_tasks set status='failed',error='lease recovery exhausted',finished_at=now() where status='running' and lease_until<now() and retry_failures>=2")
   backlog=c.execute("select count(*) n from ama_tasks t join ama_runs r on r.id=t.run_id where r.status='running' and t.kind='fetch' and t.status in ('queued','running')").fetchone()['n']
   high_backlog=c.execute("select count(*) n from ama_tasks t join ama_runs r on r.id=t.run_id where r.status='running' and t.kind='fetch' and t.status in ('queued','running') and t.priority>=60").fetchone()['n']
   from ama_relevance_schedule import prefer_fetch
   step=c.execute("select count(*) n from ama_steps x join ama_tasks t on t.id=x.task_id where t.kind<>'ocr'").fetchone()['n']
   supplement=c.execute("select exists(select 1 from ama_tasks t join ama_runs r on r.id=t.run_id where r.status='running' and t.status='queued' and t.next_run<=now() and t.kind='comments') ok").fetchone()['ok']
   priority_delivery=c.execute("select exists(select 1 from ama_runs r join ama_tasks t on t.run_id=r.id where r.status='running' and r.scope->>'delivery_batch'='true' and r.scope->'budgets'->>'comments'='0' and t.kind in ('keyword','account','fetch') and t.status in ('queued','running')) ok").fetchone()['ok']
   if priority_delivery:supplement=False
   # AMA answers are core content: alternate comment pages with body fetches.
   pool=['ocr'] if image_only else ['comments'] if step%2==0 and supplement else ['fetch'] if prefer_fetch(backlog,high_backlog,step) else ['keyword','account','fetch','comments']
   t=None
   if pool==['comments']:
    from ama_scheduler import choose_comments
    open_comments=c.execute("select count(*) n from ama_tasks t join ama_runs r on r.id=t.run_id where r.status='running' and t.kind='comments' and t.status in ('queued','running') and t.cursor ? 'tab'").fetchone()['n']
    candidates=c.execute("select t.id,t.priority,t.next_run,(t.cursor ? 'tab') has_tab from ama_tasks t join ama_runs r on r.id=t.run_id where r.status='running' and t.kind='comments' and t.status='queued' and t.next_run<=now()").fetchall()
    selected=choose_comments(candidates,open_comments)
    if selected:t=c.execute("select * from ama_tasks where id=%s and status='queued' for update skip locked",(selected,)).fetchone()
    pool=[]
   if 'keyword' in pool:
    from ama_scheduler import choose_discovery
    counts=c.execute("select count(*) filter(where t.status in ('queued','running') and t.cursor ? 'tab') open_slots,count(*) filter(where t.kind='keyword' and t.attempts>0) keywords,count(*) filter(where t.kind='account' and t.attempts>0) accounts from ama_tasks t join ama_runs r on r.id=t.run_id where r.status='running' and t.kind in ('keyword','account')").fetchone()
    sources=c.execute("select t.id,t.kind,t.target,t.priority,t.next_run,t.attempts,(t.cursor ? 'tab') has_tab from ama_tasks t join ama_runs r on r.id=t.run_id where r.status='running' and t.status='queued' and t.next_run<=now() and t.kind in ('keyword','account')").fetchall()
    selected=choose_discovery(sources,counts['open_slots'],counts['keywords'],counts['accounts'],QUERIES)
    if selected:t=c.execute("select * from ama_tasks where id=%s and status='queued' for update skip locked",(selected,)).fetchone()
    pool=['fetch','comments']
   if not t:t=c.execute("select t.* from ama_tasks t join ama_runs r on r.id=t.run_id where (r.status='running' or (r.status='blocked' and t.kind='ocr')) and t.status='queued' and next_run<=now() and t.kind=any(%s) order by (t.cursor ? 'tab') desc,t.priority desc,t.next_run,t.id limit 1 for update of t skip locked",(pool,)).fetchone()
   if not t:
    c.execute("update ama_runs r set status='accessible_queue_processed_coverage_partial',updated_at=now() where status='running' and not exists(select 1 from ama_tasks t where t.run_id=r.id and t.status in ('queued','running'))");return
   c.execute("update ama_tasks set status='running',attempts=attempts+1,lease_until=now()+interval '10 minutes',started_at=coalesce(started_at,now()) where id=%s",(t['id'],))
  started=time.monotonic()
  try:
   if t['kind'] in ('keyword','account'):discover(t)
   elif t['kind'] in ('fetch','comments'):fetch(t)
   else:
    from daily_lead_images import run_image
    metrics=run_image(t)
    with s.db() as c:
     n=c.execute("select n.note_id,n.body,n.payload from image_assets a join raw_notes n using(note_id) where a.image_id=%s",(uuid.UUID(t['target']),)).fetchone()
     from ama_image_signal import assess
     blocks=c.execute("select e.evidence_id,e.evidence_text,e.reading_order,e.metadata,a.image_id from image_evidence e join image_assets a using(image_id) where a.note_id=%s and e.evidence_type='IMAGE_OCR' and e.extraction_confidence>=0.7 order by a.image_index,e.reading_order",(n['note_id'],)).fetchall()
     assessment=assess(blocks);metrics['ama_image_signal']=assessment
     ocr='\n'.join(b['evidence_text'] for b in blocks)
     if not AMA.search((n['payload'].get('title') or '')+'\n'+(n['body'] or '')) and AI.search((n['body'] or '')+'\n'+ocr):
      if assessment['status']=='CONTEXTUAL_AMA_MENTION':
       c.execute("update ama_notes set classification='AI_AMA_IMAGE_MENTION' where run_id=%s and note_id=%s",(t['run_id'],n['note_id']))
       enqueue(c,t['run_id'],'comments',n['note_id'],90)
       c.execute("update ama_tasks set cursor=%s where run_id=%s and kind='comments' and target=%s and cursor='{}'::jsonb",(s.Jsonb({'body_saved':True,'image_ama_mention':True}),t['run_id'],n['note_id']))
      elif assessment['status']=='ISOLATED_ACRONYM_REQUIRES_REVIEW':
       c.execute("update ama_notes set classification='AMA_IMAGE_UNCERTAIN' where run_id=%s and note_id=%s",(t['run_id'],n['note_id']))
    progress(t,t['cursor'],metrics,'succeeded')
  except Exception as e:
   blocked=isinstance(e,BrowserBlocked);error=type(e).__name__+':'+str(e)[:500]
   progress(t,t['cursor'],{'elapsed_seconds':time.monotonic()-started},'blocked' if blocked else 'failed',error)
   if blocked:
    with s.db() as c:c.execute("update ama_runs set status='blocked',error=%s,updated_at=now() where id=%s",(error,t['run_id']))
    browser_status('blocked',error)

@router.get('/report')
def report():
 with s.db() as c:
  run=c.execute('select * from ama_runs order by created_at desc limit 1').fetchone()
  if not run:return {'run':None}
  rid=run['id']
  counts=c.execute("select count(*) notes,count(*) filter(where a.was_new) new_notes,count(*) filter(where length(n.body)>0) bodies,count(*) filter(where a.classification='AI_AMA_TITLE_CONFIRMED') explicit_ai_ama,count(*) filter(where a.classification='AI_AMA_BODY_MENTION') body_ama_mentions from ama_notes a join raw_notes n using(note_id) where run_id=%s",(rid,)).fetchone()
  comments=c.execute('select count(*) comments,count(*) filter(where is_note_author) author_answers from ama_comments c where exists(select 1 from ama_notes n where n.run_id=%s and n.note_id=c.note_id)',(rid,)).fetchone()
  tasks=c.execute('select kind,status,count(*) n,sum((metrics->>\'new_body\')::int) new_bodies from ama_tasks where run_id=%s group by kind,status order by kind,status',(rid,)).fetchall()
  samples=c.execute("select a.*,n.payload->>'title' title,n.payload->>'author_nickname' author,n.original_url,n.published_at,length(n.body) body_length,(select count(*) from ama_comments c where c.note_id=n.note_id) comments from ama_notes a join raw_notes n using(note_id) where run_id=%s and exists(select 1 from ama_materials m where m.note_id=n.note_id) order by case when classification='AI_AMA_TITLE_CONFIRMED' then 0 else 1 end,a.created_at desc limit 100",(rid,)).fetchall()
  errors=c.execute("select kind,target,status,error from ama_tasks where run_id=%s and status in ('failed','blocked')",(rid,)).fetchall()
  return {'run':run,'counts':counts,'comments':comments,'tasks':tasks,'samples':samples,'errors':errors,'global_completeness':'UNKNOWN','verification':'source_statements_not_independently_verified'}

@router.post('/resume')
def resume():
 from browser_cdp import probe_manual_resume
 state=probe_manual_resume()
 if state['status']!='ready':raise HTTPException(409,state)
 with s.db() as c:
  c.execute("update ama_tasks set status='queued',next_run=now(),error=null where status='blocked'")
  c.execute("update ama_runs set status='running',error=null,updated_at=now() where status='blocked'")
 return {'resumed':True}

@router.get('/notes/{note_id}')
def note(note_id:str):
 with s.db() as c:
  n=c.execute("select note_id,original_url,body,published_at,payload->>'title' title from raw_notes where note_id=%s",(note_id,)).fetchone()
  if not n:raise HTTPException(404,'note missing')
  n['comments']=c.execute('select * from ama_comments where note_id=%s order by observed_at,comment_key',(note_id,)).fetchall();return n

def loop(image_only=False):
 while True:
  try:tick(image_only)
  except Exception as e:print('ama_worker_error',type(e).__name__,str(e)[:150],flush=True)
  time.sleep(3 if image_only else 12)

def install(app):
 with s.db() as c:c.execute(DDL)
 app.include_router(router)
 @app.on_event('startup')
 def begin():
  threading.Thread(target=loop,daemon=True).start()
  threading.Thread(target=loop,args=(True,),daemon=True).start()

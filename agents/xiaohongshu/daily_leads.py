"""Bounded, persistent discovery. Candidate scores are never fact verification."""
import json,re,uuid,time,threading,hashlib,urllib.parse,math
from pathlib import Path
import pg_store as s
from fastapi import APIRouter,HTTPException
from immediate_ingest import commit_note, IngestCommitError
import psycopg
router=APIRouter(prefix='/api/daily-leads')
DDL='''
CREATE TABLE IF NOT EXISTS daily_lead_runs(day date PRIMARY KEY,status text default 'queued',created_at timestamptz default now(),error text,budgets jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS daily_lead_tasks(id uuid PRIMARY KEY,day date REFERENCES daily_lead_runs,kind text,target text,status text default 'queued',attempts int default 0,lease_until timestamptz,started_at timestamptz,finished_at timestamptz,error text,metrics jsonb default '{}',UNIQUE(day,kind,target));
CREATE TABLE IF NOT EXISTS daily_lead_notes(day date REFERENCES daily_lead_runs,note_id text REFERENCES raw_notes,was_new boolean,PRIMARY KEY(day,note_id));
CREATE TABLE IF NOT EXISTS daily_lead_backlog(note_id text PRIMARY KEY REFERENCES raw_notes,discovered_day date REFERENCES daily_lead_runs,status text default 'deferred',priority int default 0,updated_at timestamptz default now());
CREATE TABLE IF NOT EXISTS startup_leads(note_id text PRIMARY KEY REFERENCES raw_notes,project_key text,display_name text,score int,classification text,source_label text,signals jsonb,score_reasons jsonb,evidence jsonb,updated_at timestamptz default now());
ALTER TABLE search_keywords ADD COLUMN IF NOT EXISTS daily_priority int default 50;
ALTER TABLE search_keywords ADD COLUMN IF NOT EXISTS daily_last_success timestamptz;
ALTER TABLE source_accounts ADD COLUMN IF NOT EXISTS daily_watch boolean default false;
ALTER TABLE source_accounts ADD COLUMN IF NOT EXISTS daily_last_success timestamptz;
ALTER TABLE source_accounts ADD COLUMN IF NOT EXISTS daily_new_notes int default 0;
ALTER TABLE startup_leads ADD COLUMN IF NOT EXISTS fields jsonb default '{}';
CREATE TABLE IF NOT EXISTS startup_project_mentions(mention_id uuid PRIMARY KEY,note_id text REFERENCES raw_notes,project_key text,project_name text,source_label text,evidence jsonb,fields jsonb,identity_status text default 'CANDIDATE_NAME',UNIQUE(note_id,project_key));
'''
GROUPS={'startup':['AI创业','人工智能创业','AI Startup','AI初创','AI公司','独立开发者','AI产品','AI创业经历','AI创业团队','AI Agent创业'],'team':['AI招聘','创业公司招聘','寻找联合创始人','寻找技术合伙人','AI创业招人','创始工程师','Founding Engineer','CTO招募','AI团队扩张'],'ama':['AMA','Ask Me Anything','AI创业AMA','创始人问答','创业者分享','创业复盘','创业经验','创始人自述','融资经验分享'],'funding':['AI融资','种子轮','天使轮','Pre-A','融资官宣','完成融资','投资机构','获得投资','融资路演','Demo Day'],'university':['清华创业','北大创业','清北创业','清华校友创业','北大校友创业','博士创业','高校成果转化','实验室创业','科研创业'],'technology':['RSI','模型自进化','AI Agent','AI Coding','具身智能','VLA','机器人数据','世界模型','AI for Science','AI芯片','推理优化','企业级AI']}
def migrate():
 with s.db() as c:
  c.execute(DDL)
  from startup_sector_model import migrate as migrate_sectors
  migrate_sectors(c)
  for group,words in GROUPS.items():
   for word in words:
    c.execute('insert into search_keywords(keyword,layer,daily_priority) values(%s,%s,10) on conflict(keyword) do nothing',(word,group))
  for word in GROUPS['technology']:
   for event in ['创业','产品发布','融资','招聘']:c.execute('insert into search_keywords(keyword,layer,daily_priority) values(%s,%s,20) on conflict(keyword) do nothing',(word+' '+event,'technology_event'))

def classify(title,body,author,nid,url):
 text=title+'\n'+re.sub(r'#[^\s#]+','',body)
 ai=bool(re.search(r'(?<![A-Za-z])AI(?![A-Za-z])|OpenAI|LLM|RSI|VLA|人工智能|机器人|大模型|具身|世界模型|算力|芯片|蛋白质',text,re.I))
 signals={k:[m.group() for m in re.finditer(p,text,re.I)][:4] for k,p in {'融资':r'完成.{0,15}融资|种子轮|天使轮|Pre-A|领投|跟投','团队':r'创始人|联合创始人|创业团队|创始工程师|Founding Engineer|CTO','招聘':r'招聘|招募|招人|技术合伙人','产品':r'发布|上线|Demo|开源|内测|客户签约|订单','自述':r'我们.{0,10}(创办|创业|开发|团队)|我.{0,6}(创办|创业)'}.items()}
 names=list(dict.fromkeys(re.findall(r'(?:项目名称|公司名称|产品名称|产品叫|公司叫|项目叫)[：:为\s]*([\u4e00-\u9fffA-Za-z0-9·_-]{2,24})',text)))
 # No school/person inference. Account identity is the fallback, not a guessed company.
 concrete=bool(names or re.search(r'https?://[^\s]+',text) or (signals['自述'] and author))
 points={'AI创业相关性':30 if ai and any(signals.values()) else 10 if ai else 0,'具体项目或人物':25 if concrete else 0,'实际创业信号':20 if any(signals.values()) else 0,'信息密度':15 if len(body)>200 else 10 if len(body)>40 else 0,'来源可追溯':10 if nid and url else 0}
 penalties=[]
 if re.search('保姆级教程|提示词大全|赚钱秘籍|荐股|涨停',text):penalties.append('教程或荐股内容，降低优先级')
 score=max(0,sum(points.values())-(40 if penalties else 0))
 if not body:score=min(score,59);penalties.append('只有元数据，不能评为高价值')
 fields={k:[{'text':m.group(),'start':m.start(),'end':m.end(),'evidence_type':'NOTE_TEXT'} for m in re.finditer(p,body,re.I)][:8] for k,p in {'公开背景':r'[^\n。]{0,40}(?:毕业于|就读于|博士|联合创始人|创始人)[^\n。]{0,60}','技术产品':r'[^\n。]{0,40}(?:Demo|产品|开源|模型|机器人|智能体)[^\n。]{0,100}','融资':r'[^\n。]{0,40}(?:融资|领投|跟投|投资)[^\n。]{0,100}','招聘':r'[^\n。]{0,40}(?:招聘|招募|岗位|合伙人)[^\n。]{0,100}','公开链接':r'https?://[^\s<>]+','技术方向':r'RSI|AI Agent|AI Coding|具身智能|VLA|世界模型|AI for Science|AI芯片|推理优化|企业级AI|大模型|机器人'}.items()}
 return {'display_name':names[0] if names else (author+'（公开项目待命名）' if author else title),'score':score,'classification':'high' if score>=80 else 'candidate' if score>=60 else 'low','source_label':'SELF_DISCLOSED' if signals['自述'] else 'THIRD_PARTY_REPORTED' if signals['融资'] else 'UNCERTAIN','signals':signals,'fields':fields,'score_reasons':{'points':points,'penalties':penalties},'evidence':[{'type':'NOTE_TEXT','text':body,'start':0,'end':len(body)}],'project_key':'note:'+nid}

def save_score(c,n):
 p=n['payload'];x=classify(p.get('title') or '',n['body'] or '',p.get('author_nickname') or '',n['note_id'],n['original_url'])
 images=c.execute("select e.evidence_id,e.evidence_text,e.evidence_bbox,a.image_id,a.image_index from image_evidence e join image_assets a using(image_id) where a.note_id=%s and e.extraction_confidence>=0.7 order by a.image_index,e.reading_order",(n['note_id'],)).fetchall()
 if images:
  joined='\n'.join(e['evidence_text'] for e in images)
  combined=classify(p.get('title') or '',(n['body'] or '')+'\n'+joined,p.get('author_nickname') or '',n['note_id'],n['original_url'])
  for key in ('score','classification','signals','score_reasons'):x[key]=combined[key]
  for e in images:
   ev={'type':'IMAGE_OCR','text':e['evidence_text'],'image_id':str(e['image_id']),'image_index':e['image_index'],'bbox':e['evidence_bbox'],'evidence_id':str(e['evidence_id']),'verification_status':'UNVERIFIED'}
   x['evidence'].append(ev)
   fields=classify('',e['evidence_text'],'',n['note_id'],n['original_url'])['fields']
   for key,values in fields.items():
    x['fields'][key].extend([{**v,'evidence_type':'IMAGE_OCR','image_id':str(e['image_id']),'image_index':e['image_index'],'bbox':e['evidence_bbox']} for v in values])
 from daily_lead_extract import persist_mentions
 mentions=persist_mentions(c,n,images)
 if mentions:
  missing=25-x['score_reasons']['points']['具体项目或人物'];x['score_reasons']['points']['具体项目或人物']=25
  x['score']=min(100,x['score']+missing);x['classification']='high' if x['score']>=80 else 'candidate' if x['score']>=60 else 'low'
 # Only an existing, evidence-based project link permits cross-note grouping.
 row=c.execute('select p.project_id from venture_project_links l join venture_projects p using(project_id) where l.note_id=%s and p.merged_into is null group by p.project_id',(n['note_id'],)).fetchall()
 if len(row)==1:x['project_key']='project:'+str(row[0]['project_id'])
 c.execute('insert into startup_leads(note_id,project_key,display_name,score,classification,source_label,signals,score_reasons,evidence) values(%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict(note_id) do update set score=excluded.score,classification=excluded.classification,signals=excluded.signals,score_reasons=excluded.score_reasons,evidence=excluded.evidence,updated_at=now()', (n['note_id'],x['project_key'],x['display_name'],x['score'],x['classification'],x['source_label'],s.Jsonb(x['signals']),s.Jsonb(x['score_reasons']),s.Jsonb(x['evidence'])))
 c.execute("update startup_leads set fields=coalesce(fields,'{}'::jsonb)||%s,source_label=%s,project_key=%s,display_name=%s where note_id=%s",(s.Jsonb(x['fields']),x['source_label'],x['project_key'],x['display_name'],n['note_id']))
 return x

def continue_saved_batch(c,day,budgets):
 """A new click consumes remaining daily body quota, without repeating discovery."""
 used=c.execute("select count(*) n from daily_lead_tasks where day=%s and kind='fetch'",(day,)).fetchone()['n']
 count=min(5,max(0,budgets['fetch']-used))
 if not count:return 0
 rows=c.execute("""select n.note_id from daily_lead_notes d join raw_notes n using(note_id) where d.day=%s and coalesce(n.body,'')='' and coalesce(n.payload->>'title','') ~* 'AI|人工智能|机器人|融资|创始|创业|智能体|大模型' and coalesce(n.payload->>'title','') !~ '教程|课程|提示词|资料包' and not exists(select 1 from daily_lead_tasks t where t.day=d.day and t.kind='fetch' and t.target=n.note_id) order by case when n.payload->>'title' ~ '完成.*融资|领投|创始人|公司' then 0 else 1 end,n.collected_at desc,n.note_id limit %s""",(day,count)).fetchall()
 for row in rows:c.execute("insert into daily_lead_tasks(id,day,kind,target,metrics) values(%s,%s,'fetch',%s,%s) on conflict do nothing",(uuid.uuid4(),day,row['note_id'],s.Jsonb({'trigger':'user_click_continue_saved','pipeline':'model_sector_before_commit'})))
 if rows:c.execute("update daily_lead_runs set status='queued',error=null where day=%s",(day,))
 return len(rows)

def create(budgets=None):
 budgets=budgets or settings()
 with s.db() as c:
  c.execute("select pg_advisory_xact_lock(hashtext('daily_leads_create'))")
  day=c.execute("select (now() at time zone 'Asia/Shanghai')::date d").fetchone()['d']
  existing=c.execute('select status,budgets from daily_lead_runs where day=%s',(day,)).fetchone()
  if existing:
   if existing['status'] in ('completed','completed_with_gaps'):
    continue_saved_batch(c,day,existing['budgets'])
   return str(day)
  c.execute('insert into daily_lead_runs(day,budgets) values(%s,%s)',(day,s.Jsonb(budgets)))
  keys=c.execute('select keyword target from search_keywords where enabled order by daily_priority,daily_last_success nulls first,keyword limit %s',(budgets['keyword'],)).fetchall()
  accts=c.execute("select id target from source_accounts where enabled and daily_watch and profile_url is not null order by daily_last_success nulls first,research_score desc nulls last,reviewed_notes desc nulls last limit %s",(budgets['account'],)).fetchall()
  for kind,rows in [('keyword',keys),('account',accts)]:
   for x in rows:c.execute('insert into daily_lead_tasks(id,day,kind,target) values(%s,%s,%s,%s) on conflict do nothing',(uuid.uuid4(),day,kind,x['target']))
  # Existing source records are retained; no repeated historical crawling.
  return str(day)

def tick():
 from browser_cdp import CDP,BrowserBlocked
 from browser_executor import SEARCH_JS,DETAIL_JS,browser_status,register_author
 from durable_pipeline import persist_discovery
 # Dedicated session-level lock covers all browser I/O, including concurrent manual requests.
 with s.db() as lock:
  if not lock.execute("select pg_try_advisory_lock(hashtext('daily_lead_worker')) ok").fetchone()['ok']:return
  with s.db() as c:
   c.execute("update daily_lead_tasks set status='queued',error='lease expired' where status='running' and lease_until<now() and attempts<2")
   c.execute("update daily_lead_tasks set status='failed',error='lease expired; retry budget exhausted',finished_at=now() where status='running' and lease_until<now() and attempts>=2")
   t=c.execute("select t.*,r.budgets from daily_lead_tasks t join daily_lead_runs r using(day) where t.day=(now() at time zone 'Asia/Shanghai')::date and (r.status in ('queued','running') or (r.status='blocked' and t.kind='ocr')) and t.status='queued' and (t.kind in ('fetch','ocr') or (select count(*) from daily_lead_tasks f where f.day=t.day and f.kind='fetch') < (r.budgets->>'fetch')::int) order by case t.kind when 'ocr' then 0 when 'fetch' then 1 else 2 end,t.started_at nulls first,t.id limit 1 for update of t skip locked").fetchone()
   if not t:
    c.execute("update daily_lead_runs r set status='budget_reached' where r.status in ('queued','running') and exists(select 1 from daily_lead_tasks t where t.day=r.day and t.status='queued') and not exists(select 1 from daily_lead_tasks t where t.day=r.day and t.status in ('queued','running') and t.kind in ('fetch','ocr'))")
    c.execute("update daily_lead_runs r set status=case when exists(select 1 from daily_lead_tasks t where t.day=r.day and status in ('failed','blocked')) then 'completed_with_gaps' else 'completed' end where status in ('queued','running') and not exists(select 1 from daily_lead_tasks t where t.day=r.day and t.status in ('queued','running'))");return
   c.execute("update daily_lead_tasks set status='running',attempts=attempts+1,started_at=now(),lease_until=now()+interval '15 minutes' where id=%s",(t['id'],));c.execute("update daily_lead_runs set status='running' where day=%s and status<>'blocked'",(t['day'],))
  page=None;metrics={};blocked=False;started=time.monotonic()
  try:
   if t['kind']=='fetch':
    with s.db() as c:n=c.execute('select * from raw_notes where note_id=%s',(t['target'],)).fetchone()
    if not n['body']:
     with s.db() as c:latest=c.execute('select url from discovery_records where note_id=%s order by observed_at desc limit 1',(n['note_id'],)).fetchone()
     page=CDP();page.navigate(latest['url'] if latest else n['original_url'],'#detail-desc');p=page.evaluate(DETAIL_JS)
     from note_identifiers import note_id_from_url
     if note_id_from_url(p.get('original_url',''))!=n['note_id']:raise ValueError('DETAIL_NOTE_ID_MISMATCH')
     p['note_id']=n['note_id']
     if not p.get('body'):raise ValueError('BODY_MISSING')
     p['images']=page.evaluate("(()=>[...document.querySelectorAll('.note-container .swiper-slide img')].map(e=>e.currentSrc||e.src).filter((x,i,a)=>x&&a.indexOf(x)===i))()") or []
     p['media_policy']='authorized_images';p['materials_complete']=False
     from ama_campaign import date_fields
     p.update(date_fields(p.get('date_display','')));s.store(p)
     # Commit relevant structured content before optional publication/image enrichment.
     metrics.update(commit_note(p['note_id']))
     from ama_publication import capture
     publication=capture(page,p)
     from daily_lead_images import register_images
     register_images(t,p['note_id'],p['images'])
     metrics.update(bodies_read=1,image_urls_found=len(p['images']),publication_status=publication['status'])
    if not metrics.get('ingest_committed'):metrics.update(commit_note(t['target']))
   elif t['kind']=='ocr':
    from daily_lead_images import run_image
    metrics=run_image(t)
    with s.db() as c:
     image=c.execute('select note_id from image_assets where image_id=%s',(uuid.UUID(t['target']),)).fetchone()
    metrics.update(commit_note(image['note_id']))
   else:
    page=CDP()
    if t['kind']=='keyword':url='https://www.xiaohongshu.com/search_result?keyword='+urllib.parse.quote(t['target'])
    else:
     with s.db() as c:url=c.execute('select profile_url from source_accounts where id=%s',(t['target'],)).fetchone()['profile_url']
    page.navigate(url,'section.note-item')
    from browser_sort import newest
    order=newest(page) if t['kind']=='keyword' else 'native_profile_order'
    items=page.evaluate(SEARCH_JS) or [];new=0;existing_ready=[]
    with s.db() as c:
     c.execute("insert into collection_jobs(id,scope_id,kind,target,status,cursor) values(%s,'scope-20250101-v1',%s,%s,'paused',%s) on conflict do nothing",(t['id'],t['kind'],t['target'],s.Jsonb({'owner':'daily_leads','coverage':'visible_first_page_only'})))
     collection=c.execute("select id from collection_jobs where id=%s or (scope_id='scope-20250101-v1' and kind=%s and target=%s) order by (id=%s) desc limit 1",(t['id'],t['kind'],t['target'],t['id'])).fetchone()
     if not collection:raise RuntimeError('COLLECTION_JOB_NOT_PERSISTED')
     job_id=collection['id']
     for rank,item in enumerate(items,1):
      exists=c.execute('select 1 from raw_notes where note_id=%s',(item['note_id'],)).fetchone()
      nid=persist_discovery(c,{'id':job_id,'target':t['target']},item,rank);register_author(c,item,job_id);new+=not bool(exists)
      c.execute('insert into daily_lead_notes values(%s,%s,%s) on conflict do nothing',(t['day'],nid,not bool(exists)))
      raw=c.execute('select * from raw_notes where note_id=%s',(nid,)).fetchone()
      priority=sum(w in (item.get('title') or '') for w in ['AI','融资','创业','创始','产品','招聘','机器人'])
      c.execute("insert into daily_lead_backlog(note_id,discovered_day,priority,status) values(%s,%s,%s,'pending_fetch') on conflict do nothing",(nid,t['day'],priority))
      if raw['body']:
       existing_ready.append(nid);continue
     count=c.execute("select count(*) n from daily_lead_tasks where day=%s and kind='fetch' and status<>'deferred_backlog'",(t['day'],)).fetchone()['n']
     batch_budget=max(0,t['budgets']['fetch']-count)
     candidates=c.execute("select distinct b.note_id,b.priority,d.search_result_rank from daily_lead_backlog b join discovery_records d on d.note_id=b.note_id join raw_notes n on n.note_id=b.note_id where d.job_id=%s and coalesce(n.body,'')='' and not exists(select 1 from daily_lead_tasks t where t.day=%s and t.kind='fetch' and t.target=b.note_id) order by b.priority desc,d.search_result_rank limit %s",(job_id,t['day'],max(0,batch_budget))).fetchall()
     for n in candidates:c.execute("insert into daily_lead_tasks(id,day,kind,target) values(%s,%s,'fetch',%s) on conflict do nothing",(uuid.uuid4(),t['day'],n['note_id']))
     if t['kind']=='keyword':c.execute('update search_keywords set daily_last_success=now() where keyword=%s',(t['target'],))
     else:c.execute('update source_accounts set daily_last_success=now(),daily_new_notes=%s where id=%s',(new,t['target']))
     metrics={'returned':len(items),'new_notes':new,'sort':order,'coverage':'visible_first_page_partial'}
     c.execute("update collection_jobs set status='completed',coverage_status='visible_first_page_partial',finished_at=now(),cursor=cursor||%s where id=%s",(s.Jsonb(metrics),job_id))
   if t['kind'] in ('keyword','account'):
    for nid in existing_ready:
     result=commit_note(nid)
     metrics['model_calls']=metrics.get('model_calls',0)+result['model_calls']
     metrics['model_tokens']=None if metrics['model_calls'] else 0
   metrics.update(elapsed_seconds=time.monotonic()-started)
   metrics.setdefault('model_calls',0);metrics.setdefault('model_tokens',0)
   with s.db() as c:c.execute("update daily_lead_tasks set status='succeeded',metrics=%s,finished_at=now() where id=%s",(s.Jsonb(metrics),t['id']))
  except Exception as e:
   blocked=isinstance(e,BrowserBlocked);message=type(e).__name__+':'+str(e)[:300]
   with s.db() as c:
    metrics.update(elapsed_seconds=time.monotonic()-started)
    metrics.setdefault('model_calls',None if 'SECTOR_MODEL' in message else 0);metrics.setdefault('model_tokens',None if 'SECTOR_MODEL' in message else 0)
    c.execute("update daily_lead_tasks set status=%s,error=%s,metrics=%s,finished_at=now() where id=%s",('blocked' if blocked else 'failed',message,s.Jsonb(metrics),t['id']))
    if blocked:c.execute("update daily_lead_runs set status='blocked',error=%s where day=%s",(message,t['day']))
   if isinstance(e,(IngestCommitError,psycopg.Error)):
    # A failed commit must not permit another crawl. The persisted failed task is resumable.
    with s.db() as c:c.execute("update daily_lead_runs set status='processing_failed',error=%s where day=%s",('INGEST_COMMIT_FAILED:'+message,t['day']))
   if blocked:
    browser_status('blocked',message)
    if 'BROWSER_DISCONNECTED' in message:
     from browser_reconnect import schedule
     schedule(str(t['day']),manual=False)
   if blocked and page:
    try:page.call('Page.bringToFront')
    except Exception:pass
  finally:
   if page:
    if blocked:page.ws.close()
    else:page.close()

@router.post('/collect')
def collect():
 from browser_reconnect import schedule
 day=create()
 return {'day':day,'browser_recovery':schedule(day)}

GROUP_LABELS={'startup':'创业','team':'团队与招募','funding':'融资','university':'高校与科研',
 'technology':'技术方向','technology_event':'技术事件组合','ama':'AMA 问答','sector':'AI 细分赛道','user':'自定义'}
def keyword_progress(c,day):
 total=c.execute('select count(*) n from search_keywords where enabled').fetchone()['n']
 planned=c.execute("select count(*) n from daily_lead_tasks where day=%s and kind='keyword'",(day,)).fetchone()['n']
 done=c.execute("select count(*) n from daily_lead_tasks where day=%s and kind='keyword' and status='succeeded'",(day,)).fetchone()['n']
 covered=c.execute("select count(distinct k.keyword) n from search_keywords k join daily_lead_tasks t on t.kind='keyword' and t.target=k.keyword and t.day=%s",(day,)).fetchone()['n']
 groups=c.execute("""select k.layer,count(*) n,
    count(*) filter(where exists(select 1 from daily_lead_tasks t where t.day=%s and t.kind='keyword' and t.target=k.keyword)) done
   from search_keywords k where k.enabled group by k.layer order by n desc""",(day,)).fetchall()
 for g in groups:g['label']=GROUP_LABELS.get(g['layer'],g['layer'])
 return {'total':total,'planned':planned,'done':done,'covered':covered,'groups':groups}

def append_batch(budgets=None):
 """同一天继续下一批：只挑今天还没跑过的关键词，不重复搜索。"""
 budgets=budgets or settings()
 with s.db() as c:
  c.execute("select pg_advisory_xact_lock(hashtext('daily_leads_create'))")
  day=c.execute("select (now() at time zone 'Asia/Shanghai')::date d").fetchone()['d']
  run=c.execute('select status from daily_lead_runs where day=%s',(day,)).fetchone()
  if not run:return {'added':0,'reason':'NO_RUN_TODAY'}
  running=c.execute("select count(*) n from daily_lead_tasks where day=%s and status in ('queued','running')",(day,)).fetchone()['n']
  if running:return {'added':0,'reason':'RUNNING','running':running}
  keys=c.execute("""select k.keyword target from search_keywords k where k.enabled
     and not exists(select 1 from daily_lead_tasks t where t.day=%s and t.kind='keyword' and t.target=k.keyword)
     order by k.daily_priority,k.daily_last_success nulls first,k.keyword limit %s""",(day,budgets['keyword'])).fetchall()
  for x in keys:
   c.execute('insert into daily_lead_tasks(id,day,kind,target) values(%s,%s,%s,%s) on conflict do nothing',(uuid.uuid4(),day,'keyword',x['target']))
  if keys:c.execute("update daily_lead_runs set status='queued',error=null where day=%s",(day,))
  return {'added':len(keys),'remaining':keyword_progress(c,day)['total']-keyword_progress(c,day)['covered']}

@router.post('/collect-next')
def collect_next():
 from browser_reconnect import schedule
 r=append_batch()
 if r.get('added'):
  with s.db() as c:r['day']=str(c.execute("select (now() at time zone 'Asia/Shanghai')::date d").fetchone()['d'])
  r['browser_recovery']=schedule(r['day'])
 return r
@router.get('/settings')
def settings():
 path=s.ROOT/'daily-leads-policy.json'
 return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'keyword':30,'account':20,'fetch':100,'ocr':50}
@router.post('/settings')
def set_settings(payload:dict):
 bounds={'keyword':100,'account':100,'fetch':300,'ocr':100}
 if set(payload)!=set(bounds) or any(type(payload[k]) is not int or payload[k]<0 or payload[k]>v for k,v in bounds.items()):raise HTTPException(400,'invalid quota')
 path=s.ROOT/'daily-leads-policy.json';temp=path.with_suffix('.tmp');temp.write_text(json.dumps(payload),encoding='utf-8');temp.replace(path)
 return {'saved':True,'effective':'next daily run; existing day budget unchanged'}
@router.get('/report')
def report():
 with s.db() as c:
  run=c.execute('select * from daily_lead_runs order by day desc limit 1').fetchone()
  if not run:return {'run':None,'tasks':[],'leads':[]}
  tasks=c.execute('select kind,status,count(*) n,sum((metrics->>\'returned\')::int) returned,sum((metrics->>\'bodies_read\')::int) bodies_read from daily_lead_tasks where day=%s group by kind,status',(run['day'],)).fetchall()
  counts=c.execute('select count(*) unique_discovered,count(*) filter(where was_new) new_notes from daily_lead_notes where day=%s',(run['day'],)).fetchone()
  leads=c.execute('select l.*,n.original_url,n.published_at,n.payload->>\'title\' title,n.payload->>\'author_nickname\' author from startup_leads l join daily_lead_notes d using(note_id) join raw_notes n using(note_id) where d.day=%s order by score desc limit 300',(run['day'],)).fetchall()
  failures=c.execute("select kind,target,status,error from daily_lead_tasks where day=%s and status in ('failed','blocked')",(run['day'],)).fetchall()
  usage=c.execute("select coalesce(sum((metrics->>'model_calls')::int),0) model_calls,case when count(*) filter(where metrics ? 'model_tokens' and metrics->>'model_tokens' is null)>0 then null else coalesce(sum((metrics->>'model_tokens')::int),0) end model_tokens,coalesce(sum((metrics->>'ocr_processed')::int),0) ocr_processed,coalesce(sum((metrics->>'ocr_cache_reused')::int),0) ocr_cache_reused,coalesce(sum((metrics->>'ocr_seconds')::float),0) ocr_seconds,coalesce(sum((metrics->>'ocr_external_cost')::float),0) ocr_external_cost from daily_lead_tasks where day=%s",(run['day'],)).fetchone()
  quality=c.execute("select classification,count(*) n from startup_leads l join daily_lead_notes d using(note_id) where day=%s group by classification",(run['day'],)).fetchall()
  counts.update(c.execute("select count(*) filter(where coalesce(n.body,'')='') deferred_body,count(*) filter(where coalesce(n.body,'')<>'') available_body from daily_lead_notes d join raw_notes n using(note_id) where d.day=%s",(run['day'],)).fetchone())
  grouped={}
  for l in leads:
   mentions=c.execute('select * from startup_project_mentions where note_id=%s',(l['note_id'],)).fetchall()
   if mentions:
    for m in mentions:
     key=m['project_key']
     if key not in grouped:grouped[key]={**l,'project_key':key,'display_name':m['project_name'],'source_label':m['source_label'],'identity_status':m['identity_status'],'fields':m['fields'],'evidence':m['evidence'],'sources':[]}
     grouped[key]['sources'].append({'note_id':l['note_id'],'title':l['title'],'url':l['original_url']})
    continue
   key=l['project_key']
   if key not in grouped:grouped[key]={**l,'sources':[]}
   grouped[key]['sources'].append({'note_id':l['note_id'],'title':l['title'],'url':l['original_url']})
  counts['named_project_candidates']=c.execute('select count(distinct m.project_key) n from startup_project_mentions m join daily_lead_notes d using(note_id) where day=%s',(run['day'],)).fetchone()['n']
  return {'run':run,'tasks':tasks,'counts':counts,'leads':list(grouped.values()),'quality':quality,'failures':failures,'usage':usage,'keyword_progress':keyword_progress(c,run['day']),'verification':'candidate_only_not_independently_verified','coverage':'visible_result_subset_not_complete_history','cost_note':'local OCR seconds measured; electricity/hardware cost not metered; local OCR; authorized model classification; token usage unavailable when null; Qovia unused'}

@router.get('/search')
def search(query:str='',limit:int=15):
 with s.db() as c:
  projects=c.execute("select m.project_name,m.project_key,m.note_id,m.source_label,m.identity_status,m.fields,m.evidence,n.original_url,n.published_at,l.score from startup_project_mentions m join raw_notes n using(note_id) join startup_leads l using(note_id) where l.classification<>'low' and (m.project_name ilike %s or m.fields::text ilike %s) order by l.score desc limit %s",('%'+query+'%','%'+query+'%',max(1,min(limit,20)))).fetchall()
  rows=c.execute("select l.note_id,l.project_key,l.display_name,l.score,l.source_label,l.fields,l.signals,n.original_url,n.published_at from startup_leads l join raw_notes n using(note_id) where l.classification<>'low' and (l.display_name ilike %s or l.fields::text ilike %s or n.payload->>'title' ilike %s) order by l.score desc,l.updated_at desc limit %s",('%'+query+'%','%'+query+'%','%'+query+'%',max(1,min(limit,20)))).fetchall()
  return {'results':projects if projects else rows,'scope':'saved_candidates','verification':'not_independently_verified'}

@router.get('/sources')
def sources():
 with s.db() as c:return c.execute('select id,nickname,profile_url,research_score,daily_watch,daily_last_success,daily_new_notes,identity_status from source_accounts where profile_url is not null order by daily_watch desc,research_score desc nulls last limit 300').fetchall()
@router.post('/sources/{account_id}/watch')
def watch(account_id:str,enabled:bool=True):
 with s.db() as c:
  r=c.execute('update source_accounts set daily_watch=%s where id=%s and profile_url is not null returning id,daily_watch',(enabled,account_id)).fetchone()
  if not r:raise HTTPException(404,'source missing')
  return r
@router.get('/keywords')
def keywords():
 with s.db() as c:return c.execute('select keyword,layer,enabled,daily_priority,daily_last_success from search_keywords order by daily_priority,keyword').fetchall()
@router.post('/keyword')
def keyword(payload:dict):
 key=str(payload.get('keyword','')).strip()
 if not key or len(key)>100:raise HTTPException(400,'keyword required, max 100 characters')
 with s.db() as c:c.execute('insert into search_keywords(keyword,layer,enabled,daily_priority) values(%s,%s,%s,%s) on conflict(keyword) do update set enabled=excluded.enabled,daily_priority=excluded.daily_priority',(key,'user',bool(payload.get('enabled',True)),max(0,min(100,int(payload.get('priority',50))))))
 return {'saved':True}
@router.post('/resume')
def resume():
 from browser_cdp import probe_manual_resume
 st=probe_manual_resume()
 if st['status']!='ready':raise HTTPException(409,st)
 with s.db() as c:
  c.execute("update daily_lead_tasks set status='queued' where day=current_date and status='blocked' and attempts<2")
  c.execute("update daily_lead_runs set status='queued',error=null where day=current_date and status='blocked'")
 return {'status':'resumed'}
def loop():
 while True:
  try:tick()
  except Exception as e:print('daily_lead_worker_error',type(e).__name__,str(e)[:150],flush=True)
  time.sleep(15)
def install(app):
 migrate();app.include_router(router)
 @app.on_event('startup')
 def start():threading.Thread(target=loop,daemon=True).start()

"""Normal browser search, persistent per-source checkpoints; no private APIs."""
import json,re,sys,hashlib
from pathlib import Path
from datetime import datetime,timedelta
from urllib.parse import quote
from psycopg.types.json import Jsonb
import wi_db as db
from wi_channels import sanitize
from wechat_search_date_gate import filter_rows
ROOT=db.ROOT.parent/'wechat-collector-core';OUT=ROOT/'runtime/yuanbao-browser'

def start(conn,jid):
 from wechat_manual_weekly_policy import BJ
 now=datetime.now(BJ)
 job=conn.execute('SELECT * FROM wechat_agent_business.manual_weekly_jobs WHERE job_id=%s FOR UPDATE',(jid,)).fetchone()
 if not job:raise ValueError('任务不存在')
 snapshot=job['source_snapshot'];n=0
 for s in snapshot['sources']:
  if s['provider']!='COLLECTOR_YUANBAO_FALLBACK':continue
  status=s.get('browser_status')
  if status in ('SEARCH_PARTIAL','AUTO_QUEUED','AUTO_RUNNING'):continue
  if status in ('AUTH_REQUIRED','RATE_LIMITED'):
   if blocking(s,now):continue
   # 验证/限流已过窗口：重新排队，且不把验证中断计成失败次数
   s.pop('browser_blocked_at',None);s['browser_attempts']=0;s.pop('reason',None)
  if s.get('browser_attempts',0)>=3:continue
  s['browser_status']='AUTO_QUEUED';s['status']='AUTO_QUEUED';n+=1
 conn.execute('UPDATE wechat_agent_business.manual_weekly_jobs SET source_snapshot=%s,updated_at=now() WHERE job_id=%s',(Jsonb(snapshot),jid))
 return {'job_id':jid,'queued_sources':n}

BLOCK_WINDOW=timedelta(minutes=15)

def blocking(source,now):
 """只有窗口内的验证/限流才算有效熔断；老记录不再永久锁死整条元宝链路。"""
 if source.get('browser_status') not in ('AUTH_REQUIRED','RATE_LIMITED'):return False
 stamp=source.get('browser_blocked_at')
 if not stamp:return False
 try:moment=datetime.fromisoformat(stamp)
 except ValueError:return False
 if moment.tzinfo is None:return False
 return now-moment<BLOCK_WINDOW

def save(jid,wid,changes):
 if changes.get('browser_status') in ('AUTH_REQUIRED','RATE_LIMITED'):
  from wechat_manual_weekly_policy import BJ
  changes={**changes,'browser_blocked_at':datetime.now(BJ).isoformat()}
 with db.connection() as c:
  j=c.execute('SELECT source_snapshot FROM wechat_agent_business.manual_weekly_jobs WHERE job_id=%s FOR UPDATE',(jid,)).fetchone();snap=j['source_snapshot']
  for s in snap['sources']:
   if s['whitelist_id']==wid:s.update(changes)
  c.execute('UPDATE wechat_agent_business.manual_weekly_jobs SET source_snapshot=%s,updated_at=now() WHERE job_id=%s',(Jsonb(snap),jid))

UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
BLOCK_PATTERN=r'验证码|安全验证|访问过于频繁|完成验证|当前访问存在异常|暂时阻止本次访问|重新验证|无法访问该页面|确认这些请求是您的正常行为'

def _run(source,start,end,pace=(12,26),headless=True):
 sys.path.insert(0,str(ROOT/'test-deps'))
 import random,time
 from playwright.sync_api import sync_playwright
 from wechat_manual_weekly_policy import BJ
 chrome=next(Path(r'C:\Users\23597\AppData\Local\ms-playwright\chromium-1243').rglob('chrome.exe'))
 query=source['account_name']
 url='https://so.qq.com/isearch?tab=weixin_article&query='+quote(query)
 # 元宝会对连续自动化请求做风控：复用持久化配置保留 cookie，伪装正式浏览器，来源之间留间隔
 profile=OUT/'profile';profile.mkdir(parents=True,exist_ok=True)
 time.sleep(random.uniform(*pace))
 with sync_playwright() as p:
  ctx=p.chromium.launch_persistent_context(str(profile),executable_path=str(chrome),headless=headless,
   user_agent=UA,viewport={'width':1366,'height':900},locale='zh-CN',
   args=['--disable-blink-features=AutomationControlled','--lang=zh-CN'])
  try:
   page=ctx.pages[0] if ctx.pages else ctx.new_page()
   page.goto(url,wait_until='domcontentloaded',timeout=30000)
   try:
    page.wait_for_function("document.querySelector('main a[data-log]') || /验证码|安全验证|访问过于频繁|没有找到|当前访问存在异常|暂时阻止|重新验证/.test(document.body.innerText)",timeout=20000)
   except Exception:pass
   text=page.locator('body').inner_text()
   hit=re.search(BLOCK_PATTERN,text)
   links=page.evaluate("document.querySelectorAll('main a[data-log]').length")
   if hit and not links and not headless:
    # 可见窗口：给用户最多 120 秒自己过验证，过了就接着解析这一条
    try:page.wait_for_function("document.querySelector('main a[data-log]') || /没有找到|暂无结果|无相关结果/.test(document.body.innerText)",timeout=120000)
    except Exception:pass
    page.wait_for_timeout(1500)
    text=page.locator('body').inner_text();hit=re.search(BLOCK_PATTERN,text)
    links=page.evaluate("document.querySelectorAll('main a[data-log]').length")
   if hit:raise RuntimeError('AUTH_REQUIRED: 元宝触发腾讯风控（'+hit.group(0)+'），自动检索暂停，需在浏览器完成验证')
   if not links and len(text.strip())<120:raise RuntimeError('AUTH_REQUIRED: 元宝返回空白页（正文仅 '+str(len(text.strip()))+' 字符），按拦截处理，自动检索暂停')
   rows=page.evaluate('''() => [...document.querySelectorAll('main a[data-log]')].filter(a=>{try{return JSON.parse(a.dataset.log).linkid==='title'&&a.href.includes('mp.weixin.qq.com')}catch{return false}}).map(a=>{const card=a.parentElement;const links=[...card.querySelectorAll('a[data-log]')];const src=links.find(x=>JSON.parse(x.dataset.log).linkid==='source');return {title:a.innerText,url:a.href,source:src?.innerText||'',snippet:links.find(x=>JSON.parse(x.dataset.log).linkid==='summary')?.innerText||''}})''')
   if not rows and not re.search('没有找到|暂无结果|无相关结果',text):raise RuntimeError('PARSER_UNCONFIRMED: 未识别搜索结果，不记为无文章')
   now=datetime.now(BJ);OUT.mkdir(exist_ok=True,parents=True);path=OUT/(hashlib.sha256((query+now.isoformat()).encode()).hexdigest()[:24]+'.json')
   items,report,decisions=filter_rows(rows,source['account_name'],start,end,now,page.url)
   keywords=source.get('keywords') or ['融资','种子轮','天使轮','Pre-A','A轮','A+轮','B轮','获投','领投','跟投','战略投资','被投企业','我们投资了','独家投资','投资公告']
   if isinstance(keywords,str):keywords=[x.strip() for x in re.split(r'[,，\n]',keywords) if x.strip()]
   dated=items
   items=[item for item in dated if any(k.casefold() in (item['title']+' '+item.get('snippet','')).casefold() for k in keywords)]
   report.update(keyword_matched=len(items),keyword_filtered=len(dated)-len(items),search_mode='ACCOUNT_NAME_ONLY',keywords=keywords)
   path.write_text(json.dumps({'query':query,'url':page.url,'observed_at':now.isoformat(),'rows':rows,'date_window':{'start':str(start),'end':str(end)},'date_decisions':decisions,'counts':report,'coverage':'FIRST_VISIBLE_PAGE_ONLY'},ensure_ascii=False,indent=2),encoding='utf-8')
   # 页面内采集需要逐条原始结果（含范围外/日期不明/号不匹配），供用户当场判断
   seen={d['url']:d for d in decisions}
   annotated=[]
   for r in rows:
    parts=[x.strip() for x in (r.get('source') or '').splitlines() if x.strip()]
    d=seen.get(r['url'])
    annotated.append({**r,
     'name_ok':bool(parts) and parts[0]==source['account_name'],
     'matched_name':parts[0] if parts else '',
     'displayed_date':(parts[-1] if len(parts)>1 else ''),
     'decision':d['decision'] if d else 'NAME_MISMATCH',
     'resolved_date':d['resolved_date'] if d else None,
     'keyword_hit':any(k.casefold() in ((r.get('title') or '')+' '+(r.get('snippet') or '')).casefold() for k in keywords)})
   return items,{**report,'search_evidence':str(path),'coverage':'FIRST_VISIBLE_PAGE_ONLY'},annotated
  finally:ctx.close()

def search(source,start,end):
 items,report,_=_run(source,start,end)
 return items,report

def collect_one(jid,wid,headful=False):
 """页面内采集：由前端点击驱动，当场跑一条来源，把原始结果直接回给页面。"""
 from wechat_manual_weekly_policy import BJ
 from wechat_manual_yuanbao import import_results
 with db.connection() as guard:
  if not guard.execute("SELECT pg_try_advisory_lock(hashtext('yuanbao-browser-search')) ok").fetchone()['ok']:
   return {'status':'BUSY','message':'后台正在占用浏览器检索，请 10 秒后重试'}
  try:
   now=datetime.now(BJ)
   job=db.one('SELECT * FROM wechat_agent_business.manual_weekly_jobs WHERE job_id=%s',(jid,))
   if not job:raise ValueError('任务不存在')
   source=next((s for s in job['source_snapshot']['sources'] if s['whitelist_id']==wid),None)
   if not source or source.get('provider')!='COLLECTOR_YUANBAO_FALLBACK':raise ValueError('该来源不属于元宝检索')
   save(jid,wid,{'browser_status':'AUTO_RUNNING','status':'AUTO_RUNNING','browser_attempts':source.get('browser_attempts',0)+1,'page_collect_at':now.isoformat(),'reason':'页面内采集进行中'})
   page_mode(jid,now)
   try:
    items,report,rows=_run(source,job['start_date'],job['end_date'],pace=(5,9),headless=not headful)
    imported=0
    for i in range(0,len(items),20):
     with db.connection() as c:imported+=import_results(c,jid,wid,items[i:i+20])['imported']
    save(jid,wid,{'browser_status':'SEARCH_PARTIAL','status':'SEARCH_PARTIAL','browser_result':report,
     'reason':f"页面内采集完成：命中日期 {report['in_range']} 条，关键词通过 {report['keyword_matched']} 条，本次新增入库 {imported} 条"})
    return {'status':'OK','account_name':source['account_name'],'imported':imported,'report':report,'rows':rows}
   except Exception as e:
    err=sanitize(str(e))[:700];state='AUTH_REQUIRED' if 'AUTH_REQUIRED' in err else 'SEARCH_FAILED'
    save(jid,wid,{'browser_status':state,'status':state,'reason':err})
    return {'status':state,'account_name':source['account_name'],'message':err,'rows':[]}
  finally:guard.execute("SELECT pg_advisory_unlock(hashtext('yuanbao-browser-search'))")

PAGE_MODE_WINDOW=timedelta(minutes=20)

def page_mode(jid,now):
 """标记该任务为页面驱动，后台 worker 在窗口内不再抢这些来源。"""
 with db.connection() as c:
  j=c.execute('SELECT source_snapshot FROM wechat_agent_business.manual_weekly_jobs WHERE job_id=%s FOR UPDATE',(jid,)).fetchone()
  snap=j['source_snapshot'];snap['page_mode_at']=now.isoformat()
  c.execute('UPDATE wechat_agent_business.manual_weekly_jobs SET source_snapshot=%s,updated_at=now() WHERE job_id=%s',(Jsonb(snap),jid))

AUTO_DISABLED=True

def process_one():
 """元宝检索已改为页面驱动：由前端点「每周定向采集 · 元宝」逐条调
 POST /{job_id}/yuanbao-collect，后台不再抢跑，避免和页面抢同一个浏览器配置。
 如需恢复后台自动检索，把 AUTO_DISABLED 改成 False。"""
 if AUTO_DISABLED:return
 with db.connection() as guard:
  if not guard.execute("SELECT pg_try_advisory_lock(hashtext('yuanbao-browser-search')) ok").fetchone()['ok']:return
  try:
   jobs=db.rows('SELECT * FROM wechat_agent_business.manual_weekly_jobs ORDER BY created_at')
   from wechat_manual_weekly_policy import BJ
   now=datetime.now(BJ)
   # 页面内采集进行中的任务不再由后台 worker 插手，避免两边抢同一个浏览器
   active=[]
   for j in jobs:
    stamp=j['source_snapshot'].get('page_mode_at')
    if stamp:
     try:
      moment=datetime.fromisoformat(stamp)
      if moment.tzinfo and now-moment<PAGE_MODE_WINDOW:continue
     except ValueError:pass
    active.append(j)
   jobs=active
   if any(blocking(s,now) for j in jobs for s in j['source_snapshot']['sources']):return
   pair=next(((j,s) for j in jobs for s in j['source_snapshot']['sources'] if s.get('browser_status') in ('AUTO_QUEUED','AUTO_RUNNING') and s.get('browser_attempts',0)<3),None)
   if not pair:return
   job,s=pair;jid=job['job_id'];wid=s['whitelist_id'];save(jid,wid,{'browser_status':'AUTO_RUNNING','status':'AUTO_RUNNING','browser_attempts':s.get('browser_attempts',0)+1})
   try:
    items,report=search(s,job['start_date'],job['end_date'])
    from wechat_manual_yuanbao import import_results
    for i in range(0,len(items),20):
     with db.connection() as c:import_results(c,jid,wid,items[i:i+20])
    save(jid,wid,{'browser_status':'SEARCH_PARTIAL','status':'SEARCH_PARTIAL','browser_result':report,'reason':f"当前页日期筛选：范围内 {report['in_range']}，关键词通过 {report['keyword_matched']}，关键词不符 {report['keyword_filtered']}，范围外 {report['out_of_range']}，日期不明 {report['date_unconfirmed']}；仅范围内进入候选，未宣称完整覆盖"})
   except Exception as e:
    err=sanitize(str(e))[:700];state='AUTH_REQUIRED' if 'AUTH_REQUIRED' in err else 'SEARCH_FAILED'
    save(jid,wid,{'browser_status':state,'status':state,'reason':err})
  finally:guard.execute("SELECT pg_advisory_unlock(hashtext('yuanbao-browser-search'))")

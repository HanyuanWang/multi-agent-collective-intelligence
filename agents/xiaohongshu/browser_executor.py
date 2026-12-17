"""Background browser executor. Public text only, 8-second navigation pacing."""
import datetime,hashlib,json,re,time,uuid,urllib.parse
import pg_store as s
from psycopg.types.json import Jsonb
from browser_cdp import CDP,BrowserBlocked,probe
from text_analysis import date_from_display,annotate
from pipeline import archive
from note_identifiers import note_id_from_url
SEARCH_JS=r'''(()=>[...document.querySelectorAll('section.note-item')].map(e=>{const a=e.querySelector('a.title')||[...e.querySelectorAll('a')].find(a=>a.href.includes('xsec_token')&&/\/(explore|search_result)\//.test(a.href));const au=e.querySelector('a.author')||e.querySelector('a[href*="/user/profile/"]');return {note_id:e.getAttribute('data-note-id')||a?.href.match(/\/(?:explore|search_result)\/([a-f0-9]{24})/)?.[1],url:a?.href,title:e.querySelector('.title')?.innerText||'',author_id:au?.href.match(/profile\/([^?]+)/)?.[1],author_name:au?.querySelector('.name')?.innerText||au?.innerText,profile_url:au?.href}}).filter(x=>x.note_id&&x.url))()'''
DETAIL_JS=r'''(()=>{const body=document.querySelector('#detail-desc')?.innerText||'';const a=document.querySelector('.note-container .author a.name')||[...document.querySelectorAll('.note-container .author a')].find(a=>a.innerText.trim());return {note_id:location.pathname.match(/([a-f0-9]{24})/)?.[1],original_url:location.href,title:document.querySelector('#detail-title')?.innerText||'',body,author_id:a?.href.match(/profile\/([^?]+)/)?.[1],author_nickname:a?.innerText.trim(),author_profile:a?.href,date_display:document.querySelector('.note-content .date')?.innerText||'',images:[],media_policy:'text_only',source:'dedicated_browser_visible_dom',rights:'user_authorized_readonly_local_research',materials_complete:false}})()'''

def browser_status(status,reason=None):
 with s.db() as c:
  c.execute('INSERT INTO browser_state(id,status,reason) VALUES(1,%s,%s) ON CONFLICT(id) DO UPDATE SET status=excluded.status,reason=excluded.reason,updated_at=now()',(status,reason))
  if status in ['blocked','login_required','disconnected']:
   new_alert=c.execute('INSERT INTO agent_alerts(kind,reason) SELECT %s,%s WHERE NOT EXISTS(SELECT 1 FROM agent_alerts WHERE kind=%s AND resolved_at IS NULL) RETURNING id',(status,reason or status,status)).fetchone()
   if new_alert:
    import os,subprocess
    if os.name=='nt':
     try:subprocess.Popen(['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(s.ROOT/'notify-pause.ps1')],creationflags=subprocess.CREATE_NO_WINDOW)
     except OSError:pass

def checkpoint(job_id,**fields):
 with s.db() as c:
  j=c.execute('SELECT cursor FROM collection_jobs WHERE id=%s FOR UPDATE',(job_id,)).fetchone();cursor=j['cursor'] or {};cursor.update(fields)
  c.execute('UPDATE collection_jobs SET cursor=%s WHERE id=%s',(Jsonb(cursor),job_id))

def log(job_id,status,detail):
 with s.db() as c:c.execute('INSERT INTO job_logs(job_id,status,detail) VALUES(%s,%s,%s)',(job_id,status,detail))

def register_author(c,item,job_id):
 aid=item.get('author_id');url=item.get('profile_url') or item.get('author_profile')
 if not aid or not url or not re.fullmatch('[a-f0-9]{24}',aid):return
 name=item.get('author_name') or item.get('author_nickname') or aid
 c.execute("INSERT INTO source_accounts(id,nickname,profile_url,identity_status) VALUES(%s,%s,%s,'candidate') ON CONFLICT(id) DO UPDATE SET profile_url=excluded.profile_url,last_discovered_at=now()",(aid,name,url))
 # Proven existing author link; identity still not verified; do not auto-expand to unrelated private data.
 c.execute('UPDATE source_accounts SET last_discovered_at=now() WHERE id=%s',(aid,))
 c.execute('INSERT INTO source_observations(account_id,job_id,profile_url,nickname) VALUES(%s,%s,%s,%s)',(aid,job_id,url,name))
 c.execute("INSERT INTO daily_schedules(kind,target,enabled) VALUES('account',%s,false) ON CONFLICT DO NOTHING",(aid,))

def execute(job):
 page=CDP()
 try:
  if job['kind']=='publication':
   page.navigate(job['target'],'#detail-desc')
   from publication import capture,apply_date_proofs
   proofs=capture(page);nid=job['cursor']['note_id']
   with s.db() as c:
    p=c.execute('SELECT payload FROM raw_notes WHERE note_id=%s',(nid,)).fetchone()['payload']
    value=apply_date_proofs(c,p,proofs)
    c.execute("UPDATE collection_jobs SET status='completed',coverage_status=%s,returned_count=%s,finished_at=now(),last_success=now(),blocked_reason=%s WHERE id=%s",('publication_proof_obtained' if value else 'publication_year_unknown',len(proofs),None if value else 'Public date remains incomplete; no inferred year',job['id']))
   log(job['id'],'date_check','Published date obtained' if value else 'Unknown year or modified date only; retained as unknown');return
  if job['kind']=='profile_review':
   page.navigate(job['target'])
   time.sleep(3)
   result=page.evaluate("(()=>({nickname:document.querySelector('.user-name')?.innerText,bio:document.querySelector('.user-desc')?.innerText,profile_url:location.href}))()") or {}
   if not result.get('nickname'):raise RuntimeError('PUBLIC_PROFILE_FIELDS_UNAVAILABLE')
   with s.db() as c:
    c.execute('UPDATE source_accounts SET nickname=%s,bio=%s WHERE id=%s',(result['nickname'],result.get('bio'),job['cursor']['account_id']))
    bio=result.get('bio') or '';category='unclassified'
    if re.search('基金|创投|投资人',bio):category='investor_self_claim'
    elif re.search('创始人|Founder|CEO|创业公司',bio,re.I):category='founder_or_company_self_claim'
    elif re.search('孵化|加速器|创业社区|技术社区|Demo Day',bio,re.I):category='incubator_or_community_self_claim'
    elif re.search('媒体|记者|编辑|科技资讯',bio):category='media_self_claim'
    elif re.search('实验室|研究员|教授|成果转化',bio):category='research_or_transfer_self_claim'
    c.execute('UPDATE source_accounts SET source_category=%s WHERE id=%s',(category,job['cursor']['account_id']))
    c.execute('INSERT INTO source_observations(account_id,job_id,profile_url,nickname,bio) VALUES(%s,%s,%s,%s,%s)',(job['cursor']['account_id'],job['id'],result['profile_url'],result['nickname'],result.get('bio')))
    c.execute("UPDATE collection_jobs SET status='completed',coverage_status='public_profile_read_identity_unverified',finished_at=now(),last_success=now() WHERE id=%s",(job['id'],))
   return
  if job['kind']=='detail':
   page.navigate(job['target'],'#detail-desc');time.sleep(2)
   p=page.evaluate(DETAIL_JS)
   canonical_id=note_id_from_url(p.get('original_url','')) if p else None
   if not canonical_id:raise RuntimeError('NOTE_ID_UNPROVEN: official note path required')
   if p.get('note_id')!=canonical_id:p['dom_note_id_observed']=p.get('note_id')
   p['note_id']=canonical_id
   from publication import capture,apply_date_proofs
   from feed_mapping import NATIVE_DETAIL_JS,augment
   date_proofs=capture(page)
   date_proofs.extend(augment(p,page.evaluate(NATIVE_DETAIL_JS)))
   p['publication_proofs']=date_proofs
   if not p.get('body'):raise RuntimeError('BODY_MISSING: title is not full text')
   if not p.get('note_id'):raise RuntimeError('NOTE_ID_MISSING')
   p['published_at']=date_from_display(p['date_display']);p['publication_time_status']='explicit_date' if p['published_at'] else 'unknown_year_or_relative';p['discovery_keyword']=job['cursor'].get('keyword','')
   p['dom_evidence']=archive('browser_text',p)
   result=s.store(p)
   with s.db() as c:
    annotate(c,p);register_author(c,p,job['id']);apply_date_proofs(c,p,date_proofs)
    from model_review import review
    review(c,p)
    if p.get('published_at'):
     c.execute("UPDATE coverage_shards SET status='partial' WHERE keyword=%s AND start_at<=%s::timestamptz::date AND end_at>%s::timestamptz::date",(p['discovery_keyword'],p['published_at'],p['published_at']))
    c.execute("UPDATE collection_jobs SET status='completed',coverage_status='discovered_note_text_obtained',returned_count=1,unique_count=1,structured_count=0,inserted_count=%s,finished_at=now(),last_success=now(),blocked_reason=NULL WHERE id=%s",(1 if result['status'] in ('stored','upgraded_from_metadata') else 0,job['id']))
   log(job['id'],'stored',json.dumps({'note_id':p['note_id'],'body_characters':len(p['body']),'storage':result['status'],'model_review':'pending'},ensure_ascii=False));return
  if job['kind']=='keyword':url='https://www.xiaohongshu.com/search_result?keyword='+urllib.parse.quote(job['target'])+'&source=web_explore_feed'
  elif job['kind']=='account':
   with s.db() as c:account=c.execute('SELECT profile_url FROM source_accounts WHERE id=%s',(job['target'],)).fetchone()
   if not account or not account['profile_url']:raise ValueError('STABLE_PROFILE_ID_REQUIRED')
   url=account['profile_url']
  else:raise RuntimeError('UNSUPPORTED_JOB_KIND')
  page.navigate(url,'section.note-item');time.sleep(1)
  from browser_sort import newest
  selected_sort=newest(page) if job['kind']=='keyword' else 'account_native_order'
  resume_scroll=min(int(job['cursor'].get('resume_scroll',job['cursor'].get('scroll',0))),30)
  config=json.loads((s.ROOT/'throughput-policy.json').read_text(encoding='utf-8'))
  page_budget=config['deep_search_pages'] if resume_scroll else config['initial_search_pages']
  def persist_batch(rows,observation):
   with s.db() as c:
    before_count=c.execute('SELECT count(*) n FROM discovery_records WHERE job_id=%s',(job['id'],)).fetchone()['n']
    for rank,item in enumerate(rows,1):
     from relevance_rules import discovery_priority
     item['priority']=discovery_priority(item.get('title',''))
     from durable_pipeline import persist_discovery
     proven_id=note_id_from_url(item.get('url',''))
     if proven_id and item.get('note_id')!=proven_id:
      observed_id=item.get('note_id');item['note_id']=proven_id
      c.execute("INSERT INTO job_logs(job_id,status,detail) VALUES(%s,'search_dom_id_corrected_from_official_url',%s)",(job['id'],json.dumps({'observed':observed_id,'proven_note_id':proven_id,'url':item['url']},ensure_ascii=False)))
     try:
      with c.transaction():persist_discovery(c,job,item,rank)
     except ValueError as invalid:
      c.execute("INSERT INTO job_logs(job_id,status,detail) VALUES(%s,'discovery_identity_unresolved',%s)",(job['id'],json.dumps({'error':str(invalid),'observed_result':item,'retained_for_review':True},ensure_ascii=False)))
      continue
     register_author(c,item,job['id'])
     # Exact note id prevents duplicate detail work across different search URLs.
     taskkey='note:'+item['note_id']
     if not c.execute("SELECT 1 FROM raw_notes WHERE note_id=%s AND length(coalesce(body,''))>0",(item['note_id'],)).fetchone():
      c.execute("INSERT INTO collection_jobs(id,scope_id,kind,target,range_start,range_end,task_key,cursor) VALUES(%s,'scope-20250101-v1','detail',%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",(uuid.uuid4(),item['url'],job['range_start'],job['range_end'],taskkey,Jsonb({'keyword':job['target'],'parent_job':str(job['id']),'research_signal':item['priority'],'author_id':item.get('author_id')})))
    count=c.execute('SELECT count(*) AS n FROM discovery_records WHERE job_id=%s',(job['id'],)).fetchone()['n']
    c.execute('INSERT INTO traversal_batches(job_id,batch_index,phase,returned_count,new_job_notes,note_ids,target_start,target_end) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',(job['id'],observation['index'],observation['phase'],len(rows),count-before_count,Jsonb([x['note_id'] for x in rows]),job['range_start'],job['range_end']))
    current=c.execute('SELECT cursor FROM collection_jobs WHERE id=%s FOR UPDATE',(job['id'],)).fetchone()['cursor'] or {}
    current.update({'scroll':observation['index'],'last_batch_new':count-before_count,'sort':selected_sort,'coverage_complete':False})
    c.execute('UPDATE collection_jobs SET returned_count=returned_count+%s,unique_count=%s,cursor=%s WHERE id=%s',(len(rows),count,Jsonb(current),job['id']))
  from search_traversal import traverse
  outcome=traverse(page,SEARCH_JS,persist_batch,resume_scroll,page_budget)
  with s.db() as c:
   last_count=c.execute('SELECT count(*) n FROM discovery_records WHERE job_id=%s',(job['id'],)).fetchone()['n']
  checkpoint(job['id'],end_reason=outcome['reason'],actual_batches=outcome['batches'],coverage_complete=False)
  with s.db() as c:
   c.execute("UPDATE collection_jobs SET status='partial',coverage_status='search_index_partial',finished_at=now(),last_success=now(),blocked_reason='Bounded visible-page scan; month filtering and total history unknown' WHERE id=%s",(job['id'],))
  if job['kind']=='account':
   with s.db() as c:c.execute("UPDATE source_accounts SET historical_coverage='partial_visible_list_total_unknown' WHERE id=%s",(job['target'],))
  log(job['id'],'partial',str(last_count)+' unique visible note links; detail tasks persisted; historical total unknown')
  # Budget-limited history continuation replays normal scrolling to the saved position.
  if outcome['reason']=='BATCH_BUDGET_REACHED' and last_count>0 and outcome['next_scroll']<29:
   with s.db() as c:
    key='scroll:'+hashlib.sha256((job['target']+str(job['range_start'])+str(outcome['next_scroll']+1)).encode()).hexdigest()
    c.execute("INSERT INTO collection_jobs(id,scope_id,kind,target,range_start,range_end,cursor,task_key) VALUES(%s,'scope-20250101-v1',%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",(uuid.uuid4(),job['kind'],job['target'],job['range_start'],job['range_end'],Jsonb({'resume_scroll':outcome['next_scroll']+1,'continuation_of':str(job['id'])}),key))
 except BrowserBlocked:
  page.ws.close();page=None
  raise
 finally:
  if page:page.close()

if __name__=='__main__':print(json.dumps(probe(),ensure_ascii=False))

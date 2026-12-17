"""Source-backed presentation records; no identity inference or external verification."""
import hashlib,json,uuid,re
import pg_store as s
from ama_profiles import extract
from daily_leads import classify

def migrate():
 with s.db() as c:
  c.execute('''CREATE TABLE IF NOT EXISTS workbench_documents(note_id text PRIMARY KEY REFERENCES raw_notes,content_hash text NOT NULL,data jsonb NOT NULL,updated_at timestamptz DEFAULT now());
  CREATE TABLE IF NOT EXISTS workbench_clicks(id uuid PRIMARY KEY,day date NOT NULL,clicked_at timestamptz DEFAULT now(),baseline jsonb NOT NULL,action text NOT NULL);''')

def document(c,n):
 p=n['payload'];profile=c.execute('select structured from ama_profile_documents where note_id=%s',(n['note_id'],)).fetchone()
 sectors=c.execute('select name,primary_sector,status,data from startup_sector_assignments where note_id=%s and is_current order by name',(n['note_id'],)).fetchall()
 digest=hashlib.sha256(json.dumps(['v3',n['body'],p.get('title'),profile,sectors],sort_keys=True,default=str,ensure_ascii=False).encode()).hexdigest()
 old=c.execute('select data,content_hash from workbench_documents where note_id=%s',(n['note_id'],)).fetchone()
 if old and old['content_hash']==digest and 'fields_context' in old['data']:return old['data']
 bio=profile['structured'] if profile else extract(p.get('title'),n['body'] or '',p.get('author_id'),p.get('author_nickname'),n['original_url'])
 fields=bio.get('fields') or {}
 x=classify(p.get('title') or '',n['body'] or '',p.get('author_nickname') or '',n['note_id'],n['original_url'])
 out={'name':bio.get('name'),'public_handle':bio.get('public_handle') or p.get('author_nickname'),'profile_url':bio.get('profile_url'),'affiliations':fields.get('affiliations',[]),'career':fields.get('career',[]),'education':fields.get('education',[]),'projects':fields.get('projects',[]) or x['fields'].get('技术产品',[]),'topics':fields.get('topics',[]) or x['fields'].get('技术方向',[]),'funding':x['fields'].get('融资',[]),'links':fields.get('links',[]),'basis':'CURATED_SOURCE_PROFILE' if profile else 'SOURCE_TEXT_EXCERPTS','identity_status':'SOURCE_STATEMENT_ONLY','gaps':bio.get('gaps',[])}
 out['fields_context']='本人／团队自述' if bio.get('document_type') in ('SELF_INTRODUCTION','TEAM_INTRODUCTION') else '整篇原文提及；未认定属于作者或同一个人'
 out['primary_sectors']=[{'name':x['name'],'primary_sector':x['primary_sector'],'status':x['status'],'reason':x['data'].get('reason')} for x in sectors]
 out['document_type']=bio.get('document_type')
 out['name_evidence']=bio.get('name_evidence')
 if bio.get('document_type') in ('SELF_INTRODUCTION','TEAM_INTRODUCTION'):
  for match in re.finditer(r'[^\n。！？]+',n['body'] or ''):
   line=match.group()
   if line.lstrip().startswith('#'):continue
   if re.search(r'博士|硕士|本科|毕业|就读|Ph\.?\s?D\.?|Master|Bachelor',line,re.I) and not re.search(r'招聘|招募|寻找|\?|？',line):
    out['education'].append({'text':line,'start':match.start(),'end':match.end(),'type':'NOTE_TEXT','source_note_id':n['note_id']})
 if bio.get('document_type') not in ('SELF_INTRODUCTION','TEAM_INTRODUCTION'):
  out['mentioned_name']=out['name'];out['name']=None
  for field in ('affiliations','career','education'):
   out[field]=[e for e in out[field] if not any(q in (e.get('text') or '') for q in ('？','?'))]
 c.execute('insert into workbench_documents(note_id,content_hash,data) values(%s,%s,%s) on conflict(note_id) do update set content_hash=excluded.content_hash,data=excluded.data,updated_at=now()',(n['note_id'],digest,s.Jsonb(out)))
 return out

def counts(c,day):
 return c.execute("select count(*) discovered,count(*) filter(where d.was_new) new_notes,count(*) filter(where coalesce(n.body,'')<>'') bodies from daily_lead_notes d join raw_notes n using(note_id) where d.day=%s",(day,)).fetchone()

def click():
 from daily_leads import create
 day=create()
 with s.db() as c:
  run=c.execute('select status,error from daily_lead_runs where day=%s',(day,)).fetchone()
  if run['status']=='processing_failed' and 'SECTOR_MODEL' in (run.get('error') or ''):
   import sys
   sys.path.insert(0,str(s.ROOT.parent))
   from chatgpt_auth import SESSION
   if SESSION.status().get('ready'):
    c.execute("update daily_lead_tasks set status='queued',attempts=greatest(attempts-1,0),error=null,finished_at=null,lease_until=null where day=%s and status='failed' and error like '%%SECTOR_MODEL%%'",(day,))
    c.execute("update daily_lead_runs set status='queued',error=null where day=%s",(day,));run['status']='queued'
  baseline=counts(c,day);rid=uuid.uuid4()
  action='attached_running' if run['status'] in ('queued','running') else 'needs_verification' if run['status']=='blocked' else 'daily_budget_finished'
  c.execute('insert into workbench_clicks(id,day,baseline,action) values(%s,%s,%s,%s)',(rid,day,s.Jsonb(baseline),action))
  result={'click_id':str(rid),'day':day,'action':action,'status':run['status'],'baseline':baseline}
 from browser_reconnect import schedule
 result['browser_recovery']=schedule(day)
 return result

def click_status(rid):
 with s.db() as c:
  row=c.execute('select * from workbench_clicks where id=%s',(uuid.UUID(rid),)).fetchone()
  if not row:return None
  current=counts(c,row['day']);run=c.execute('select status,error from daily_lead_runs where day=%s',(row['day'],)).fetchone()
  return {'click_id':str(row['id']),'clicked_at':row['clicked_at'],'day':row['day'],'action':row['action'],'run':run,'since_click':{k:max(0,current[k]-row['baseline'][k]) for k in current},'daily_total':current}

if __name__=='__main__':
 migrate();total=0
 with s.db() as c:ids=c.execute("select note_id from raw_notes where coalesce(body,'')<>''").fetchall()
 for row in ids:
  with s.db() as c:document(c,c.execute('select * from raw_notes where note_id=%s',(row['note_id'],)).fetchone());total+=1
 print(json.dumps({'structured_source_documents':total}))

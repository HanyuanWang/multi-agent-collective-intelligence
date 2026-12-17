"""Evidence-backed AMA biography fields; source statements, never verified identity."""
import re,json,hashlib,uuid,time,threading,sys
sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__)))
import pg_store as s
from fastapi import APIRouter
router=APIRouter(prefix='/api/ama/profiles')
VERSION='explicit-bio-v1'
AMA=re.compile(r'(?<![a-z])ama(?![a-z])|ask\s*me\s*anything|有问必答|问我任何问题',re.I)
ROLE=re.compile(r'联合创始人|创始人|联创|CEO|CTO|合伙人|负责人|投资人|投资经理|研究员|工程师|教授|博士|学生',re.I)
DDL="""
CREATE TABLE IF NOT EXISTS ama_profile_documents(note_id text PRIMARY KEY REFERENCES raw_notes,profile_key text,document_type text,content_hash text,structured jsonb,collected_at timestamptz,structured_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS ama_profile_revisions(id bigserial PRIMARY KEY,note_id text,old_value jsonb,new_value jsonb,changed_at timestamptz DEFAULT now());
"""

def extract(title,body,author_id,handle,url):
 text=body or '';intro=re.search(r'(?:大家好[！!，,\s]*)?(?:我是|我叫|I[’\x27]m|I am)\s*([^\n，,。！!；;]{1,65})',text[:300],re.I)
 indirect=bool(re.search(r'整理.{0,8}问答|从中整理|转载|分享.{0,10}AMA|盘点|汇总',text[:220]))
 team=bool(re.search(r'我们是|我们团队',text[:180]))
 relevant=bool(AMA.search((title or '')+'\n'+text))
 kind='SELF_INTRODUCTION' if relevant and intro and not indirect else 'TEAM_INTRODUCTION' if relevant and team and not indirect else 'AMA_REFERENCE' if relevant else 'OTHER_MATERIAL'
 context_flags=[]
 if re.search(r"(?im)^\s*don['’]?t\s+ask\s+me\s+anything[.!。！\s]*$",text):
  context_flags.append('EXPLICIT_AMA_DECLINED')
 if intro:
  introduced=intro.group(1).strip()
  character=re.search(r'《([^》]+)》的主角',text)
  if (character and len(introduced)<=24 and introduced in character.group(1)) or re.search(r'我是.{0,20}(?:虚构角色|虚拟人物|虚拟主播)',text[:100]):
   context_flags.append('FICTIONAL_OR_VIRTUAL_SELF_PRESENTATION')
 if context_flags:kind='AMA_REFERENCE' if relevant else 'OTHER_MATERIAL'
 name=None;name_ev=None
 if kind=='SELF_INTRODUCTION':
  segment=intro.group(1).strip();roles=list(ROLE.finditer(segment))
  if roles and roles[-1].end()<len(segment):segment=segment[roles[-1].end():].strip(' ：:～~')
  elif roles:segment=''
  if re.fullmatch(r'(?:[\u4e00-\u9fff]{2,5}|[A-Za-z][A-Za-z. _-]{0,23}|[\u4e00-\u9fff]{2,4}[A-Za-z]{2,12})',segment) and not re.search(r'一名|一个|目前|现在|来自|公司|团队|科技|大学|学院|领域|方向|创业者|正在|兼|产品|用户|普通|资深|的$|做|学体育',segment):
   name=segment;start=text.find(segment,intro.start());name_ev={'text':segment,'start':start,'end':start+len(segment),'type':'NOTE_TEXT'}
 fields={k:[] for k in ('affiliations','career','education','projects','topics','links')}
 if kind in ('SELF_INTRODUCTION','TEAM_INTRODUCTION'):
  for m in re.finditer(r'[^\n。！？]+',text):
   sentence=m.group().strip()
   if not sentence or sentence.startswith(('#','标签')):continue
   if re.search(r'指导.{0,10}学生|欢迎.{0,60}(留言|交流)|招聘|寻找|招募',sentence) and m.start()>180:continue
   ev={'text':sentence,'start':m.start()+len(m.group())-len(m.group().lstrip()),'end':m.end(),'type':'NOTE_TEXT','source_label':'SELF_DISCLOSED','verification_status':'NOT_REQUESTED'}
   if ROLE.search(sentence) and re.search(r'公司|科技|智能|大学|学院|研究所|基金|资本|团队|创始人|联创|CEO|CTO|合伙人|负责人',sentence,re.I):fields['affiliations'].append(ev)
   if re.search(r'曾任|曾在|之前|此前|先后|离职|辞职|辍学|工作了|从事.{0,15}工作|我的履历|从业\d+年',sentence):fields['career'].append(ev)
   if re.search(r'本科|硕士|博士|毕业|就读|读博|本硕|本博|师从',sentence) and not re.search(r'指导.{0,10}学生|招聘|欢迎|寻找|招募',sentence):fields['education'].append(ev)
   if re.search(r'创办|正在做|在做|开发|产品|开源|发布|建设|成立',sentence):fields['projects'].append(ev)
   if re.search(r'关注|研究|专注|深耕|探索|技术方向',sentence):fields['topics'].append(ev)
 for m in re.finditer(r'https?://[^\s<>\u4e00-\u9fff]+',text):fields['links'].append({'url':m.group().rstrip('。，,.；;)）'),'start':m.start(),'end':m.end(),'type':'NOTE_TEXT'})
 fields={k:v[:12] for k,v in fields.items()}
 return {'document_type':kind,'name':name,'name_evidence':name_ev,'public_handle':handle,'author_id':author_id,'profile_url':'https://www.xiaohongshu.com/user/profile/'+author_id if author_id else None,'original_url':url,'fields':fields,**({'context_flags':context_flags} if context_flags else {}),'identity_status':'SOURCE_STATEMENT_ONLY','verification_status':'NOT_REQUESTED','gaps':[x for x,missing in [('姓名未明确披露',not name),('单位职位未明确披露',not fields['affiliations']),('履历未明确披露',not fields['career']),('教育经历未明确披露',not fields['education'])] if missing]}

def prioritize_profile_account(c,n,structured):
 from ama_relevance_schedule import AI
 author=structured.get('author_id')
 if not author or structured['document_type'] not in ('SELF_INTRODUCTION','TEAM_INTRODUCTION'):return
 if not AI.search((n['payload'].get('title') or '')+'\n'+(n['body'] or '')):return
 if not structured['fields']['affiliations'] and not structured['fields']['projects']:return
 rows=c.execute("select t.id,t.priority from ama_tasks t join ama_runs r on r.id=t.run_id where r.status='running' and t.kind='account' and t.target=%s and t.status='queued' and t.priority<85 for update of t",(author,)).fetchall()
 for row in rows:
  basis={'source_notes':[n['note_id']],'reason':'AI_AMA_SELF_OR_TEAM_DISCLOSURE_WITH_BACKGROUND','independent_identity_verified':False,'previous_priority':row['priority']}
  c.execute("update ama_tasks set priority=85,cursor=cursor||%s where id=%s",(s.Jsonb({'profile_priority_evidence':basis}),row['id']))
  c.execute("insert into ama_steps(task_id,status,metrics) values(%s,'priority_updated',%s)",(row['id'],s.Jsonb({'reason':'profile_admission','source_note':n['note_id'],'previous_priority':row['priority'],'new_priority':85})))


def persist(c,n):
 import ama_quality
 if not ama_quality.admit(c,n):return False
 p=n['payload'];structured=extract(p.get('title'),n['body'],p.get('author_id'),p.get('author_nickname'),n['original_url'])
 curated=c.execute('select data from ama_curated_bios where note_id=%s',(n['note_id'],)).fetchone()
 if curated:structured.update(curated['data'])
 prioritize_profile_account(c,n,structured)
 structured['image_evidence']=n.get('image_content') or []
 structured['image_bio_candidates']=[dict(x,source_label='IMAGE_EXTRACTED',verification_status='NOT_REQUESTED',attribution='图片提及，尚未确认属于作者本人') for x in structured['image_evidence'] if re.search(r'创始人|联合创始人|曾任|毕业|本科|硕士|博士|CEO|CTO',x.get('text') or '',re.I)][:30]
 key='author:'+str(p.get('author_id') or n['note_id'])+':'+str(structured['name'] or 'public-account')
 digest=hashlib.sha256(json.dumps([VERSION,n['body'],p.get('title'),structured],ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
 old=c.execute('select structured,content_hash from ama_profile_documents where note_id=%s',(n['note_id'],)).fetchone()
 if old and old['content_hash']==digest:return False
 c.execute('insert into ama_profile_revisions(note_id,old_value,new_value) values(%s,%s,%s)',(n['note_id'],s.Jsonb(old['structured']) if old else None,s.Jsonb(structured)))
 c.execute('insert into ama_profile_documents(note_id,profile_key,document_type,content_hash,structured,collected_at) values(%s,%s,%s,%s,%s,%s) on conflict(note_id) do update set profile_key=excluded.profile_key,document_type=excluded.document_type,content_hash=excluded.content_hash,structured=excluded.structured,structured_at=now()', (n['note_id'],key,structured['document_type'],digest,s.Jsonb(structured),n['collected_at']))
 return True

def backfill():
 total=0
 with s.db() as c:
  c.execute(DDL)
  rows=c.execute('select n.*,m.image_content from ama_materials m join raw_notes n using(note_id) order by m.admitted_at,n.note_id').fetchall()
 for start in range(0,len(rows),20):
  with s.db() as c:
   for n in rows[start:start+20]:total+=persist(c,n)
 return total

@router.get('')
def listing(offset:int=0,kind:str='SELF_INTRODUCTION',q:str=''):
 with s.db() as c:
  counts=c.execute('select document_type,count(*) documents,count(distinct profile_key) profiles from ama_profile_documents group by document_type').fetchall()
  rows=c.execute("select profile_key,min(structured->>'name') name,min(structured->>'public_handle') public_handle,jsonb_agg(jsonb_build_object('note_id',note_id,'data',structured-'image_evidence','collected_at',collected_at,'structured_at',structured_at) order by collected_at desc) sources from ama_profile_documents where document_type=%s and structured::text ilike %s group by profile_key order by max(structured_at) desc,profile_key limit 20 offset %s",(kind,'%'+q+'%',max(0,offset))).fetchall()
 return {'counts':counts,'profiles':rows,'identity_merge':'same public author ID and same explicitly disclosed name only'}


@router.get('/{note_id}/answers')
def answers(note_id:str,offset:int=0):
 with s.db() as c:
  count=c.execute("select count(*) n from ama_comments where note_id=%s and is_note_author",(note_id,)).fetchone()['n']
  rows=c.execute("""select a.comment_key,a.platform_comment_id,a.author_id,a.author_name,a.content,a.date_display,a.source_url,a.observed_at,a.metadata,
   r.content thread_root_text,r.author_name thread_root_author,r.platform_comment_id thread_root_id
   from ama_comments a left join lateral (select r.* from ama_comments r where r.note_id=a.note_id and r.platform_comment_id=a.metadata->>'thread_root_id' and a.metadata->>'thread_status'='ROOT_OBSERVED' and r.comment_key<>a.comment_key order by r.observed_at,r.comment_key limit 1) r on true
   where a.note_id=%s and a.is_note_author order by a.observed_at,a.comment_key limit 50 offset %s""",(note_id,max(0,offset))).fetchall()
 return {'note_id':note_id,'total':count,'items':rows,'offset':max(0,offset),'context_status':'Thread root is discussion context, not a confirmed direct reply target','verification_status':'NOT_REQUESTED'}


def install(app):
 with s.db() as c:c.execute(DDL)
 app.include_router(router)

if __name__=='__main__':print(json.dumps({'structured_documents':backfill()}))

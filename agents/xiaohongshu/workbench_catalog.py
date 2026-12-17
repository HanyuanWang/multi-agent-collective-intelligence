"""Paginated, source-based facets over the entire existing note library."""
import pg_store as store
from fastapi import APIRouter, HTTPException
router=APIRouter(prefix='/api/workbench')
@router.get('/accounts')
def accounts(q:str='',watch:str='featured',offset:int=0):
 if watch not in ('featured','all','on','off'):raise HTTPException(400,'Invalid watch filter')
 where="where profile_url is not null and (coalesce(nickname,'') ilike %s or id ilike %s)"
 params=['%'+q+'%']*2
 if watch=='featured':
  from daily_leads import sources
  where+=' and id = ANY(%s)';params.append([row['id'] for row in sources()[:60]])
 elif watch!='all':where+=' and daily_watch='+('true' if watch=='on' else 'false')
 with store.db() as c:
  counts=c.execute("select count(*) total,count(*) filter(where daily_watch) watching from source_accounts where profile_url is not null").fetchone()
  total=c.execute('select count(*) n from source_accounts '+where,params).fetchone()['n']
  rows=c.execute('select id,nickname,profile_url,identity_status,enabled,daily_watch,research_score,selection_reason,daily_last_success,daily_new_notes from source_accounts '+where+' order by daily_watch desc,research_score desc nulls last,id limit 50 offset %s',params+[max(0,offset)]).fetchall()
 return {'items':rows,'total':total,'counts':counts}
from workbench_structured import document,click,click_status
@router.post('/collect')
def start_collection():return click()
@router.get('/clicks/{click_id}')
def collection_progress(click_id:str):
 try:result=click_status(click_id)
 except ValueError:raise HTTPException(400,'Invalid click ID')
 if not result:raise HTTPException(404,'Click not found')
 return result
TAGS={'AMA':r'(?i)ask\s*me\s*anything|\mAMA\M|有问必答','清北创业':r'(清华|北大|北京大学).*(创业|创始|联合创办)|(创业|创始|联合创办).*(清华|北大|北京大学)','天使轮':r'天使轮|天使融资|angel round','种子轮':r'种子轮|seed round','Pre-A':r'pre[- ]?a','机构投资':r'领投|跟投|投资机构','创始团队':r'创始人|联合创始|创始团队','产品发布':r'发布|上线|公测|demo','招聘组队':r'招聘|招募|合伙人|创始工程师','具身智能':r'具身|机器人|灵巧手','AI Agent':r'agent|智能体','AI for Science':r'ai4s|ai for science|科学智能|AI制药'}
BASE="""with catalog as (select n.note_id,n.original_url,n.published_at,n.collected_at,n.payload->>'title' title,n.payload->>'author_nickname' author,coalesce(n.body,'') body,exists(select 1 from ama_materials m where m.note_id=n.note_id) ama_admitted,coalesce(n.payload->>'title','')||E'\\n'||coalesce(n.body,'') txt from raw_notes n) """
@router.get('/library')
def library(q:str='',tag:str='',offset:int=0,limit:int=30,scope:str='body',period:str='all'):
 if tag and tag not in TAGS:raise HTTPException(400,'Unknown tag')
 if scope not in ('body','all','ama'):raise HTTPException(400,'Unknown scope')
 limit=max(1,min(limit,100));offset=max(0,offset)
 clauses=[];params=[]
 if period=='published_today':clauses.append("(published_at at time zone 'Asia/Shanghai')::date=(now() at time zone 'Asia/Shanghai')::date")
 elif period=='collected_today':clauses.append("(collected_at at time zone 'Asia/Shanghai')::date=(now() at time zone 'Asia/Shanghai')::date")
 elif period!='all':raise HTTPException(400,'Unknown period')
 if scope=='body':clauses.append("body<>''")
 if scope=='ama':clauses.append('ama_admitted')
 if q:clauses.append('(txt ilike %s or author ilike %s)');params+=['%'+q+'%']*2
 if tag=='AMA':clauses.append('ama_admitted')
 elif tag:clauses.append('txt ~* %s');params.append(TAGS[tag])
 where=' where '+' and '.join(clauses) if clauses else ''
 with store.db() as c:
  total=c.execute(BASE+'select count(*) n from catalog'+where,params).fetchone()['n']
  rows=c.execute(BASE+"select note_id,title,author,original_url,published_at,collected_at,body<>'' content_available,ama_admitted,left(body,220) excerpt from catalog"+where+' order by collected_at desc,note_id limit %s offset %s',params+[limit,offset]).fetchall()
  facets=[]
  for row in rows:
   raw=c.execute('select * from raw_notes where note_id=%s',(row['note_id'],)).fetchone()
   row['structured']=document(c,raw)
  for label,pattern in TAGS.items():
   count=c.execute(BASE+'select count(*) n from catalog where ama_admitted').fetchone()['n'] if label=='AMA' else c.execute(BASE+"select count(*) n from catalog where txt ~* %s and body<>''",(pattern,)).fetchone()['n']
   facets.append({'label':label,'count':count})
 return {'items':rows,'total':total,'offset':offset,'limit':limit,'facets':facets,'tag_basis':'原文主题匹配，不代表人物身份、投资关系或融资事实已核验。清北创业为同篇共现线索。'}

@router.get('/notes/{note_id}')
def note(note_id:str):
 with store.db() as c:
  n=c.execute('select note_id,body,original_url,published_at,collected_at,payload from raw_notes where note_id=%s',(note_id,)).fetchone()
  if not n:raise HTTPException(404,'Note not found')
  n['structured']=document(c,n)
  n['images']=c.execute("select i.image_id,i.image_index,i.extraction_status,string_agg(e.evidence_text,E'\\n' order by e.reading_order) ocr from image_assets i left join image_evidence e on e.image_id=i.image_id and e.evidence_type='IMAGE_OCR' where i.note_id=%s group by i.image_id order by i.image_index",(note_id,)).fetchall()
  return n


@router.get('/browser/connection')
def browser_connection():
 from browser_reconnect import connection_state
 return connection_state()

@router.post('/browser/connect')
def browser_connect():
 from browser_reconnect import schedule
 with store.db() as c:day=c.execute("select (now() at time zone 'Asia/Shanghai')::date d").fetchone()['d']
 return schedule(str(day),manual=True)


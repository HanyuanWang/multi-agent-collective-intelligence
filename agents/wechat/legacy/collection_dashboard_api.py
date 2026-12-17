"""Presentation endpoints only; uses the existing collection queue unchanged."""
import json
from pathlib import Path
from fastapi import HTTPException
from pydantic import BaseModel,Field
import wi_db as db
from wi_collection_ui import router
from wi_alphapai import metadata,stable

def category(a):
 if a.get('integrity_status') in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL') and a.get('body_chars',0)>0:return 'full'
 if a.get('integrity_status')=='ACCESS_RESTRICTED':return 'restricted'
 if a.get('completeness')=='UNVERIFIED_PROVIDER_BODY':return 'unconfirmed'
 if a.get('integrity_status')=='PARTIAL_CONTENT':return 'partial'
 return 'missing'

def article_rows(ids=None):
 where='a.id=ANY(%s)' if ids is not None else "a.id IN (SELECT jsonb_array_elements_text(COALESCE(result->'article_ids','[]'::jsonb)) FROM ui_collection_runs)"
 return db.rows("""SELECT a.id,a.title,a.publisher,a.published_at,a.collected_at,a.url,a.integrity_status,
 length(COALESCE(a.document->>'markdown','')) body_chars,
 a.document->'metadata'->>'completeness' completeness,
 a.document->'metadata'->>'content_source' content_source,
 a.document->'metadata'->>'collection_run' collection_run
 FROM articles a WHERE """+where+" ORDER BY a.collected_at DESC"+('' if ids is not None else ' LIMIT 500'),(ids,) if ids is not None else ())

@router.get('/dashboard')
def dashboard():
 accounts=db.rows("""WITH counts AS (SELECT publisher,count(*) n FROM articles WHERE duplicate_of IS NULL GROUP BY publisher)
 SELECT w.whitelist_id,w.account_name,w.matched_name,w.priority,w.identity_status,w.enabled,
 w.identity_evidence->>'reason' identity_reason,
 (SELECT max(r.updated_at) FROM ui_collection_runs r WHERE r.status='COMPLETED'
 AND r.payload->'account_ids' ? w.whitelist_id) last_success_at,
 COALESCE(cnt.n,0) article_count
 FROM alpha_whitelist_accounts w LEFT JOIN counts cnt ON w.identity_status='MATCHED' AND cnt.publisher=w.matched_name
 WHERE w.identity_status!='USER_REMOVED' ORDER BY w.stage,w.account_name""")
 articles=article_rows()
 for a in articles:a['body_category']=category(a)
 errors=db.rows("SELECT id,status,error,updated_at,payload->>'keyword' keyword FROM ui_collection_runs WHERE status IN ('FAILED','AUTH_REQUIRED','RATE_LIMITED','QUOTA_EXHAUSTED') ORDER BY updated_at DESC LIMIT 20")
 return {'accounts':accounts,'articles':articles,'errors':errors,'article_limit':500,'count_basis':'累计数按已确认公众号名称统计去重主记录；未确认归属不计入。最近成功时间为本页账号任务成功结束时间。最近文章为本页历史任务命中的数据库记录。'}

class EnableRequest(BaseModel):
 account_ids:list[str]=Field(min_length=1,max_length=100)
 enabled:bool

@router.post('/accounts/enabled')
def set_enabled(r:EnableRequest):
 ids=list(dict.fromkeys(r.account_ids))
 with db.connection() as c:
  rows=c.execute('SELECT whitelist_id,identity_status,enabled FROM alpha_whitelist_accounts WHERE whitelist_id=ANY(%s) FOR UPDATE',(ids,)).fetchall()
  if len(rows)!=len(ids) or any(x['identity_status']=='USER_REMOVED' for x in rows):raise HTTPException(422,'包含已移除或不存在的来源')
  if r.enabled and any(x['identity_status']!='MATCHED' for x in rows):raise HTTPException(422,'只有已确认身份的公众号可以启用；请调整选择')
  c.execute('UPDATE alpha_whitelist_accounts SET enabled=%s WHERE whitelist_id=ANY(%s)',(r.enabled,ids))
 db.log('采集页面批量调整来源启用状态',details={'before':rows,'enabled':r.enabled})
 return {'updated':len(ids),'enabled':r.enabled}

@router.get('/runs/{rid}/view')
def run_view(rid:str):
 r=db.one('SELECT * FROM ui_collection_runs WHERE id=%s',(rid,))
 if not r:raise HTTPException(404,'任务不存在')
 v=r['result'] or {};ids=list(dict.fromkeys(v.get('article_ids',[])))
 articles=article_rows(ids) if ids else []
 for a in articles:a['body_category']=category(a)
 byid={a['id']:a for a in articles};hits={stable(h['url']):h for h in v.get('hits',[]) if h.get('url')}
 folder=db.ROOT/'deliveries'/'ui-collection'/rid
 batches=[]
 if folder.is_dir():
  files=sorted(folder.glob('[0-9]*-[0-9]*.json'),key=lambda p:tuple(int(n) for n in p.stem.split('-')))
  for path in files[:100]:
   if path.stat().st_size>3000000:continue
   try:
    items,counts=metadata(json.loads(path.read_text('utf-8'))['text'])
    seen=set();saved=[]
    for item in items:
     h=hits.get(stable(item['original_url']))
     if h and h['id'] not in seen and h['id'] in byid:seen.add(h['id']);saved.append(byid[h['id']])
    ai,page=map(int,path.stem.split('-'))
    done=r['checkpoint'].get('account',0)>ai or (r['checkpoint'].get('account',0)==ai and r['checkpoint'].get('page',1)>page) or r['status']=='COMPLETED'
    batches.append({'id':path.stem,'page':page,'account':items[0]['account_name'] if items else '',
     'capacity':20,'planned':len(items),'links':sum(bool(x['original_url']) for x in items),'saved':len(saved),
     'full':sum(a['body_category']=='full' for a in saved),'partial':sum(a['body_category']=='partial' for a in saved),
     'unconfirmed':sum(a['body_category']=='unconfirmed' for a in saved),'restricted':sum(a['body_category']=='restricted' for a in saved),
     'processed':len(items) if done else min(len(items),r['checkpoint'].get('item',0)),
     'status':'已处理' if done else '处理中','yuanbao':'未执行（当前入口未调用）','provider_body':'附带文本已保存' if any(a['body_chars'] for a in saved) else '无新增正文证据'})
   except (ValueError,KeyError,OSError):continue
 return {'run':r,'articles':articles,'batches':batches,'batch_basis':'原有Alpha目录分页，每页至多20篇。只读展示现有响应和检查点；元宝环节未执行，不表示已补齐微信全文。',
 'stats':{'discovered':v.get('matched',v.get('new_articles',0)+v.get('existing_articles',0)),
 'full':sum(a['body_category']=='full' for a in articles),'new':v.get('new_articles',0),
 'exceptions':int(r['status'] in ('FAILED','AUTH_REQUIRED','RATE_LIMITED','QUOTA_EXHAUSTED'))+sum(a['body_category']=='restricted' for a in articles)}}

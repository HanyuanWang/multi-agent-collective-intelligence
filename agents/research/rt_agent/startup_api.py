"""Read-only company-centric research views with bounded queries."""
from fastapi import APIRouter,HTTPException,Query
from fastapi.responses import FileResponse
from typing import Literal
from . import store
from .startup_sectors import (PROFILE_LABELS,PROFILE_PARENTS,legacy_keys_for,legacy_keys_for_parent,
                              profile_parent,profile_sector)
router=APIRouter()
ADMITTED="EXISTS (SELECT 1 FROM confirmed_research_startup_relationships r WHERE r.company_id=s.company_id)"
PENDING='PRIMARY_SECTOR_PENDING'

def sector_fields(document):
 """给快照补一级/二级赛道字段；只做等价映射，映射不出的标为待分类。"""
 legacy=(document or {}).get('primary_sector')
 code=profile_sector(legacy)
 if not code:
  return {'sector_l1':PENDING,'sector_l1_label':'待分类','sector_l2':PENDING,
          'sector_l2_label':'待分类','sector_display':'待分类'}
 parent=profile_parent(code)
 return {'sector_l1':parent,'sector_l1_label':PROFILE_PARENTS.get(parent,'待分类'),
         'sector_l2':code,'sector_l2_label':PROFILE_LABELS[code],
         'sector_display':PROFILE_LABELS[code]}
def attach_evidence(c,rows):
 ids=list({eid for r in rows for eid in r.get('evidence_ids',[])})
 evidence=c.execute('SELECT evidence_id,source_url,quote,checked_at,source_claim_type,locator FROM author_evidence WHERE evidence_id=ANY(%s::uuid[])',(ids,)).fetchall() if ids else []
 by={str(e['evidence_id']):e for e in evidence}
 for r in rows:r['evidence_items']=[by[str(eid)] for eid in r.get('evidence_ids',[]) if str(eid) in by]
 return rows

@router.get('/research-startups')
def page():return FileResponse(store.ROOT/'web/research-startups.html')

@router.get('/api/research-startups/summary')
def summary():
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='3s'")
  result=c.execute('''SELECT count(distinct company_id) confirmed_companies,
   count(distinct author_id) confirmed_founders FROM confirmed_research_startup_relationships''').fetchone()
  result.update(c.execute('''SELECT count(*) candidate_relationships,
   count(distinct author_id) candidate_people FROM scholar_company_relationships
   WHERE startup_status IN ('STARTUP_CANDIDATE','IDENTITY_UNCERTAIN')''').fetchone())
  result.update(c.execute('''SELECT count(*) FILTER(WHERE document->>'sector_status'='confirmed') classified_companies,
   count(*) FILTER(WHERE document->>'financing_status'='available') companies_with_financing
   FROM research_startup_snapshots s WHERE '''+ADMITTED).fetchone())
  result.update(c.execute('''SELECT count(distinct o.company_id) direct_transfer_companies
   FROM company_research_outputs o WHERE relationship_type='DIRECT_TECH_TRANSFER'
   AND verification_status='confirmed' AND EXISTS(SELECT 1 FROM confirmed_research_startup_relationships r WHERE r.company_id=o.company_id)''').fetchone())
  return result

@router.get('/api/research-startups/candidates')
def candidates(limit:int=Query(50,ge=1,le=100),offset:int=Query(0,ge=0)):
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='3s'")
  where=" WHERE r.startup_status IN ('STARTUP_CANDIDATE','IDENTITY_UNCERTAIN')"
  total=c.execute('SELECT count(*) n FROM scholar_company_relationships r'+where).fetchone()['n']
  rows=c.execute('''SELECT r.*,a.name author_name FROM scholar_company_relationships r
   JOIN author_profiles a USING(author_id)'''+where+' ORDER BY r.updated_at DESC,r.relationship_id LIMIT %s OFFSET %s',(limit,offset)).fetchall()
  return {'total':total,'items':rows}

@router.get('/api/research-startups/sector-options')
def sector_options():
 """一级/二级赛道选项及其已确认企业数，供前端联动下拉使用。"""
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='3s'")
  rows=c.execute('SELECT coalesce(document->>\'primary_sector\',\'\') sec,count(*) n FROM research_startup_snapshots s WHERE '+ADMITTED+' GROUP BY 1').fetchall()
 counts={}
 pending=0
 for row in rows:
  code=profile_sector(row['sec'])
  if code:counts[code]=counts.get(code,0)+row['n']
  else:pending+=row['n']
 groups=[]
 for parent,label in PROFILE_PARENTS.items():
  children=[{'code':code,'label':PROFILE_LABELS[code],'count':counts.get(code,0)}
            for code in PROFILE_LABELS if code[0]==parent]
  groups.append({'code':parent,'label':label,'count':sum(x['count'] for x in children),'children':children})
 return {'taxonomy_version':'YX-AI-1.0','groups':groups,
         'pending':{'code':PENDING,'label':'待分类','count':pending}}

@router.get('/api/research-startups')
def companies(q:str=Query('',max_length=120),sector:str='',sector_l1:str='',sector_l2:str='',institution:str='',founder:str='',year:str='',stage:str='',city:str='',output_type:str='',relation_type:str='',paper_id:str='',output_query:str=Query('',max_length=200),limit:int=Query(50,ge=1,le=100),offset:int=Query(0,ge=0)):
 clauses=[ADMITTED];args=[]
 for key,value in [('company_name',q),('institutions_text',institution),('founders_text',founder),('city',city)]:
  if value:
   clauses.append('s.document->>%s ILIKE %s');args.extend([key,'%'+value+'%'])
 for key,value in [('founded_year',year),('latest_financing_round',stage)]:
  if value:clauses.append('s.document->>%s=%s');args.extend([key,value])
 if sector:
  clauses.append('s.document->>%s=%s');args.extend(['primary_sector',sector])
 if sector_l2:
  # 已回填二级代码的走等值，未回填的历史数据走等价映射
  clauses.append("(s.document->>'primary_sector'=%s OR s.document->>'primary_sector'=ANY(%s::text[]))")
  args.extend([sector_l2,legacy_keys_for(sector_l2)])
 elif sector_l1:
  if sector_l1==PENDING:
   clauses.append("coalesce(s.document->>'primary_sector','') IN ('',%s,'other')")
   args.append(PENDING)
  else:
   clauses.append("(s.document->>'primary_sector' LIKE %s OR s.document->>'primary_sector'=ANY(%s::text[]))")
   args.extend([sector_l1+'%',legacy_keys_for_parent(sector_l1)])
 output_clauses=[]
 if output_query:
  output_clauses.append("(o.title ILIKE %s OR o.output_key=%s OR o.source_url=%s OR o.details->>'doi'=%s OR o.details->>'arxiv_id'=%s)")
  args.extend(['%'+output_query+'%']+[output_query]*4)
 for column,value in [('output_type',output_type),('relationship_type',relation_type),('paper_id',paper_id)]:
  if value:
   output_clauses.append('o.'+column+'=%s');args.append(value)
 if output_clauses:
  clauses.append('EXISTS(SELECT 1 FROM company_research_outputs o WHERE o.company_id=s.company_id AND '+' AND '.join(output_clauses)+')')
 where=' WHERE '+' AND '.join(clauses)
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='3s'")
  total=c.execute('SELECT count(*) n FROM research_startup_snapshots s'+where,args).fetchone()['n']
  rows=c.execute('SELECT s.company_id,s.document,s.updated_at FROM research_startup_snapshots s'+where+' ORDER BY s.document->>\'company_name\',s.company_id LIMIT %s OFFSET %s',args+[limit,offset]).fetchall()
  for row in rows:
   if isinstance(row.get('document'),dict):row['document'].update(sector_fields(row['document']))
  return {'total':total,'items':rows}

@router.get('/api/research-startups/review-items')
def review_items(kind:Literal['all','sector','transfer']='all',limit:int=Query(50,ge=1,le=100),offset:int=Query(0,ge=0)):
 query='''WITH review_items AS (
  SELECT 'sector'::text kind,s.company_id record_id,s.company_id,s.document->>'company_name' company_name,
   s.document->>'company_name' title,coalesce(s.document->'sector_evidence'->>'source_url',s.document->>'official_website') source_url,
   coalesce(nullif(s.document->'sector_evidence'->>'rationale',''),'企业产品或主营分类依据不足；不根据创始人研究方向猜测主赛道。')::text reason,'PRIMARY_SECTOR_PENDING'::text verification_status
   FROM research_startup_snapshots s WHERE (s.document->>'sector_status' IS DISTINCT FROM 'confirmed') AND '''+ADMITTED+'''
  UNION ALL
  SELECT 'transfer',o.association_id::text,o.company_id,s.document->>'company_name',o.title,o.source_url,
   '仅主题关联或转化证据待复核，不计入已确认企业技术来源。',o.verification_status
   FROM company_research_outputs o JOIN research_startup_snapshots s USING(company_id)
   WHERE (o.relationship_type='THEMATIC_RELATED' OR
    (o.relationship_type IN ('DIRECT_TECH_TRANSFER','COMPANY_REFERENCED') AND o.verification_status IN ('pending','needs_review','disputed'))) AND '''+ADMITTED+') '
 where='' if kind=='all' else ' WHERE kind=%s'
 args=[] if kind=='all' else [kind]
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='3s'")
  total=c.execute(query+'SELECT count(*) n FROM review_items'+where,args).fetchone()['n']
  rows=c.execute(query+'SELECT * FROM review_items'+where+' ORDER BY kind,company_name,record_id LIMIT %s OFFSET %s',args+[limit,offset]).fetchall()
 return {'total':total,'items':rows,'limit':limit,'offset':offset}

@router.get('/api/research-startups/{company_id}')
def detail(company_id:str):
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='3s'")
  row=c.execute('SELECT s.* FROM research_startup_snapshots s WHERE s.company_id=%s AND '+ADMITTED,(company_id,)).fetchone()
  if not row:raise HTTPException(404,'未找到已确认科研创业企业')
  row['founders']=c.execute('''SELECT r.*,a.name FROM confirmed_research_startup_relationships r
   JOIN author_profiles a USING(author_id) WHERE company_id=%s''',(company_id,)).fetchall()
  row['output_count']=c.execute('SELECT count(*) n FROM company_research_outputs WHERE company_id=%s',(company_id,)).fetchone()['n']
  row['outputs']=c.execute('SELECT * FROM company_research_outputs WHERE company_id=%s ORDER BY output_type,title LIMIT 50',(company_id,)).fetchall()
  attach_evidence(c,row['outputs'])
  row['technology']=c.execute('SELECT * FROM company_technology_profiles WHERE company_id=%s',(company_id,)).fetchone()
  row['registry_mappings']=c.execute('SELECT source_namespace,external_id,verification_status,identity_evidence FROM research_company_external_ids WHERE company_id=%s',(company_id,)).fetchall()
  mappings=c.execute("SELECT external_id FROM research_company_external_ids WHERE company_id=%s AND source_namespace='wechat_agent_business.companies' AND verification_status='confirmed'",(company_id,)).fetchall()
  from .startup_financing import read_financing
  financing=read_financing([m['external_id'] for m in mappings])
  row['document']['financing_status']=financing['status']
  row['document']['financing_events']=financing['events']
  row['document']['financing_checked_at']=financing.get('checked_at')
  row['document'].update(sector_fields(row['document']))
  return row

@router.get('/api/research-startups/{company_id}/outputs')
def outputs(company_id:str,limit:int=Query(50,ge=1,le=100),offset:int=Query(0,ge=0)):
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='3s'")
  if not c.execute('SELECT 1 FROM confirmed_research_startup_relationships WHERE company_id=%s LIMIT 1',(company_id,)).fetchone():
   raise HTTPException(404,'未找到已确认科研创业企业')
  total=c.execute('SELECT count(*) n FROM company_research_outputs WHERE company_id=%s',(company_id,)).fetchone()['n']
  rows=c.execute('SELECT * FROM company_research_outputs WHERE company_id=%s ORDER BY output_type,title,association_id LIMIT %s OFFSET %s',(company_id,limit,offset)).fetchall()
  return {'total':total,'items':attach_evidence(c,rows)}

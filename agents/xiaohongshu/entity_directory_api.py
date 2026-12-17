import uuid
import pg_store as s
from fastapi import APIRouter,HTTPException
from entity_classification_rules import SECTORS
from entity_topic_query import patterns,terms
router=APIRouter(prefix='/api/entities')

def products(c,cid):
 from entity_people_store import valid_evidence
 rows=c.execute("select m.name product_name,m.entity_type project_type,m.status identity_status,m.evidence,n.original_url from entity_named_mentions m join raw_notes n using(note_id) where m.company_id=%s and m.entity_type in ('PRODUCT','PROJECT') order by m.name,m.note_id",(cid,)).fetchall()
 return [r for r in rows if valid_evidence(c,r['evidence'],r['evidence']['note_id']) and (not r['evidence'].get('company_context') or valid_evidence(c,{**r['evidence'],**r['evidence']['company_context']},r['evidence']['note_id']))]
def funding(c,cid):
 return c.execute("""with recursive ids as (select id from companies where id=%s union all select c.id from companies c join ids on c.merged_into=ids.id)
 select i.round,i.amount_text,i.event_date,i.announcement_status,i.verification_status,i.evidence_id,e.note_id,e.quote,e.char_start,e.char_end,n.original_url
 from investment_events i left join evidence_records e on e.id=i.evidence_id left join raw_notes n on n.note_id=e.note_id
 where i.company_id in (select id from ids) and i.verification_status not in ('duplicate_candidate','excluded_nonventure') order by i.event_date desc nulls last,i.id""",(cid,)).fetchall()

def stage(rows):
 disclosed=[r for r in rows if r['round'] and r['quote'] and r['note_id']]
 if not disclosed:return {'label':'创业阶段待确认','basis':'缺少有原文证据的阶段披露'}
 dated=[r for r in disclosed if r['event_date']]
 if not dated:return {'label':'融资轮次线索：'+'、'.join(dict.fromkeys(r['round'] for r in disclosed)),'basis':'日期不足，不认定当前阶段'}
 return {'label':'最近披露轮次：'+dated[0]['round'],'basis':'来源披露，不等于融资独立核验','note_id':dated[0]['note_id'],'evidence_id':dated[0]['evidence_id']}
@router.get('/summary')
def summary():
 with s.db() as c:return {'sectors':SECTORS,'companies':c.execute('select x.primary_sector,count(*) n from entity_company_classifications x join companies c on c.id=x.company_id where c.merged_into is null group by x.primary_sector').fetchall(),'people':c.execute('select startup_status,count(*) n from entity_people where merged_into is null group by startup_status').fetchall()}

@router.get('/companies')
def companies(q:str='',sector:str='',offset:int=0):
 if sector and sector not in (*SECTORS,'PRIMARY_SECTOR_PENDING'):raise HTTPException(400,'Invalid sector')
 where="where c.merged_into is null and (c.name ilike ANY(%s) or x.data::text ilike ANY(%s) or exists(select 1 from entity_named_mentions m where m.company_id=c.id and (m.name ilike ANY(%s) or m.evidence->>'text' ilike ANY(%s))))";args=[patterns(q)]*4
 if sector:where+=' and x.primary_sector=%s';args.append(sector)
 with s.db() as c:
  total=c.execute('select count(*) n from entity_company_classifications x join companies c on c.id=x.company_id '+where,args).fetchone()['n']
  rows=c.execute('select x.company_id,c.name,x.primary_sector,x.technology_tags,x.data from entity_company_classifications x join companies c on c.id=x.company_id '+where+' order by c.name,x.company_id limit 30 offset %s',args+[max(0,offset)]).fetchall()
  for row in rows:
   row['products']=products(c,row['company_id'])
   row['funding']=funding(c,row['company_id']);row['stage']=stage(row['funding'])
 return {'total':total,'items':rows,'query_terms':terms(q)}

@router.get('/people')
def people(q:str='',status:str='',offset:int=0):
 if status and status not in ('FOUNDER_CONFIRMED','STARTUP_RELATED','NO_STARTUP_EVIDENCE','UNKNOWN'):raise HTTPException(400,'Invalid status')
 where='where merged_into is null and data::text ilike ANY(%s)';args=[patterns(q)]
 if status:where+=' and startup_status=%s';args.append(status)
 with s.db() as c:
  total=c.execute('select count(*) n from entity_people '+where,args).fetchone()['n']
  rows=c.execute('select * from entity_people '+where+' order by name nulls last,person_id limit 30 offset %s',args+[max(0,offset)]).fetchall()
  for row in rows:row['companies']=c.execute('select r.company_id,c.name,r.relation,r.evidence from entity_person_companies r join companies c on c.id=r.company_id where person_id=%s',(row['person_id'],)).fetchall()
 return {'total':total,'items':rows,'query_terms':terms(q)}

@router.get('/companies/{company_id}')
def company(company_id:str):
 try:cid=uuid.UUID(company_id)
 except ValueError:raise HTTPException(400,'Invalid company ID')
 with s.db() as c:
  row=c.execute('select x.*,c.name from entity_company_classifications x join companies c on c.id=x.company_id where company_id=%s',(cid,)).fetchone()
  if not row:raise HTTPException(404,'Company missing')
  row['people']=c.execute('select p.name,p.public_handle,p.startup_status,r.relation,r.note_id,r.evidence from entity_person_companies r join entity_people p using(person_id) where company_id=%s',(cid,)).fetchall()
  row['projects']=c.execute('select project_name,project_type,identity_status from venture_projects where company_id=%s and merged_into is null',(cid,)).fetchall()
  row['products']=products(c,cid)
  row['funding']=funding(c,cid);row['stage']=stage(row['funding'])
 return row

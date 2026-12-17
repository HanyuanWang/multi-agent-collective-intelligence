"""Investment project search and field-level evidence API; existing tables only."""
from datetime import date
from fastapi import APIRouter,HTTPException
import wi_db as db
from wechat_ai_taxonomy import LABELS
from wechat_profile_query import CURRENT_SECTOR
from wechat_profile_read import load_profiles
router=APIRouter(prefix='/api/investment')

def search_clause(q='',sector='',round_name='',investor='',start='',end='',scope='china',ai_scope='all',city='',founded_from=None,founded_to=None,lifecycle='private_or_unknown',entity_quality='clean'):
 for d in (start,end):
  if d:
   try:date.fromisoformat(d)
   except ValueError:raise ValueError('日期须为 YYYY-MM-DD')
 if start and end and start>end:raise ValueError('开始日期不能晚于结束日期')
 if scope not in ('china','pending','foreign','all'):raise ValueError('无效地域范围')
 conditions=["c.verification_status='SOURCE_REPORTED'"];params=[]
 if entity_quality not in ('clean','suspect','all'):raise ValueError('无效名称质量范围')
 if entity_quality=='clean':conditions.append("COALESCE(c.profile->>'entity_quality','')<>'SUSPECT'")
 elif entity_quality=='suspect':conditions.append("c.profile->>'entity_quality'='SUSPECT'")
 if lifecycle not in ('private_or_unknown','listed','all'):raise ValueError('无效上市状态范围')
 if lifecycle=='private_or_unknown':conditions.append("COALESCE(c.profile->>'company_lifecycle','UNKNOWN')!='LISTED_SOURCE_REPORTED'")
 elif lifecycle=='listed':conditions.append("c.profile->>'company_lifecycle'='LISTED_SOURCE_REPORTED'")
 if len(city)>100:raise ValueError('城市名称过长')
 if city:
  conditions.append("(c.profile->>'headquarters_city' ILIKE %s OR c.profile->>'registered_city' ILIKE %s)");params.extend(['%'+city+'%']*2)
 for year in (founded_from,founded_to):
  if year is not None and not 1800<=year<=date.today().year:raise ValueError('成立年份超出有效范围')
 if founded_from is not None and founded_to is not None and founded_from>founded_to:raise ValueError('成立年份范围倒置')
 year_expr="CASE WHEN c.profile->>'founded_at' ~ '^[0-9]{4}($|[-年])' THEN left(c.profile->>'founded_at',4)::int END"
 if founded_from is not None:conditions.append(year_expr+'>=%s');params.append(founded_from)
 if founded_to is not None:conditions.append(year_expr+'<=%s');params.append(founded_to)
 if ai_scope not in ('all','reported','pending'):raise ValueError('无效AI归属范围')
 if ai_scope!='all':
  conditions.append("COALESCE(c.profile->'ai_relevance'->>'status','PENDING')=%s");params.append('SOURCE_REPORTED' if ai_scope=='reported' else 'PENDING')
 if q:conditions.append('(c.standard_name ILIKE %s OR EXISTS(SELECT 1 FROM wechat_agent_business.company_aliases ca WHERE ca.company_id=c.company_id AND ca.alias ILIKE %s))');params.extend(['%'+q+'%']*2)
 if sector=='pending':conditions.append(CURRENT_SECTOR+' IS NULL')
 elif sector:conditions.append(CURRENT_SECTOR+'=%s');params.append(sector)
 if scope!='all':
  conditions.append("COALESCE(c.profile->>'geography_status','IDENTITY_PENDING')=%s")
  params.append({'china':'CHINA_REPORTED','foreign':'FOREIGN_REPORTED','pending':'IDENTITY_PENDING'}[scope])
 event=["e.company_id=c.company_id","e.verification_status='SOURCE_REPORTED'"]
 if round_name:event.append('e.round=%s');params.append(round_name)
 if start:event.append('left(e.announcement_date,10)>=%s');params.append(start)
 if end:event.append('left(e.announcement_date,10)<=%s');params.append(end)
 if investor:
  event.append('EXISTS(SELECT 1 FROM (SELECT * FROM wechat_agent_business.company_investors WHERE entity_status=$$NAMED_ENTITY$$) ci JOIN wechat_agent_business.investors i USING(investor_id) WHERE ci.event_id=e.event_id AND i.name ILIKE %s)');params.append('%'+investor+'%')
 conditions.append('EXISTS(SELECT 1 FROM wechat_agent_business.financing_events e WHERE '+' AND '.join(event)+')')
 return ' AND '.join(conditions),params

@router.get('/sectors')
def sectors():return [{'sector_id':key,'label':label} for key,label in LABELS.items()]

@router.get('/startup-leads')
def startup_leads(q:str='',publisher:str='',limit:int=20,offset:int=0):
 """Article-level C leads, not invented company identities or funding events."""
 if not 1<=limit<=100 or offset<0 or len(q)>200 or len(publisher)>100:raise HTTPException(422,'无效线索查询')
 conditions=["cl.content_hash=a.content_hash", "cl.category='C'",
  "(EXISTS(SELECT 1 FROM wechat_agent_business.article_memberships m WHERE m.article_id=a.id AND m.agent_id='investment') OR EXISTS(SELECT 1 FROM wechat_agent_business.batch_items b JOIN wechat_agent_business.collection_plans p USING(plan_id) WHERE b.article_id=a.id AND p.agent_id='investment'))",
  "jsonb_array_length(e.spans)>0"]
 params=[]
 if q:conditions.append("(a.title ILIKE %s OR e.spans::text ILIKE %s)");params.extend(['%'+q+'%']*2)
 if publisher:conditions.append('a.publisher=%s');params.append(publisher)
 base=''' FROM wechat_agent_business.article_financing_classifications cl JOIN articles a ON a.id=cl.article_id
 CROSS JOIN LATERAL (SELECT COALESCE(jsonb_agg(span),'[]'::jsonb) spans FROM jsonb_array_elements(cl.reasons) span
  WHERE span->>'category'='C' AND jsonb_typeof(span->'start')='number' AND jsonb_typeof(span->'end')='number'
   AND (span->>'start')::int>=0 AND (span->>'end')::int>(span->>'start')::int
   AND substring(a.document->>'markdown' FROM (span->>'start')::int+1 FOR GREATEST(0,(span->>'end')::int-(span->>'start')::int))=span->>'quote') e
 WHERE '''+' AND '.join(conditions)
 total=db.one('SELECT count(*) n'+base,tuple(params))['n']
 rows=db.rows('''SELECT a.id article_id,a.title,a.publisher,a.url,a.published_at,a.integrity_status,
  a.content_hash,cl.classified_at,cl.labels,cl.extraction_method,e.spans evidence,
  'IDENTITY_PENDING' company_identity_status,'NOT_ESTABLISHED' financing_status'''+base+
  ' ORDER BY a.published_at DESC NULLS LAST,a.id LIMIT %s OFFSET %s',tuple(params+[limit,offset]))
 return {'rows':rows,'total':total,'limit':limit,'offset':offset,
  'basis':'按唯一文章统计的C类AI创业线索；证据片段须匹配当前正文版本。公司身份与融资尚未确认，不计入融资企业或融资事件总数。'}

@router.get('/investment-relationships')
def investment_relationships(q:str='',investor:str='',limit:int=20,offset:int=0):
 if not 1<=limit<=100 or offset<0 or len(q)>200 or len(investor)>100:raise HTTPException(422,'无效投资关系查询')
 conditions=['r.content_hash=a.content_hash',"substring(a.document->>'markdown' FROM r.start_offset+1 FOR GREATEST(0,r.end_offset-r.start_offset))=r.evidence_text"]
 params=[]
 if q:conditions.append('(r.company_name ILIKE %s OR a.title ILIKE %s)');params.extend(['%'+q+'%']*2)
 if investor:conditions.append('(i.name ILIKE %s OR candidate.name ILIKE %s)');params.extend(['%'+investor+'%']*2)
 base=''' FROM wechat_agent_business.investment_relationship_evidence r JOIN articles a ON a.id=r.article_id
 LEFT JOIN wechat_agent_business.investors i ON i.investor_id=r.investor_id
 LEFT JOIN wechat_agent_business.investors candidate ON candidate.investor_id=r.candidate_investor_id
 WHERE '''+' AND '.join(conditions)
 total=db.one('SELECT count(*) n'+base,tuple(params))['n']
 rows=db.rows('''SELECT r.*,i.name investor_name,candidate.name candidate_investor_name,
 a.title,a.publisher,a.url,a.published_at,a.integrity_status'''+base+
 ' ORDER BY a.published_at DESC NULLS LAST,r.relationship_id LIMIT %s OFFSET %s',tuple(params+[limit,offset]))
 return {'rows':rows,'total':total,'limit':limit,'offset':offset,
  'basis':'按原文投资关系证据记录统计，不是融资次数。候选投资机构只表示文章发布来源，归属待核实时不认定为投资方；不推断金额、轮次或投资时间。'}

@router.get('/project-stats')
def project_stats():
 from datetime import datetime,timedelta
 from wechat_weekly_report import report,BJ
 today=datetime.now(BJ).date();monday=today-timedelta(days=today.weekday())
 weekly=report(monday.isoformat())
 counts=db.one(f'''SELECT count(*) company_candidates,
  count(*) FILTER(WHERE {CURRENT_SECTOR} IS NOT NULL) primary_sector_assigned,
  count(*) FILTER(WHERE profile->'ai_relevance'->>'status'='SOURCE_REPORTED') company_ai_evidence
  FROM wechat_agent_business.companies c WHERE c.verification_status='SOURCE_REPORTED'
  AND COALESCE(c.profile->>'company_lifecycle','UNKNOWN')!='LISTED_SOURCE_REPORTED'
  AND EXISTS(SELECT 1 FROM wechat_agent_business.financing_events e WHERE e.company_id=c.company_id AND e.verification_status='SOURCE_REPORTED')''')
 counts['yx_primary_sector_assigned']=db.one(f"SELECT count(*) n FROM wechat_agent_business.companies c WHERE c.verification_status='SOURCE_REPORTED' AND {CURRENT_SECTOR} IS NOT NULL")['n']
 counts['entity_name_suspect']=db.one("""SELECT count(*) n FROM wechat_agent_business.companies c
  WHERE c.verification_status='SOURCE_REPORTED' AND c.profile->>'entity_quality'='SUSPECT'""")['n']
 counts['ai_extracted_companies']=db.one("""SELECT count(*) n FROM wechat_agent_business.company_llm_profiles p
  WHERE p.profile->>'source_scope'='AI_ARTICLE_EXTRACT'""")['n']
 first=db.rows('''SELECT e.company_id,min(a.collected_at) first_collected FROM wechat_agent_business.financing_events e
  JOIN wechat_agent_business.companies c USING(company_id) JOIN wechat_agent_business.financing_evidence f USING(event_id)
  JOIN articles a ON a.id=f.article_id WHERE e.verification_status='SOURCE_REPORTED' AND c.verification_status='SOURCE_REPORTED'
  AND COALESCE(c.profile->>'company_lifecycle','UNKNOWN')!='LISTED_SOURCE_REPORTED' GROUP BY e.company_id''')
 counts['listed_companies_retained']=db.one("SELECT count(*) n FROM wechat_agent_business.companies WHERE verification_status='SOURCE_REPORTED' AND profile->>'company_lifecycle'='LISTED_SOURCE_REPORTED'")['n']
 counts['companies_first_evidence_this_week']=sum(monday<=r['first_collected'].astimezone(BJ).date()<monday+timedelta(days=7) for r in first if r['first_collected'])
 counts['events_pending_review']=db.one("""SELECT count(*) n FROM wechat_agent_business.financing_events e
  WHERE e.verification_status='REVIEW_PENDING' OR (e.verification_status IN ('SOURCE_REPORTED','HISTORICAL_REFERENCE')
   AND EXISTS(SELECT 1 FROM wechat_agent_business.financing_conflicts f WHERE f.event_id=e.event_id AND f.status='REVIEW_PENDING'))""")['n']
 counts['body_failure_records']=db.one("SELECT count(*) n FROM wechat_agent_business.batch_items b JOIN wechat_agent_business.collection_plans p USING(plan_id) WHERE p.agent_id='investment' AND b.status IN ('FETCH_FAILED','ACCESS_RESTRICTED','AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED')")['n']
 return {'week_start':monday,'counts':counts,'weekly_event_counts':weekly['counts'],
  'basis':'企业数排除原文明示已上市者；未见上市证据不等于已确认初创或未上市，也不全是已核实AI企业。周度融资统计仍含历史库来源披露候选；本周新增口径为最早证据入库日，发生日不采用披露日推断。正文失败按批次处理记录计数，非去重文章数。'}

@router.get('/projects')
def projects(q:str='',sector:str='',round_name:str='',investor:str='',start:str='',end:str='',scope:str='china',limit:int=50,offset:int=0,ai_scope:str='all',city:str='',founded_from:int|None=None,founded_to:int|None=None,lifecycle:str='private_or_unknown',entity_quality:str='clean'):
 if not 1<=limit<=100 or offset<0:raise HTTPException(422,'无效分页')
 try:where,params=search_clause(q,sector,round_name,investor,start,end,scope,ai_scope,city,founded_from,founded_to,lifecycle,entity_quality)
 except ValueError as e:raise HTTPException(422,str(e))
 rows=db.rows('''SELECT c.*,s.label sector_label,latest.round,latest.financing_amount,latest.currency,latest.announcement_date,latest.event_date latest_financing_date,latest.event_id latest_event_id,
  (SELECT COALESCE(jsonb_agg(src),'[]'::jsonb) FROM (
   SELECT DISTINCT a.id article_id,a.title,a.url,a.publisher,a.published_at FROM wechat_agent_business.financing_evidence f
   JOIN articles a ON a.id=f.article_id WHERE f.event_id=latest.event_id AND f.field_name='funding_event'
   AND f.content_hash=a.content_hash AND f.start_offset>=0 AND f.end_offset>f.start_offset
   AND substring(a.document->>'markdown' FROM f.start_offset+1 FOR GREATEST(0,f.end_offset-f.start_offset))=f.quote
   ORDER BY a.published_at,a.id) src) latest_original_articles,
  (SELECT min(a.collected_at) FROM wechat_agent_business.financing_events e JOIN wechat_agent_business.financing_evidence f USING(event_id)
   JOIN articles a ON a.id=f.article_id WHERE e.company_id=c.company_id AND e.verification_status='SOURCE_REPORTED') first_evidence_discovered_at,
  (SELECT count(DISTINCT f.article_id) FROM wechat_agent_business.financing_events e JOIN wechat_agent_business.financing_evidence f USING(event_id)
   WHERE e.company_id=c.company_id AND e.verification_status='SOURCE_REPORTED') original_evidence_count,
  (SELECT max(a.collected_at) FROM wechat_agent_business.financing_events e JOIN wechat_agent_business.financing_evidence f USING(event_id)
   JOIN articles a ON a.id=f.article_id WHERE e.company_id=c.company_id AND e.verification_status='SOURCE_REPORTED') latest_evidence_collected_at,
  (SELECT string_agg(DISTINCT i.name,'、') FROM (SELECT * FROM wechat_agent_business.company_investors WHERE entity_status=$$NAMED_ENTITY$$) ci JOIN wechat_agent_business.investors i USING(investor_id)
   WHERE ci.event_id=latest.event_id) investor_names,
  (SELECT min(ass.evidence_grade) FROM wechat_agent_business.financing_evidence f JOIN wechat_agent_business.financing_evidence_assessments ass USING(evidence_id)
   WHERE f.event_id=latest.event_id) evidence_grade
  FROM wechat_agent_business.companies c LEFT JOIN wechat_agent_business.sector_dictionary s ON s.sector_id=c.primary_sector
  LEFT JOIN LATERAL (SELECT * FROM wechat_agent_business.financing_events e WHERE e.company_id=c.company_id AND e.verification_status='SOURCE_REPORTED'
   ORDER BY e.announcement_date DESC NULLS LAST,e.event_id LIMIT 1) latest ON true
  WHERE '''+where+''' ORDER BY latest.announcement_date DESC NULLS LAST,c.company_id LIMIT %s OFFSET %s''',tuple(params+[limit,offset]))
 total=db.one('SELECT count(*) n FROM wechat_agent_business.companies c WHERE '+where,tuple(params))['n']
 with db.connection() as connection:
  profiles=load_profiles(connection,[row['company_id'] for row in rows])
 for row in rows:
  profile=profiles.get(row['company_id']) or {}
  row['legacy_primary_sector']=row['primary_sector']
  row['primary_sector']=profile.get('primary_sector')
  row['sector_label']=profile.get('sector_label')
  row['validated_profile']=profile
  row['core_business']=(profile.get('fields',{}).get('core_business') or {}).get('extracted_value')
  row['product']=(profile.get('fields',{}).get('core_products') or {}).get('extracted_value')
 return {'rows':rows,'total':total,'limit':limit,'offset':offset,'date_basis':'融资披露日期；表格显示企业最新来源披露，筛选匹配其任一事件。',
  'first_discovery_basis':'企业相关融资原文在研序的最早采集时间；不是企业成立日或融资发生日。'}

@router.get('/profile-job-status')
def profile_job_status():
 jobs=db.rows("""SELECT status,error_code,count(*) count
 FROM wechat_agent_business.llm_profile_jobs GROUP BY status,error_code ORDER BY status,error_code""")
 usage=db.one("""SELECT count(*) calls,sum(input_tokens) input_tokens,sum(output_tokens) output_tokens,
 count(*) FILTER(WHERE input_tokens IS NULL OR output_tokens IS NULL) unknown_usage_calls
 FROM wechat_agent_business.llm_profile_calls""")
 profiles=db.one("""SELECT count(*) profiles,count(*) FILTER(WHERE primary_sector IS NOT NULL) classified
 FROM wechat_agent_business.company_llm_profiles""")
 return {'jobs':jobs,'usage':usage,'profiles':profiles,
         'basis':'任务按输入版本统计；等待抽取不代表模型正在运行；缺少原文的企业保留待处理。'}

@router.get('/field-coverage')
def coverage():
 from wechat_profile_completeness import field_coverage
 rows=db.rows("""SELECT c.company_id,c.standard_name,e.round,e.financing_amount,e.announcement_date,
 e.event_date latest_financing_date FROM wechat_agent_business.companies c
 LEFT JOIN LATERAL (SELECT * FROM wechat_agent_business.financing_events e
 WHERE e.company_id=c.company_id AND e.verification_status='SOURCE_REPORTED'
 ORDER BY e.announcement_date DESC NULLS LAST,e.event_id LIMIT 1) e ON true
 WHERE c.verification_status='SOURCE_REPORTED'""")
 with db.connection() as connection:
  profiles=load_profiles(connection,[r['company_id'] for r in rows])
 for row in rows:
  p=profiles.get(row.pop('company_id')) or {}
  row['primary_sector']=p.get('primary_sector')
  for key in ('core_business','core_products'):
   row[key]=(p.get('fields',{}).get(key) or {}).get('extracted_value')
 measured={'standard_name','primary_sector','core_business','core_products','round','financing_amount','announcement_date','latest_financing_date'}
 stats={key:value for key,value in field_coverage(rows).items() if key in measured}
 return {'total':len(rows),'fields':stats,
         'basis':'全部来源披露企业；业务与产品仅统计当前原文支持的模型抽取结果。'}

@router.get('/projects/{cid}')
def detail(cid:str):
 company=db.one('SELECT c.*,s.label sector_label FROM wechat_agent_business.companies c LEFT JOIN wechat_agent_business.sector_dictionary s ON s.sector_id=c.primary_sector WHERE company_id=%s',(cid,))
 if not company:raise HTTPException(404,'企业不存在')
 company['events']=db.rows('SELECT * FROM wechat_agent_business.financing_events WHERE company_id=%s AND verification_status IN (\'SOURCE_REPORTED\',\'HISTORICAL_REFERENCE\',\'REVIEW_PENDING\') ORDER BY announcement_date DESC NULLS LAST,event_id',(cid,))
 for e in company['events']:
  e['merged_event_ids']=db.rows('SELECT duplicate_event_id,reason FROM wechat_agent_business.financing_event_aliases WHERE canonical_event_id=%s',(e['event_id'],))
  e['investors']=db.rows('SELECT i.name,ci.role FROM (SELECT * FROM wechat_agent_business.company_investors WHERE entity_status=$$NAMED_ENTITY$$) ci JOIN wechat_agent_business.investors i USING(investor_id) WHERE ci.event_id=%s ORDER BY i.name',(e['event_id'],))
  e['evidence']=db.rows('''SELECT f.*,a.title,a.url,a.publisher,a.published_at,a.integrity_status,
   ass.evidence_grade,ass.independent_support_status,ass.company_identity_status,ass.conflict_status,
   ass.financing_explicit,a.content_hash=f.content_hash AS current_version
   FROM wechat_agent_business.financing_evidence f JOIN articles a ON a.id=f.article_id
   LEFT JOIN wechat_agent_business.financing_evidence_assessments ass USING(evidence_id)
   WHERE f.event_id=%s ORDER BY a.published_at,f.start_offset''',(e['event_id'],))
  e['conflicts']=db.rows('SELECT * FROM wechat_agent_business.financing_conflicts WHERE event_id=%s',(e['event_id'],))
  e['missing_fields']=[f for f in ('round','event_date','financing_amount','currency','fund_use') if not e.get(f)]
 company['registry_links']=db.rows('SELECT * FROM wechat_agent_business.company_registry_links WHERE company_id=%s',(cid,))
 company['profile_evidence']=db.rows('''SELECT p.*,a.title,a.url,a.publisher,
  (a.content_hash=p.content_hash AND substring(a.document->>'markdown' FROM p.start_offset+1 FOR GREATEST(0,p.end_offset-p.start_offset))=p.quote) current_version
  FROM wechat_agent_business.company_profile_evidence p
  JOIN articles a ON a.id=p.article_id WHERE p.company_id=%s ORDER BY p.field_name,p.created_at''',(cid,))
 company['missing_fields']=[f for f in ('primary_sector','product','team') if not company.get(f)]
 from wechat_company_fields import field_contract
 company['company_fields']=field_contract(company)
 company['missing_profile_fields']=[k for k,v in company['company_fields'].items() if v['value'] is None]
 from wechat_profile_read import load_profiles
 with db.connection() as connection:
  company['validated_profile']=load_profiles(connection,[cid]).get(cid)
 profile=company.get('validated_profile') or {}
 company['legacy_primary_sector']=company['primary_sector']
 company['primary_sector']=profile.get('primary_sector')
 company['sector_label']=profile.get('sector_label')
 return company

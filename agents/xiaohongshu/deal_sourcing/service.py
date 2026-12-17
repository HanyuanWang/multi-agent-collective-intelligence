"""Additive project layer over saved notes and immutable field review versions."""
import sys, json, uuid, hashlib, datetime, re
from contextlib import nullcontext
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import pg_store as s
from .rules import valid_name, mentioned, INSTITUTION, norm, terms_for, matching_terms, screen

def uid(value):return uuid.uuid5(uuid.NAMESPACE_URL,'yanxu:venture:'+value)
def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
def jsonable(v):return json.loads(json.dumps(v,ensure_ascii=False,default=str))
def migrate():
 with s.db() as c:c.execute(Path(__file__).with_name('schema.sql').read_text(encoding='utf-8'))
 from . import resolutions
 resolutions.migrate()

def review_issue(c,event,reason,details,project=None):
 c.execute('insert into venture_project_reviews(review_id,project_id,event_id,reason,details) values(%s,%s,%s,%s,%s) on conflict do nothing',
  (uid(str(event)+reason),project,event,reason,s.Jsonb(jsonable(details))))

def source_verdict(check,sources):
 """Recheck cached quote ranges and primary scope; media never upgrades to VERIFIED."""
 external=[]
 for e in check.get('evidence',[]):
  src=sources.get(str(e.get('source_id')))
  if not src:continue
  q=e.get('quote') or '';start=e.get('char_start');end=e.get('char_end')
  exact=isinstance(start,int) and isinstance(end,int) and 0<=start<end and (src.get('content') or '')[start:end]==q and len(q)>=8
  if exact:external.append({**e,'source_url':src['url'],'source_type':src['source_type'],'collected_at':str(src['collected_at'])})
 v=check.get('verdict','UNVERIFIED')
 if v=='SUPPORTED':
  primary={str(x) for x in check.get('primary_source_ids',[])}
  primary_ok=check.get('evidence_level')=='PRIMARY_SOURCE_SUPPORTED' and any(str(e['source_id']) in primary for e in external)
  v='VERIFIED' if primary_ok else 'UNVERIFIED'
 elif v not in ('REPORT_SUPPORTED','UNVERIFIED','CONFLICTED','EXTRACTION_ERROR','OPINION_NOT_FACT'):v='UNVERIFIED'
 return v,external

def sync():
 run=uuid.uuid4();counts={'new_projects':0,'new_links':0,'new_field_records':0,'new_image_links':0,'rejected_or_ambiguous':0}
 with s.db() as c:c.execute("insert into venture_project_runs(run_id,status) values(%s,'RUNNING')",(run,))
 try:
  with s.db() as c:
   c.execute("select pg_advisory_xact_lock(hashtext('venture_project_sync_v1'))")
   companies={str(x['id']):x for x in c.execute('select * from companies').fetchall()}
   role_overrides={str(x['company_id']):x for x in c.execute("select * from venture_entity_role_overrides where role='venture_project'").fetchall()}
   aliases={}
   for x in c.execute('select company_id,alias from company_aliases where verified').fetchall():aliases.setdefault(str(x['company_id']),[]).append(x['alias'])
   events=c.execute("""select e.*,n.body,n.original_url,p.quote,p.locator from candidate_events e join raw_notes n using(note_id)
    join evidence_records p on p.id=e.evidence_id where e.subject is not null and e.kind not in ('viewpoint','industry_view','opinion')""").fetchall()
   for e in events:
    company=companies.get(str(e['company_id']));name=e['subject'];quote=e['quote'] or '';body=e['body'] or ''
    reason=None
    if not valid_name(name):reason='INVALID_SUBJECT_NAME'
    elif INSTITUTION.search(name) and str(e['company_id']) not in role_overrides:reason='INSTITUTION_OR_INVESTOR_ROLE_REQUIRES_REVIEW'
    elif not quote or quote not in body or not mentioned(name,quote):reason='SUBJECT_NOT_LOCATED_IN_BODY_QUOTE'
    if company and company['status'] in ('extraction_rejected','identity_review_required','non_company'):reason='LEGACY_ENTITY_REQUIRES_CORRECTION'
    if reason:
     review_issue(c,e['id'],reason,{'subject':name,'company_id':e['company_id']});counts['rejected_or_ambiguous']+=1;continue
    # Only accept existing FK plus a located exact name or evidence-approved alias. No fuzzy merge.
    if company:
     seen=set()
     while company.get('merged_into'):
      if str(company['id']) in seen:company=None;break
      seen.add(str(company['id']));company=companies.get(str(company['merged_into']))
      if not company:break
     if not company or name not in [company['name'],company.get('standard_name'),*aliases.get(str(company['id']),[])]:
      review_issue(c,e['id'],'COMPANY_SUBJECT_LINK_AMBIGUOUS',{'subject':name,'company_id':e['company_id']});counts['rejected_or_ambiguous']+=1;continue
    pid=uid('company:'+str(company['id'])) if company else uid('unresolved-event:'+str(e['id']))
    counts['new_projects']+=c.execute('insert into venture_projects(project_id,company_id,project_name) values(%s,%s,%s) on conflict do nothing',(pid,company['id'] if company else None,company['name'] if company else name)).rowcount
    counts['new_links']+=c.execute('insert into venture_project_links(project_id,event_id,note_id,evidence_id,match_basis) values(%s,%s,%s,%s,%s) on conflict do nothing',(pid,e['id'],e['note_id'],e['evidence_id'],'existing_company_fk_and_located_subject' if company else 'unresolved_single_event_no_cross_note_merge')).rowcount
    values={'subject':name,**(e['fields'] or {})}
    for field,value in values.items():
     if value is None or value==[] or value=='':continue
     key='candidate:'+str(e['id'])+':'+field+':'+digest(value)
     counts['new_field_records']+=c.execute("""insert into venture_project_evidence(evidence_id,project_id,event_id,note_id,evidence_type,field_name,claimed_value,original_quote,original_locator,verdict,source_key)
      values(%s,%s,%s,%s,'NOTE_TEXT',%s,%s,%s,%s,'UNVERIFIED',%s) on conflict do nothing""",
      (uid(str(pid)+key),pid,e['id'],e['note_id'],field,s.Jsonb(value),quote,s.Jsonb({'char_start':body.find(quote),'char_end':body.find(quote)+len(quote),'legacy_locator':e['locator']}),key)).rowcount
   links={str(x['event_id']):x for x in c.execute('select l.* from venture_project_links l join venture_projects p using(project_id) where p.merged_into is null').fetchall()}
   sources={str(x['id']):x for x in c.execute('select * from verification_sources').fetchall()}
   reviews=c.execute('select j.note_id,j.input_snapshot,r.id,r.checks from corpus_review_jobs j join corpus_review_results r on r.id=j.result_id').fetchall()
   for r in reviews:
    targets={x['key']:x for x in (r['input_snapshot'] or {}).get('targets',[])}
    for check in r['checks']:
     parts=check.get('key','').split(':');target=targets.get(check.get('key'))
     if len(parts)!=3 or parts[0]!='event' or parts[1] not in links or not target:continue
     link=links[parts[1]]
     if link['note_id']!=r['note_id']:continue
     note_text=(r['input_snapshot'].get('note') or {}).get('body') or ''
     note_quote=target.get('note_quote') or ''
     if not note_quote or note_quote not in note_text:
      review_issue(c,link['event_id'],'REVIEW_TARGET_MISSING_ORIGINAL_QUOTE',{'review_result_id':r['id'],'target':check['key']},link['project_id'])
      continue
     verdict,proof=source_verdict(check,sources);key='review:'+str(r['id'])+':'+check['key'];pid=link['project_id']
     counts['new_field_records']+=c.execute("""insert into venture_project_evidence(evidence_id,project_id,event_id,note_id,evidence_type,field_name,claimed_value,original_quote,original_locator,verdict,external_evidence,review_result_id,review_reason,source_key)
      values(%s,%s,%s,%s,'NOTE_TEXT',%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing""",
      (uid(str(pid)+key),pid,link['event_id'],link['note_id'],parts[2],s.Jsonb(target.get('value')),note_quote,s.Jsonb({'review_target':check['key'],'char_start':note_text.find(note_quote),'char_end':note_text.find(note_quote)+len(note_quote)}),verdict,s.Jsonb(proof),r['id'],check.get('reason'),key)).rowcount
   # Image facts require a uniquely named project in that exact OCR block.
   imgs=c.execute('select e.*,a.note_id,a.image_index from image_evidence e join image_assets a using(image_id)').fetchall()
   for im in imgs:
    choices=c.execute('select distinct p.project_id,p.project_name from venture_projects p join venture_project_links l using(project_id) where l.note_id=%s',(im['note_id'],)).fetchall()
    matches=[p for p in choices if mentioned(p['project_name'],im['evidence_text'])]
    if len(matches)!=1:continue
    pid=matches[0]['project_id'];key='image:'+str(im['evidence_id'])
    counts['new_image_links']+=c.execute("""insert into venture_project_evidence(evidence_id,project_id,note_id,image_id,image_index,evidence_type,field_name,claimed_value,original_quote,original_locator,verdict,source_key)
     values(%s,%s,%s,%s,%s,%s,'image_project_mention',%s,%s,%s,'UNVERIFIED',%s) on conflict do nothing""",
     (uid(str(pid)+key),pid,im['note_id'],im['image_id'],im['image_index'],im['evidence_type'],s.Jsonb(im['evidence_text']),im['evidence_text'],s.Jsonb({'bbox':im['evidence_bbox'],'ocr_evidence_id':str(im['evidence_id']),'reading_order':im['reading_order']}),key)).rowcount
   # Similar names are suggestions only, never identity evidence.
   groups={}
   for p in c.execute('select project_id,project_name from venture_projects where merged_into is null').fetchall():groups.setdefault(norm(p['project_name']),[]).append(p)
   for group in groups.values():
    if len(group)>1:
     for p in group:review_issue(c,None,'NAME_COLLISION:'+str(p['project_id']),{'candidates':group},p['project_id'])
   for p in c.execute('select project_id,identity_status from venture_projects where merged_into is null').fetchall():
    facts=c.execute("""select e.evidence_id,e.verdict from venture_project_evidence e where e.project_id=%s and e.field_name='subject'
     and (e.source_key like 'manual:%%' or exists(select 1 from corpus_review_jobs j where j.result_id=e.review_result_id))""",(p['project_id'],)).fetchall()
    status='CONFLICTED' if any(x['verdict']=='CONFLICTED' for x in facts) else 'VERIFIED' if any(x['verdict']=='VERIFIED' for x in facts) else 'UNVERIFIED'
    if status!=p['identity_status']:
     c.execute('insert into venture_project_state_history(id,project_id,old_value,new_value,evidence_ids,reason) values(%s,%s,%s,%s,%s,%s)',(uuid.uuid4(),p['project_id'],p['identity_status'],status,s.Jsonb([str(x['evidence_id']) for x in facts]),'current_field_evidence_public_project_identity_only'))
     c.execute('update venture_projects set identity_status=%s,updated_at=now() where project_id=%s',(status,p['project_id']))
   c.execute("update venture_project_runs set status='SUCCEEDED',finished_at=now(),metrics=%s where run_id=%s",(s.Jsonb(counts),run))
  return {'run_id':str(run),**counts,'new_external_searches':0,'model_tokens':0,'verification_mode':'reuse_actual_cached_field_evidence'}
 except Exception as exc:
  with s.db() as c:c.execute("update venture_project_runs set status='FAILED',finished_at=now(),error=%s where run_id=%s",(type(exc).__name__+':'+str(exc)[:600],run))
  raise

def get_evidence(pid,conn=None):
 pid=uuid.UUID(str(pid))
 with (nullcontext(conn) if conn is not None else s.db()) as c:
  if not c.execute('select 1 from venture_projects where project_id=%s',(pid,)).fetchone():raise KeyError('project not found')
  # Latest review replaces only the same event/field. Historical versions remain stored.
  rows=c.execute("""select e.*,n.original_url,n.published_at from venture_project_evidence e left join raw_notes n using(note_id)
   where e.project_id=%s and (e.review_result_id is null or exists(select 1 from corpus_review_jobs j where j.result_id=e.review_result_id))
   order by e.created_at desc,e.evidence_id""",(pid,)).fetchall()
  reviewed={(str(e['event_id']),e['field_name']) for e in rows if e['review_result_id'] or e['source_key'].startswith('manual:')}
  need_notes=list({e['note_id'] for e in rows if e['review_result_id'] and 'char_start' not in e['original_locator']})
  note_bodies={x['note_id']:x['body'] or '' for x in c.execute('select note_id,body from raw_notes where note_id=any(%s)',(need_notes,)).fetchall()} if need_notes else {}
  for e in rows:
   e['verification_scope']='原始公开来源支持该字段；不等于资金到账、独立审计或技术复现' if e['verdict']=='VERIFIED' else '候选或未通过字段'
   e['independently_verified']=False
   if e['review_result_id'] and 'char_start' not in e['original_locator']:
    body=note_bodies.get(e['note_id'],'');quote=e['original_quote'] or ''
    if quote and quote in body:e['original_locator']={**e['original_locator'],'char_start':body.find(quote),'char_end':body.find(quote)+len(quote)}
  return jsonable([e for e in rows if e['review_result_id'] or not e['source_key'].startswith('candidate:') or (str(e['event_id']),e['field_name']) not in reviewed])

def profile(pid,terms=(),conn=None):
 if conn is None:
  with s.db() as c:return profile(pid,terms,c)
 pid=uuid.UUID(str(pid));proof=get_evidence(pid,conn)
 with nullcontext(conn) as c:
  p=c.execute('select p.*,co.standard_name,co.website,co.sector from venture_projects p left join companies co on co.id=p.company_id where project_id=%s',(pid,)).fetchone()
  aliases=c.execute('select alias,verified from company_aliases where company_id=%s',(p['company_id'],)).fetchall()
  links=c.execute('select l.*,n.original_url,n.published_at,n.payload->>\'title\' title,e.kind from venture_project_links l join raw_notes n using(note_id) join candidate_events e on e.id=l.event_id where l.project_id=%s',(pid,)).fetchall()
 # Only project-specific quoted evidence contributes to match, not unrelated projects elsewhere in note.
 text=' '.join([p['project_name'],p.get('sector') or '',*[e.get('original_quote') or '' for e in proof]])
 matched=matching_terms(text,terms)
 own_tech=' '.join([p.get('sector') or '',*[str(e['claimed_value']) for e in proof if e['field_name'] in ('product','product_name','technology','technical_direction','research_direction','technical_achievement','benchmark')]])
 direct_match=matching_terms(own_tech,terms)
 verified_tech=' '.join(str(e['claimed_value']) for e in proof if e['verdict']=='VERIFIED' and e['field_name'] in ('product','product_name','technology','technical_achievement','benchmark'))
 triage=screen(proof,direct_match,bool(matching_terms(verified_tech,terms)))
 if not terms:triage.update(category=None,label='待指定投资方向',context='profile_without_investment_theme')
 if matched and not direct_match:triage['gaps'].append('仅上下文提及主题，尚无项目自身技术或产品字段匹配')
 supported=[e for e in proof if e['verdict']=='VERIFIED']
 def values(fields):return [{'value':e['claimed_value'],'evidence_id':e['evidence_id'],'verification_status':e['verdict']} for e in proof if e['field_name'] in fields]
 identity=bool(triage['basis']['identity'])
 funding_events={str(x['event_id']) for x in links if x['kind']=='funding'}
 funding_confirmed=any(e['event_id'] in funding_events and ((e['field_name']=='status' and e['claimed_value'] in ('completed_claim','completion_claim')) or (e['field_name']=='funding_event_exists' and e['claimed_value'] is True)) for e in supported)
 # Unknown legal registration / geography / stage stays unknown; public identity is narrower.
 p.update(canonical_company_name=p.pop('standard_name') if identity else None,project_aliases=aliases,
  technology_sector=p.pop('sector'),official_website=None,website_candidate=p.pop('website'),
  product_description=values({'product','product_name'}),founding_team=values({'team','founding_team'}),founders=values({'founder','founders'}),
  core_technology=values({'technology','technical_achievement'}),research_direction=values({'technical_direction','research_direction'}),project_stage=None,funding_status='PUBLIC_COMPLETION_DISCLOSURE' if funding_confirmed else 'UNKNOWN',
  github_url=None,paper_urls=[],demo_url=None,geography=None,
  identity_status='CONFLICTED' if any(e['field_name']=='subject' and e['verdict']=='CONFLICTED' for e in proof) else 'VERIFIED' if identity else 'UNVERIFIED',identity_scope='public_project_identity_only' if identity else None,
  last_verified_at=max([e['created_at'] for e in supported],default=None),
  source_note_ids=sorted({e['note_id'] for e in links}),source_notes=[{'note_id':x['note_id'],'original_url':x['original_url'],'title':x['title']} for x in {x['note_id']:x for x in links}.values()],
  evidence_ids=[e['evidence_id'] for e in proof],funding_fields=values({'round','amount_text','currency','investors','investor_roles','lead_investors','follow_investors','event_date_text','funding_event_exists'}),
  verified_facts=supported,screening=triage,matched_terms=matched,direct_technology_matches=direct_match,
  verification_status='CONFLICTED' if any(e['verdict']=='CONFLICTED' for e in proof) else 'PARTIALLY_VERIFIED' if supported else 'UNVERIFIED',
  totals={'field_evidence':len(proof),'supported_fields':len(supported),'image_evidence':sum(e['image_id'] is not None for e in proof)},
  formal_publication=False,publication_scope='project_candidate_index_with_field_level_evidence')
 return jsonable(p)

def discover(investment_theme,technology_subtopics=None,geography=None,project_stage=None,min_evidence_level='C',max_results=15,search_mode='local'):
 if not isinstance(investment_theme,str) or not investment_theme.strip() or len(investment_theme)>200:raise ValueError('investment_theme must contain 1..200 characters')
 if min_evidence_level not in ('A','B','C'):raise ValueError('min_evidence_level must be A, B or C')
 if search_mode not in ('local','local_then_verify'):raise ValueError('Live platform discovery is not enabled; use local or local_then_verify')
 if not isinstance(max_results,int) or not 1<=max_results<=50:raise ValueError('max_results must be 1..50')
 subtopics=technology_subtopics or []
 if not isinstance(subtopics,list) or len(subtopics)>20 or any(not isinstance(x,str) or len(x)>100 for x in subtopics):raise ValueError('invalid technology_subtopics')
 terms=terms_for(investment_theme,subtopics)
 with s.db() as c:
  ids=c.execute("""select distinct p.project_id from venture_projects p left join venture_project_evidence e using(project_id)
   left join companies co on co.id=p.company_id where p.merged_into is null and
   (p.project_name||' '||coalesce(co.sector,'')||' '||coalesce(e.original_quote,'')) ilike any(%s)""",(['%'+t.replace('%','\\%').replace('_','\\_')+'%' for t in terms],)).fetchall()
 projects=[];excluded_filters=0
 with s.db() as c:
  for x in ids:
   p=profile(x['project_id'],terms,c)
   if not p['matched_terms']:continue
   if (geography and p['geography']!=geography) or (project_stage and p['project_stage']!=project_stage):excluded_filters+=1;continue
   if p['screening']['category']>min_evidence_level:continue
   projects.append(p)
 projects.sort(key=lambda p:(p['screening']['category'],-len(p['matched_terms']),-p['totals']['supported_fields'],p['project_name']))
 total=len(projects);projects=projects[:max_results]
 for p in projects:
  if search_mode=='local_then_verify':p['verification_job']=request_verify(p['project_id'])
  # Compact by default. Evidence details are requested separately.
  p['verified_facts']=[{'evidence_id':e['evidence_id'],'field':e['field_name'],'value':e['claimed_value'],'sources':[x['source_url'] for x in e['external_evidence']]} for e in p['verified_facts'][:6]]
  p.pop('evidence_ids',None)
  p['source_note_count']=len(p['source_note_ids']);p['details_truncated']=False
  for field,cap in [('source_notes',3),('source_note_ids',3),('project_aliases',6),('product_description',3),('founding_team',3),('founders',3),('core_technology',3),('funding_fields',6)]:
   if len(p[field])>cap:p['details_truncated']=True;p[field]=p[field][:cap]
  p['profile_url']='/api/investment/xhs/projects/'+p['project_id']
 return {'projects':projects,'total_matching_projects':total,'returned':len(projects),'expanded_terms':terms,
  'search_mode':search_mode,'discovery_executed':False,'external_search_executed':False,
  'filters_excluded_unknown_or_mismatch':excluded_filters,'scope':'existing_saved_project_evidence',
  'limitations':['覆盖不完整；未知地域或阶段不猜测','初筛是尽调优先级，不是投资推荐','公开披露支持不等于独立审计或技术复现']}

def request_verify(pid):
 pid=uuid.UUID(str(pid))
 with s.db() as c:
  if not c.execute('select 1 from venture_projects where project_id=%s',(pid,)).fetchone():raise KeyError('project not found')
  state=c.execute('select distinct j.note_id,j.body_hash,j.result_id from venture_project_links l left join corpus_review_jobs j on j.note_id=l.note_id where l.project_id=%s order by j.note_id',(pid,)).fetchall()
  key=digest(state);jid=uid(str(pid)+key+'VERIFY')
  c.execute('insert into venture_project_jobs(job_id,project_id,input_hash) values(%s,%s,%s) on conflict do nothing',(jid,pid,key))
  out=c.execute('select job_id,status,result,error from venture_project_jobs where job_id=%s',(jid,)).fetchone()
 return jsonable(out)

def process_jobs(limit=10):
 output=[]
 for _ in range(limit):
  with s.db() as c:
   job=c.execute("select * from venture_project_jobs where ((status in ('QUEUED','WAITING_DEPENDENCY') and next_run<=now()) or (status='RUNNING' and lease_until<now())) and (attempts<100 or status='WAITING_DEPENDENCY') order by created_at for update skip locked limit 1").fetchone()
   if not job:break
   c.execute("update venture_project_jobs set status='RUNNING',attempts=attempts+1,lease_until=now()+interval '5 minutes' where job_id=%s",(job['job_id'],))
  try:
   with s.db() as c:
    deps=c.execute('select distinct l.note_id,j.id,j.state,j.result_id from venture_project_links l left join corpus_review_jobs j on j.note_id=l.note_id where l.project_id=%s',(job['project_id'],)).fetchall()
    active=[d for d in deps if d['state'] in ('queued','searching','fetch_sources','fetching_sources','ready_review','reviewing')]
    for d in active:c.execute('update corpus_review_jobs set priority=greatest(priority,100) where id=%s',(d['id'],))
    state='WAITING_DEPENDENCY' if active else 'BLOCKED_NO_REVIEW_PIPELINE' if any(not d['id'] for d in deps) else 'COMPLETED'
    result={'dependencies':jsonable(deps),'external_search_executed_by_this_job':False,'mode':'reuse_cached_field_reviews_and_prioritize_existing_review_worker',
     'uncovered_notes':[d['note_id'] for d in deps if not d['id']],'completed_is_not_verified':True}
    c.execute("update venture_project_jobs set status=%s,lease_until=null,next_run=now()+interval '10 minutes',finished_at=case when %s='COMPLETED' then now() else null end,result=%s where job_id=%s",(state,state,s.Jsonb(result),job['job_id']))
    output.append({'job_id':str(job['job_id']),'status':state})
  except Exception as exc:
   with s.db() as c:c.execute("update venture_project_jobs set status='FAILED',lease_until=null,finished_at=now(),error=%s where job_id=%s",(type(exc).__name__+':'+str(exc)[:500],job['job_id']))
 return output

def watchlist(investment_theme,max_results=20):return discover(investment_theme,max_results=max_results,min_evidence_level='B')

def metrics():
 with s.db() as c:
  return jsonable(c.execute("""select (select count(*) from venture_projects) projects,(select count(distinct note_id) from venture_project_links) linked_notes,
   (select count(*) from venture_project_links) event_links,(select count(*) from venture_project_evidence) historical_field_records,
   (select count(*) from venture_project_evidence where image_id is not null) image_links,(select count(*) from venture_project_reviews where status='PENDING') resolution_issues,
   (select count(*) from image_assets) stored_images,(select count(*) from raw_notes) raw_notes,(select count(*) from raw_notes where length(body)>0) bodies""").fetchone())

def merge_registered_projects(source_pid,target_pid):
 """Only equal, previously evidenced 18-character registration identities permit merge.
 Domains, similar names, shared investors and shared note IDs are deliberately insufficient.
 """
 source_pid=uuid.UUID(str(source_pid));target_pid=uuid.UUID(str(target_pid))
 if source_pid==target_pid:raise ValueError('two different projects required')
 with s.db() as c:
  c.execute("select pg_advisory_xact_lock(hashtext('venture_project_sync_v1'))")
  rows=c.execute('select p.*,co.verified_identity_key from venture_projects p join companies co on co.id=p.company_id where p.project_id=any(%s) for update of p',([source_pid,target_pid],)).fetchall()
  if len(rows)!=2 or any(x['merged_into'] for x in rows):raise ValueError('two active company-backed projects required')
  keys={x['verified_identity_key'] for x in rows}
  if len(keys)!=1 or not re.fullmatch(r'registration:[0-9A-Z]{18}',next(iter(keys),'') or ''):raise ValueError('matching evidenced legal registration identity required; names cannot merge projects')
  key=next(iter(keys));evidence=[]
  for row in rows:
   found=c.execute('select a.evidence_id,e.quote from identity_audit a join evidence_records e on e.id=a.evidence_id where a.company_id=%s',(row['company_id'],)).fetchall()
   found=[x for x in found if key.split(':',1)[1] in x['quote']]
   if not found:raise ValueError('registration identity is missing its original evidence')
   evidence += [str(x['evidence_id']) for x in found]
  c.execute('insert into venture_project_merge_audit(id,source_project_id,target_project_id,identity_key,evidence_ids,old_values,reason) values(%s,%s,%s,%s,%s,%s,%s)',
   (uuid.uuid4(),source_pid,target_pid,key,s.Jsonb(evidence),s.Jsonb(jsonable(rows)),'same_evidenced_registration_identity'))
  c.execute('update venture_projects set merged_into=%s,updated_at=now() where project_id=%s',(target_pid,source_pid))
  # Preserve original links/evidence and copy provenance to canonical view; nothing deleted.
  c.execute('insert into venture_project_links(project_id,event_id,note_id,evidence_id,match_basis) select %s,event_id,note_id,evidence_id,%s from venture_project_links where project_id=%s on conflict do nothing',
   (target_pid,'verified_registration_merge',source_pid))
  c.execute('''insert into venture_project_evidence(evidence_id,project_id,event_id,note_id,image_id,image_index,evidence_type,field_name,claimed_value,original_quote,original_locator,verdict,external_evidence,review_result_id,review_reason,source_key)
   select gen_random_uuid(),%s,event_id,note_id,image_id,image_index,evidence_type,field_name,claimed_value,original_quote,original_locator,verdict,external_evidence,review_result_id,review_reason,source_key
   from venture_project_evidence where project_id=%s on conflict do nothing''',(target_pid,source_pid))
 return {'canonical_project_id':str(target_pid),'source_project_id':str(source_pid),'identity_key':key,'evidence_ids':evidence}

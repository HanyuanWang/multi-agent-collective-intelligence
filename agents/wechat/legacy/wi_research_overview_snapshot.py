"""Complete statistics in PostgreSQL; finite durable refresh jobs, no file seeds."""
import copy,hashlib,json,re
from datetime import datetime,timezone,timedelta
import wi_db as db
KIND='research_quality_snapshot'
SNAPSHOT_KEY='research_quality_overview'
TTL_SECONDS=900
MAX_ATTEMPTS=2
class OverviewSnapshotNotReady(LookupError):
 def __init__(self,message,metadata):
  self.statistics_snapshot=metadata
  super().__init__(message)
def _fp(v):
 if not isinstance(v,str) or not re.fullmatch('[a-f0-9]{64}',v):raise ValueError('Invalid statistics fingerprint')
 return v
def _json(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),default=str)
def _sha(v):return hashlib.sha256(_json(v).encode()).hexdigest()
def _time(v):
 d=v if isinstance(v,datetime) else datetime.fromisoformat(v.replace('Z','+00:00')) if isinstance(v,str) else None
 if d is None or d.tzinfo is None:raise ValueError('Actual timezone-aware statistics timestamp required')
 return d.astimezone(timezone.utc)
def _iso(v):return v.isoformat() if isinstance(v,datetime) else v
def _now(conn):return conn.execute('SELECT clock_timestamp() now').fetchone()['now']
def _meta(job):
 if not job:return {'refresh_state':'NOT_QUEUED','status':'NOT_QUEUED','job_id':None,'last_failure':None,'last_failure_at':None,'next_retry_at':None}
 state={'queued':'QUEUED','running':'RUNNING','retry_wait':'RETRY_WAIT','completed':'READY','failed':'FAILED','partial':'FAILED'}.get(job['status'],job['status'].upper())
 if job.get('paused'):state='PAUSED'
 failure=None if job['status']=='completed' else (job.get('result') or {}).get('last_failure')
 message=failure.get('message') if isinstance(failure,dict) else failure
 when=failure.get('at') if isinstance(failure,dict) else None
 if not message and job['status']!='completed' and job.get('error'):message=job['error'];when=_iso(job['updated_at'])
 return {'refresh_state':state,'status':state,'job_id':job['id'],'attempts':job['attempts'],'max_attempts':job['max_attempts'],
  'last_failure':message,'last_failure_at':when,'next_retry_at':_iso(job['available_at']) if job['status']=='retry_wait' else None}
def get_overview_snapshot(*,sql_fingerprint):
 fp=_fp(sql_fingerprint)
 with db.connection() as c:
  c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY');c.execute("SET LOCAL statement_timeout='3s'")
  row=c.execute('SELECT * FROM rq_overview_snapshots WHERE snapshot_key=%s AND sql_fingerprint=%s ORDER BY as_of DESC,computed_at DESC,id DESC LIMIT 1',(SNAPSHOT_KEY,fp)).fetchone()
  job=c.execute("SELECT id,status,attempts,max_attempts,available_at,updated_at,error,result,paused FROM jobs WHERE kind=%s AND payload->>'snapshot_key'=%s AND payload->>'sql_fingerprint'=%s ORDER BY created_at DESC,id DESC LIMIT 1",(KIND,SNAPSHOT_KEY,fp)).fetchone()
  now=_now(c)
 meta={**_meta(job),'snapshot_id':None,'sql_fingerprint':fp,'source_sha256':None,'payload_sha256':None,'as_of':None,'computed_at':None,'age_seconds':None,'stale':True,'ttl_seconds':TTL_SECONDS,'live_query_executed':False}
 if not row:raise OverviewSnapshotNotReady('尚无本SQL版本完整统计；持久后台任务尚未计算完成',meta)
 try:validate_complete_payload(row['payload'],fp,row=row)
 except (ValueError,TypeError,KeyError) as failure:
  meta.update(refresh_state='FAILED',status='FAILED',last_failure=str(failure))
  raise OverviewSnapshotNotReady('统计快照完整性校验失败，未显示计数',meta) from failure
 expired=now>=row['expires_at'];age=max(0,(now-row['as_of']).total_seconds())
 meta.update(snapshot_id=row['id'],source_sha256=row['source_sha256'],payload_sha256=row['payload_sha256'],as_of=_iso(row['as_of']),computed_at=_iso(row['computed_at']),age_seconds=round(age,3),stale=expired or bool(meta['last_failure']) or meta['refresh_state']=='FAILED')
 if meta['refresh_state'] in ('NOT_QUEUED','READY'):meta.update(refresh_state='STALE' if expired else 'READY',status='STALE' if expired else 'READY')
 comp=row['payload']['statistics_computation']
 meta.update(execution_mode=comp.get('execution_mode','SINGLE_STATEMENT'),plan_fingerprint=comp.get('plan_fingerprint'),executed_group_count=len(comp.get('executed_groups',[])))
 report=copy.deepcopy(row['payload']);report['statistics_snapshot']=meta
 return report
def ensure_refresh_job(*,sql_fingerprint,reason='scheduled',force=False):
 fp=_fp(sql_fingerprint)
 with db.connection() as c:
  c.execute("SET LOCAL statement_timeout='3s'")
  c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('overview-refresh:'+db.SCHEMA+':'+fp,))
  now=_now(c)
  fresh=c.execute('SELECT id,expires_at FROM rq_overview_snapshots WHERE snapshot_key=%s AND sql_fingerprint=%s ORDER BY as_of DESC,computed_at DESC,id DESC LIMIT 1',(SNAPSHOT_KEY,fp)).fetchone()
  pending=c.execute("SELECT * FROM jobs WHERE kind=%s AND payload->>'snapshot_key'=%s AND payload->>'sql_fingerprint'=%s AND status IN ('queued','running','retry_wait') ORDER BY created_at DESC LIMIT 1",(KIND,SNAPSHOT_KEY,fp)).fetchone()
  if pending:return {'queued':False,'job':pending,'reason':'existing_open_refresh'}
  if fresh and fresh['expires_at']>now and not force:return {'queued':False,'job':None,'reason':'complete_snapshot_fresh'}
  period=int(now.timestamp())//TTL_SECONDS
  key='overview-refresh:'+db.SCHEMA+':'+fp+':'+str(period)
  payload={'snapshot_key':SNAPSHOT_KEY,'sql_fingerprint':fp,'ttl_seconds':TTL_SECONDS,'period':period,'reason':str(reason)[:120]}
  payload['execution_mode']=_fingerprint_mode(fp)
  if payload['execution_mode']=='GROUPED_REPEATABLE_READ':payload['plan_fingerprint']=fp
  job=c.execute("INSERT INTO jobs(id,kind,payload,dedupe_key,max_attempts,channel_id) VALUES(%s,%s,%s,%s,%s,'local_processing') ON CONFLICT(dedupe_key) DO NOTHING RETURNING *",(db.uid(),KIND,db.Jsonb(payload),key,MAX_ATTEMPTS)).fetchone()
  if job:return {'queued':True,'job':job,'reason':'due_or_first_snapshot'}
  return {'queued':False,'job':c.execute('SELECT * FROM jobs WHERE dedupe_key=%s',(key,)).fetchone(),'reason':'finite_period_already_attempted'}
def _success(row,reused=False):
 return {'delivery_status':'COMPLETED','snapshot_id':row['id'],'as_of':_iso(row['as_of']),'computed_at':_iso(row['computed_at']),'sql_fingerprint':row['sql_fingerprint'],'source_sha256':row['source_sha256'],'payload_sha256':row['payload_sha256'],'new_snapshots':0 if reused else 1,'existing_complete_DB_snapshot_reused':reused,'retryable':False,'last_failure':None,'network_requests':0}
def refresh(job,compute_callback,*,sql_fingerprint,source_sha256):
 fp=_fp(sql_fingerprint);source=_fp(source_sha256)
 if job.get('kind')!=KIND or (job.get('payload') or {}).get('snapshot_key')!=SNAPSHOT_KEY:raise ValueError('Wrong durable statistics job')
 if job['payload'].get('sql_fingerprint')!=fp:return {'delivery_status':'FAILED','retryable':False,'error':'SQL版本已更新，旧统计任务不执行','network_requests':0}
 existing=db.one('SELECT * FROM rq_overview_snapshots WHERE job_id=%s',(job['id'],))
 if existing:
  validate_complete_payload(existing['payload'],fp,row=existing)
  return _success(existing,True)
 try:
  report=compute_callback()
  as_of,completed=validate_complete_payload(report,fp)
  if job['payload'].get('execution_mode') and job['payload']['execution_mode']!=report['statistics_computation'].get('execution_mode','SINGLE_STATEMENT'):raise ValueError('Job and actual statistics execution modes differ')
  if job['payload'].get('plan_fingerprint') and job['payload']['plan_fingerprint']!=report['statistics_computation'].get('plan_fingerprint'):raise ValueError('Job and actual grouped plan fingerprints differ')
  payload=json.loads(_json(report));ph=_sha(payload)
  with db.connection() as c:
   c.execute("SET LOCAL statement_timeout='3s'")
   current=c.execute('SELECT * FROM jobs WHERE id=%s FOR UPDATE',(job['id'],)).fetchone();now=_now(c)
   if not current or current['status']!='running' or not current['worker_token'] or current['worker_token']!=job.get('worker_token') or current['lease_until'] is None or current['lease_until']<=now:raise ValueError('Refresh lease/token lost; complete payload not published')
   row=c.execute('''INSERT INTO rq_overview_snapshots(id,snapshot_key,sql_fingerprint,source_sha256,payload,payload_sha256,as_of,computed_at,expires_at,job_id)
    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(job_id) DO NOTHING RETURNING *''',(db.uid(),SNAPSHOT_KEY,fp,source,db.Jsonb(payload),ph,as_of,completed,as_of+timedelta(seconds=TTL_SECONDS),job['id'])).fetchone()
   if row is None:row=c.execute('SELECT * FROM rq_overview_snapshots WHERE job_id=%s',(job['id'],)).fetchone()
  return _success(row)
 except Exception as exc:
  from wi_channels import sanitize
  message=sanitize(str(exc))[:1800]
  return {'delivery_status':'FAILED','retryable':int(job.get('attempts',MAX_ATTEMPTS))<min(MAX_ATTEMPTS,int(job.get('max_attempts',MAX_ATTEMPTS))),'error':message,'last_failure':{'type':type(exc).__name__,'message':message,'at':datetime.now(timezone.utc).isoformat()},'snapshot_preserved':True,'new_snapshots':0,'network_requests':0}


STRUCTURE_COUNT_FIELDS=('unique_source_records','unique_article_family','unique_research_articles','article_topic_links','technology_route_records','body_supported_records','metadata_candidates','fulltext_article_records','fulltext_material_records','article_family_topic_links','material_topic_links','body_supported_topic_links','metadata_topic_links','body_supported_technology_routes','metadata_technology_routes','missing_source_url_records','missing_original_body_records','claim_records','quantitative_records','quantitative_source_documents','body_supported_claims','metadata_generated_claims','technology_route_evidence_records','distinct_evidence_paragraphs','distinct_article_quotes')
QUALITY_COUNT_FIELDS=('body_supported_excerpts','body_supported_knowledge','incomplete_body_candidate_excerpts','incomplete_body_quantitative_candidates','verified_quantitative','primary_disclosure_quantitative','independently_corroborated_quantitative','unverified_quantitative','conflicting_quantitative','attributed_forecast_quantitative','verified_technical_facts','navigation_or_headline_candidates','linked_primary_papers_reports','linked_official_benchmarks','chain_quantitative_records','field_corrections','rule_field_corrections','technical_route_confirmed_disclosures','performance_confirmed_disclosures','pilot_cases','missing_primary_source_records','metadata_candidates','current_reviewed_records','current_body_observations','unindexed_body_claims','direct_current_index_observations','reused_immutable_body_observations')
ARRAY_FIELDS={'pilot_by_cohort':('cohort','outcome','cases'),'current_by_status':('outcome','unique_research_records'),'historical_by_status':('outcome','historical_case_rows'),'quantity_types':('metric_type','records')}
QUALITY_ARRAY_FIELDS={'eligibility_counts':('eligibility','extracted_excerpts'),'backlog':('priority','status','tasks')}
QUALITY_DICT_FIELDS={'backlog_history':('historical_backlog_rows','active_backlog_rows','superseded_source_backlog_rows'),'conflict_rechecks':('historical_rechecks','parent_conflicts_rechecked')}
def _counts(obj,fields,label):
 if not isinstance(obj,dict):raise ValueError(label+' statistics object missing')
 for field in fields:
  if field not in obj or type(obj[field]) is not int or obj[field]<0:raise ValueError(label+' complete integer count missing/invalid: '+field)
def _array(value,fields,label):
 if not isinstance(value,list):raise ValueError(label+' complete array missing')
 for item in value:
  if not isinstance(item,dict) or not set(fields).issubset(item):raise ValueError(label+' complete row missing')
  for field in fields:
   if field in ('cases','unique_research_records','historical_case_rows','records','extracted_excerpts','tasks'):
    if type(item[field]) is not int or item[field]<0:raise ValueError(label+' row count invalid')
   elif not isinstance(item[field],str):raise ValueError(label+' row label invalid')
def validate_complete_payload(report,sql_fingerprint,*,row=None):
 fp=_fp(sql_fingerprint)
 from wi_research_quality import overview_snapshot_contract
 contract=overview_snapshot_contract()
 required=set(contract['required_top_level'])
 if not isinstance(report,dict) or not required.issubset(report):raise ValueError('Incomplete live statistics payload')
 _counts(report['structure'],contract['structure_counts'],'structure');_counts(report['quality'],contract['quality_counts'],'quality')
 if report.get('source_rows_modified') is not False or report.get('whole_article_verified_implied') is not False:raise ValueError('Statistics must not claim source modification or whole article verification')
 if not isinstance(report['definitions'],dict) or not report['definitions']:raise ValueError('Statistics definitions missing')
 if not isinstance(report['sql'],dict):raise ValueError('Statistics actual SQL missing')
 comp=report['statistics_computation']
 if not isinstance(comp,dict) or comp.get('sql_fingerprint')!=fp:raise ValueError('Actual statistics computation fingerprint mismatch')
 as_of=_time(comp.get('as_of'));completed=_time(comp.get('completed_at'));_time(report['observed_at'])
 if completed<as_of:raise ValueError('Statistics completion precedes DB snapshot')
 _validate_execution_manifest(report,fp,comp,as_of)
 for key,fields in contract['report_arrays'].items():_array(report[key],fields,key)
 for key,fields in contract['quality_arrays'].items():_array(report['quality'].get(key),fields,'quality.'+key)
 for key,fields in contract['quality_objects'].items():_counts(report['quality'].get(key),fields,'quality.'+key)
 if row is not None:
  if row['sql_fingerprint']!=fp or _sha(report)!=row['payload_sha256']:raise ValueError('Stored complete statistics identity/payload SHA mismatch')
  if as_of!=_time(row['as_of']) or completed!=_time(row['computed_at']):raise ValueError('Stored complete statistics timestamps differ from actual computation')
  _fp(row['source_sha256'])
 return as_of,completed


def _validate_execution_manifest(report,fp,comp,as_of):
 mode=comp.get('execution_mode','SINGLE_STATEMENT')
 if mode=='SINGLE_STATEMENT':
  actual_sql=report['sql'].get('overview_single_statement')
  if not isinstance(actual_sql,str) or not actual_sql or hashlib.sha256(actual_sql.encode('utf-8')).hexdigest()!=fp:raise ValueError('Actual complete single-statement SQL fingerprint mismatch')
  return
 if mode!='GROUPED_REPEATABLE_READ':raise ValueError('Unknown complete statistics execution mode')
 plan=report['sql'].get('overview_grouped_plan')
 if not isinstance(plan,dict) or plan.get('execution_mode')!=mode or _sha(plan)!=fp:raise ValueError('Actual grouped statistics plan fingerprint mismatch')
 if comp.get('plan_fingerprint')!=fp:raise ValueError('Actual grouped computation plan fingerprint mismatch')
 if plan.get('schema_version')!='research-overview-rr-groups-1' or plan.get('isolation_level')!='REPEATABLE READ READ ONLY':raise ValueError('Grouped plan must preserve its explicit read-only repeatable-read contract')
 if plan.get('total_budget_ms')!=240000:raise ValueError('Grouped plan total budget must remain fixed and finite')
 if (_time(comp.get('completed_at'))-as_of).total_seconds()>240:raise ValueError('Grouped complete statistics exceeded its finite total budget')
 groups=plan.get('groups');actual=comp.get('executed_groups');token=comp.get('snapshot_token')
 if not isinstance(groups,list) or len(groups)!=7 or not isinstance(actual,list) or len(actual)!=len(groups):raise ValueError('All fixed grouped statistics statements must complete in order')
 if not isinstance(token,str) or not token.strip():raise ValueError('Actual grouped repeatable-read snapshot token required')
 if plan.get('statement_timeout_ms')!=30000:raise ValueError('Grouped statistics statement bound must remain30seconds')
 names=[]
 for expected,executed in zip(groups,actual):
  if not isinstance(expected,dict) or not isinstance(expected.get('name'),str) or not expected['name'] or not isinstance(expected.get('sql'),str) or not expected['sql']:raise ValueError('Complete grouped SQL statement name/text missing')
  names.append(expected['name'])
  if not isinstance(executed,dict) or executed.get('name')!=expected['name']:raise ValueError('Grouped executed SQL manifest order/name mismatch')
  if executed.get('sql_sha256')!=hashlib.sha256(expected['sql'].encode('utf-8')).hexdigest():raise ValueError('Grouped executed SQL text hash mismatch')
  if executed.get('snapshot_token')!=token or _time(executed.get('as_of'))!=as_of:raise ValueError('Grouped statements do not share the same repeatable-read snapshot/time')
 if len(set(names))!=len(names):raise ValueError('Grouped statistics plan contains repeated groups')
def _fingerprint_mode(fp):
 import wi_research_quality as quality
 maker=getattr(quality,'overview_snapshot_fingerprint',None)
 return 'GROUPED_REPEATABLE_READ' if maker is not None and maker()==fp else 'SINGLE_STATEMENT'

"""Frozen run report from PostgreSQL, with raw and effective counts separated."""
import csv,json,datetime,uuid
import pg_store as s
from fastapi.encoders import jsonable_encoder

def write():
 out=s.ROOT/'runtime'/'scale-delivery';out.mkdir(exist_ok=True)
 with s.db() as c:
  c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
  b=c.execute('SELECT * FROM batch_runs ORDER BY started_at DESC LIMIT 1').fetchone();start=b['started_at']
  tasks=c.execute('SELECT * FROM collection_jobs WHERE started_at>=%s ORDER BY started_at',(start,)).fetchall()
  detail_ids=c.execute('SELECT DISTINCT note_id FROM raw_notes WHERE collected_at>=%s',(start,)).fetchall()
  unique=c.execute('SELECT count(DISTINCT d.note_id) AS n FROM discovery_records d JOIN collection_jobs j ON j.id=d.job_id WHERE d.observed_at>=%s',(start,)).fetchone()['n']
  raw=c.execute('SELECT count(*) AS n FROM discovery_records WHERE observed_at>=%s',(start,)).fetchone()['n']
  examined=c.execute("SELECT count(DISTINCT coalesce(cursor->>'account_id',substring(target from '/profile/([0-9a-f]{24})'),target)) AS n FROM collection_jobs WHERE started_at>=%s AND kind IN ('account','profile_review')",(start,)).fetchone()['n']
  counts={t:c.execute('SELECT count(*) AS n FROM '+t).fetchone()['n'] for t in b['baseline']}
  actual_categories=c.execute('SELECT category,count(*) AS n FROM note_analysis WHERE extracted_at>=%s GROUP BY 1',(start,)).fetchall()
  high_new=c.execute("SELECT count(*) AS n FROM raw_notes n JOIN note_analysis a USING(note_id) LEFT JOIN note_scope sc USING(note_id) WHERE n.collected_at>=%s AND a.category IN ('ai_venture_event','ai_investment_view') AND a.value_score>=65 AND coalesce(sc.status,'date_unknown')<>'outside_scope'",(start,)).fetchone()['n']
  known=c.execute("SELECT count(*) AS n FROM entity_validation WHERE status='identity_verified'").fetchone()['n']
  funds=c.execute("SELECT count(*) AS n FROM investment_events WHERE verification_status='verified'").fetchone()['n']
  months=c.execute("SELECT to_char(m,'YYYY-MM') AS month,count(n.note_id) AS n FROM generate_series('2025-01-01'::date,date_trunc('month',now()),'1 month') m LEFT JOIN raw_notes n ON n.published_at>=m AND n.published_at<m+interval '1 month' GROUP BY 1 ORDER BY 1").fetchall()
  publication=c.execute("SELECT count(*) AS total_text_notes,count(*) FILTER(WHERE published_at IS NULL) AS publication_unknown,count(*) FILTER(WHERE published_at<'2025-01-01') AS before_scope FROM raw_notes").fetchone()
  account_quality=c.execute("SELECT count(*) AS real_profile_accounts,count(*) FILTER(WHERE research_status IN ('topic_screened_candidate','promising_candidate','priority_candidate')) AS preliminary_candidates,count(*) FILTER(WHERE identity_status='verified') AS identity_verified_accounts FROM source_accounts WHERE profile_url IS NOT NULL").fetchone()
  search_outcomes=c.execute("SELECT status,count(*) AS tasks,count(DISTINCT target) AS distinct_queries FROM collection_jobs WHERE kind='keyword' AND started_at>=%s GROUP BY 1 ORDER BY 1",(start,)).fetchall()
  attempt_rows=c.execute("SELECT a.*,j.kind,j.target FROM job_attempts a JOIN collection_jobs j ON j.id=a.job_id WHERE a.started_at>=%s ORDER BY a.started_at",(start,)).fetchall()
  attempt_outcomes=c.execute("SELECT j.kind,a.status,count(*) AS attempts FROM job_attempts a JOIN collection_jobs j ON j.id=a.job_id WHERE a.started_at>=%s GROUP BY 1,2 ORDER BY 1,2",(start,)).fetchall()
  sectors=c.execute('SELECT tag AS sector,count(*) AS n FROM note_analysis CROSS JOIN LATERAL jsonb_array_elements_text(sector_tags) tag GROUP BY 1').fetchall()
  failures=c.execute("SELECT kind,status,blocked_reason,count(*) AS n FROM collection_jobs WHERE started_at>=%s AND status IN ('retry','failed','blocked') GROUP BY 1,2,3",(start,)).fetchall()
  samples=c.execute("SELECT n.note_id,n.original_url,n.payload->>'title' AS title,n.published_at,a.category,a.value_score FROM raw_notes n LEFT JOIN note_analysis a USING(note_id) WHERE n.collected_at>=%s ORDER BY CASE WHEN a.category IN ('ai_venture_event','ai_investment_view') THEN 0 ELSE 1 END,n.collected_at DESC LIMIT 20",(start,)).fetchall()
  verification=c.execute('SELECT field,status,count(*) AS n FROM field_verifications GROUP BY 1,2').fetchall()
  source_stats=c.execute("SELECT research_status,count(*) AS n FROM source_accounts WHERE profile_url IS NOT NULL GROUP BY 1").fetchall()
  jobs_pending=c.execute("SELECT kind,status,count(*) AS n FROM collection_jobs WHERE status IN ('queued','retry','blocked','paused') GROUP BY 1,2").fetchall()
  pending_details=c.execute("SELECT id,kind,target,status,range_start,range_end,cursor,attempts,blocked_reason FROM collection_jobs WHERE status IN ('queued','retry','blocked','paused') ORDER BY kind,target").fetchall()
  browser=c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()
  stat={'browser':browser,'batch_id':str(b['id']),'started_at':start,'snapshot_at':datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))),'distinct_searches_executed':len({j['target'] for j in tasks if j['kind']=='keyword'}),'accounts_actually_checked':examined,'raw_discovery_rows':raw,'unique_discovered_note_ids':unique,'new_text_notes':len(detail_ids),'model_high_value_new_text_notes':high_new,'physical_row_deltas':{k:counts[k]-b['baseline'][k] for k in counts},'company_identity_verified':known,'funding_verified':funds,'model_categories_reviewed_this_run':actual_categories,'source_screening':source_stats,'months':months,'sectors':sectors,'failures':failures,'remaining_tasks':jobs_pending,'field_verifications':verification,'status':'access_blocked' if browser and browser['status']=='blocked' else b['status'],'history_coverage':'partial_search_index; unknown-date notes excluded from monthly attribution'}
  stat.update(publication_quality=publication,account_quality=account_quality,search_outcomes=search_outcomes,attempt_outcomes=attempt_outcomes)
  for name,rows in [('executed_tasks',tasks),('job_attempts',attempt_rows),('remaining_tasks',pending_details),('sample20',samples),('field_verifications',c.execute('SELECT * FROM field_verifications ORDER BY created_at').fetchall()),('sources',c.execute('SELECT id,nickname,profile_url,source_category,sector_tags,research_status,identity_status,last_discovered_at,historical_coverage FROM source_accounts ORDER BY nickname').fetchall())]:
   with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
    if rows:w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
  (out/'report.json').write_text(json.dumps(jsonable_encoder(stat),ensure_ascii=False,indent=2),encoding='utf-8')
  md=['# 本轮真实采集审计快照','','这是实际数据库快照，不代表全部历史覆盖或阶段性规模目标已完成。','', '```json',json.dumps(jsonable_encoder(stat),ensure_ascii=False,indent=2),'```','','## 本轮20条真实原文样本','']
  for n in samples:md.append('- ['+(n['title'] or n['note_id']).replace('[','\\[').replace(']','\\]')+']('+n['original_url']+') · '+str(n['category'] or '待复核'))
  (out/'report.md').write_text('\n'.join(md)+'\n',encoding='utf-8')
 print(json.dumps(jsonable_encoder({k:stat[k] for k in ['distinct_searches_executed','accounts_actually_checked','raw_discovery_rows','unique_discovered_note_ids','new_text_notes','model_high_value_new_text_notes','physical_row_deltas','company_identity_verified','funding_verified','status']}),ensure_ascii=False),flush=True)
if __name__=='__main__':write()

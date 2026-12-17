"""Immutable round baselines and timestamped reports, separate from cumulative totals."""
import csv,datetime,json,sys
import pg_store as s
from fastapi.encoders import jsonable_encoder
TABLES=['raw_notes','companies','investment_events','source_accounts','evidence_records','field_verifications','model_calls']
pointer=s.ROOT/'runtime/active-collection-round.json'

def start():
 with s.db() as c:
  c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
  now=c.execute('SELECT now() AS at').fetchone()['at']
  counts={t:c.execute('SELECT count(*) AS n FROM '+t).fetchone()['n'] for t in TABLES}
  ids={t:[str(r['id']) for r in c.execute('SELECT id FROM '+t).fetchall()] for t in ['companies','investment_events']}
 directory=s.ROOT/'runtime/rounds'/now.strftime('%Y%m%d-%H%M%S-%f');directory.mkdir(parents=True)
 baseline={'started_at':now,'counts':counts,'ids':ids}
 (directory/'baseline.json').write_text(json.dumps(jsonable_encoder(baseline),ensure_ascii=False,indent=2),encoding='utf-8')
 pointer.write_text(json.dumps({'directory':str(directory)},ensure_ascii=False),encoding='utf-8')
 print(json.dumps({'round':directory.name,'baseline':counts},ensure_ascii=False),flush=True)

def report():
 directory=__import__('pathlib').Path(json.loads(pointer.read_text(encoding='utf-8'))['directory'])
 b=json.loads((directory/'baseline.json').read_text(encoding='utf-8'));since=b['started_at']
 with s.db() as c:
  c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
  now=c.execute('SELECT now() AS at').fetchone()['at']
  cumulative={t:c.execute('SELECT count(*) AS n FROM '+t).fetchone()['n'] for t in TABLES}
  notes=c.execute("SELECT n.note_id,n.original_url,n.published_at,n.payload->>'title' AS title,a.category,a.value_score,coalesce(na.status,'pending_extraction') AS admission_status,coalesce(sc.status,'date_unknown') AS scope FROM raw_notes n LEFT JOIN note_analysis a USING(note_id) LEFT JOIN note_scope sc USING(note_id) LEFT JOIN note_admission na USING(note_id) WHERE n.collected_at>=%s ORDER BY n.collected_at",(since,)).fetchall()
  attempts=c.execute("SELECT a.*,j.kind,j.target,coalesce(j.cursor->>'account_id',substring(j.target from '/profile/([0-9a-f]{24})'),j.target) AS account FROM job_attempts a JOIN collection_jobs j ON j.id=a.job_id WHERE a.started_at>=%s ORDER BY a.started_at",(since,)).fetchall()
  discovery=c.execute('SELECT count(*) AS raw,count(DISTINCT note_id) AS unique_notes FROM discovery_records WHERE observed_at>=%s',(since,)).fetchone()
  reviews=c.execute('SELECT status,count(*) AS calls,sum(jsonb_array_length(note_ids)) AS note_assignments FROM model_calls WHERE started_at>=%s GROUP BY 1',(since,)).fetchall()
  verified={'companies':c.execute("SELECT count(*) AS n FROM companies WHERE status='identity_verified'").fetchone()['n'],'funding':c.execute("SELECT count(*) AS n FROM investment_events WHERE verification_status='verified'").fetchone()['n']}
  date_proofs=c.execute("SELECT count(DISTINCT note_id) AS notes FROM publication_evidence WHERE collected_at>=%s AND precision IN ('day','timestamp') AND locator<>'public_jsonld:datePublished'",(since,)).fetchone()['notes']
  sources=c.execute("SELECT id,nickname,profile_url,research_status,research_score,identity_status,reviewed_notes FROM source_accounts WHERE research_status IN ('priority_candidate','promising_candidate') ORDER BY CASE research_status WHEN 'priority_candidate' THEN 0 ELSE 1 END,research_score DESC NULLS LAST").fetchall()
  fields=c.execute('SELECT v.*,vs.url FROM field_verifications v JOIN verification_sources vs ON vs.id=v.source_id WHERE v.created_at>=%s ORDER BY v.created_at',(since,)).fetchall()
  months=c.execute("SELECT coalesce(to_char(published_at,'YYYY-MM'),'unknown') AS month,count(*) AS notes FROM raw_notes GROUP BY 1 ORDER BY 1").fetchall()
  browser=c.execute('SELECT * FROM browser_state WHERE id=1').fetchone()
  new_companies=c.execute("SELECT count(*) AS n FROM companies WHERE id<>ALL(%s::uuid[]) AND merged_into IS NULL AND status NOT IN ('extraction_rejected','non_company')",(b['ids']['companies'],)).fetchone()['n']
  new_funding=c.execute("SELECT count(*) AS n FROM investment_events WHERE id<>ALL(%s::uuid[]) AND announcement_status NOT LIKE 'duplicate_of:%%' AND verification_status<>'excluded_nonventure'",(b['ids']['investment_events'],)).fetchone()['n']
 metrics={'different_queries_attempted':len({r['target'] for r in attempts if r['kind']=='keyword'}),'unique_accounts_attempted':len({r['account'] for r in attempts if r['kind'] in ['account','profile_review']}),'discoveries':discovery,'new_text_notes':len(notes),'new_high_value_candidates':sum(n['admission_status']=='admitted' and n['scope']!='outside_scope' for n in notes),'new_specific_events_pending_verification':sum(n['admission_status']=='pending_verification' for n in notes),'new_company_candidates':new_companies,'new_funding_candidates_not_verified_events':new_funding,'notes_with_new_explicit_date_proof':date_proofs,'new_field_evidence_records':len(fields),'model_calls':reviews}
 out={'started_at':since,'snapshot_at':now,'this_round':metrics,'cumulative':cumulative,'physical_row_delta':{t:cumulative[t]-b['counts'][t] for t in TABLES},'verified_cumulative':verified,'browser':browser,'monthly_cumulative':months,'priority_sources':sources,'attempts':attempts,'new_notes':notes,'field_evidence':fields,'history_coverage':'partial index; unknown years excluded from dated coverage'}
 stem='report-'+now.strftime('%Y%m%d-%H%M%S-%f');encoded=jsonable_encoder(out)
 (directory/(stem+'.json')).write_text(json.dumps(encoded,ensure_ascii=False,indent=2),encoding='utf-8')
 for suffix,rows in [('attempts',attempts),('new-notes',notes),('field-evidence',fields)]:
  with (directory/(stem+'-'+suffix+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
   if rows:w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
 md=['# 本轮新增与累计数据','','快照：'+now.isoformat(),'','```json',json.dumps(jsonable_encoder({k:out[k] for k in ['started_at','this_round','cumulative','verified_cumulative','browser','monthly_cumulative']}),ensure_ascii=False,indent=2),'```','','## 本轮正式核验入库事件（最多20条）','']
 for note in [n for n in notes if n['admission_status']=='admitted'][:20]:md.append('- ['+(note['title'] or note['note_id']).replace('[','\\[').replace(']','\\]')+']('+note['original_url']+') · '+str(note['category']))
 md+=['','历史仍为部分索引覆盖。公司与融资候选并非已核实主体或独立融资事实。失败尝试和字段证据见同名CSV。']
 (directory/(stem+'.md')).write_text('\n'.join(md),encoding='utf-8')
 print(json.dumps(jsonable_encoder({'report':str(directory/(stem+'.md')),'this_round':metrics,'cumulative':cumulative,'browser':browser}),ensure_ascii=False),flush=True)

if __name__=='__main__':start() if '--start' in sys.argv else report()

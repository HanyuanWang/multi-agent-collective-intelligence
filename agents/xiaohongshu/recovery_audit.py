"""Read-only per-resumption progress; all counters come from the real database."""
import datetime,json,time,sys
import pg_store as s
from fastapi.encoders import jsonable_encoder

baseline_path=sorted((s.ROOT/'runtime').glob('before-manual-resume-*/report.json'))[-1]
stamp=baseline_path.parent.name.removeprefix('before-manual-resume-')
started=datetime.datetime.strptime(stamp,'%Y%m%d-%H%M%S').replace(tzinfo=datetime.timezone(datetime.timedelta(hours=8)))
before=json.loads(baseline_path.read_text(encoding='utf-8'))

def snapshot():
 with s.db() as c:
  c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
  browser=c.execute('SELECT status,reason,next_allowed_at,recovery_remaining FROM browser_state WHERE id=1').fetchone()
  attempts=c.execute("SELECT j.kind,j.target,coalesce(j.cursor->>'account_id',substring(j.target from '/profile/([0-9a-f]{24})'),j.target) AS account_id,a.status,a.started_at,a.finished_at,a.returned_count,a.inserted_count,a.error FROM job_attempts a JOIN collection_jobs j ON j.id=a.job_id WHERE a.started_at>=%s ORDER BY a.started_at",(started,)).fetchall()
  discoveries=c.execute('SELECT count(*) AS raw,count(DISTINCT note_id) AS unique_notes FROM discovery_records WHERE observed_at>=%s',(started,)).fetchone()
  notes=c.execute("SELECT n.note_id,n.original_url,n.payload->>'title' AS title,n.published_at,a.category,a.value_score,coalesce(sc.status,'date_unknown') AS scope_status FROM raw_notes n LEFT JOIN note_analysis a USING(note_id) LEFT JOIN note_scope sc USING(note_id) WHERE n.collected_at>=%s ORDER BY n.collected_at",(started,)).fetchall()
  pending=c.execute("SELECT category,model_status,count(*) AS n FROM note_analysis GROUP BY 1,2").fetchall()
  calls=c.execute("SELECT status,count(*) AS n FROM model_calls WHERE started_at>=%s GROUP BY 1",(started,)).fetchall()
  batch=c.execute('SELECT baseline FROM batch_runs ORDER BY started_at DESC LIMIT 1').fetchone()['baseline']
  row_delta={table:c.execute('SELECT count(*) AS n FROM '+table).fetchone()['n']-batch[table]-before['physical_row_deltas'][table] for table in ['companies','investment_events','raw_notes','evidence_records']}
  out={'resumed_from':started,'snapshot_at':datetime.datetime.now(datetime.timezone.utc),'browser':browser,'attempts':attempts,'distinct_searches_attempted':len({r['target'] for r in attempts if r['kind']=='keyword'}),'accounts_attempted':len({r['account_id'] for r in attempts if r['kind'] in ['account','profile_review']}),'discoveries':discoveries,'new_text_notes':len(notes),'new_high_value_notes':sum(n['category'] in ['ai_venture_event','ai_investment_view'] and (n['value_score'] or 0)>=65 and n['scope_status']!='outside_scope' for n in notes),'physical_row_deltas_not_verified_entities':row_delta,'model_calls':calls,'model_queue':pending,'notes':notes}
 encoded=jsonable_encoder(out)
 path=s.ROOT/'runtime'/(('recovery-final-' if '--freeze' in sys.argv else 'recovery-')+stamp+'.json')
 path.write_text(json.dumps(encoded,ensure_ascii=False,indent=2),encoding='utf-8')
 summary={k:encoded[k] for k in ['snapshot_at','browser','distinct_searches_attempted','accounts_attempted','discoveries','new_text_notes','new_high_value_notes','physical_row_deltas_not_verified_entities']}
 print(json.dumps(summary,ensure_ascii=False),flush=True)
 return out

if __name__=='__main__':
 deadline=time.monotonic()+1800
 while True:
  current=snapshot()
  if '--watch' not in sys.argv or current['browser']['status'] in ['blocked','login_required'] or time.monotonic()>=deadline:break
  time.sleep(20)

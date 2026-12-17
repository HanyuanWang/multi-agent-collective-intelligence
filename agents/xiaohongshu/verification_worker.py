"""Independent leased verification queue, bounded public web access, no model/XHS browser lock."""
import datetime,json,socket,time,importlib
import pg_store as s
import durable_pipeline as p
import verification_dispatch as d
import verification_engine as v
from psycopg.types.json import Jsonb

def tick():
 importlib.reload(v);importlib.reload(d)
 cfg=p.policy()
 if not cfg.get('verification_engine_v2') or cfg.get('verification_acceptance_required',True):return {'status':'awaiting_acceptance'}
 with s.db() as c:
  import fulltext_review
  fulltext_review.refresh(c)
  mapped=d.materialize(c);reused=d.supersede(c);new=d.seed_pending(c);closed=d.reconcile(c)
  # Do not spend hundreds of attempts on a search adapter that returned unrelated pages.
  for w in c.execute("SELECT id,subject FROM verification_work WHERE source_rules='[]'::jsonb AND status IN ('queued','awaiting_search_provider')").fetchall():
   known=d.rules_for_subject(c,w['subject'])
   if known:c.execute("UPDATE verification_work SET source_rules=%s,status='queued',context=context||'{\"condition_changed\":\"reliable_sources_from_evidence_linked_company\"}'::jsonb WHERE id=%s",(Jsonb(known['source_rules']),w['id']))
  unhealthy=c.execute("SELECT reason FROM adapter_status WHERE provider='verification_search_bing_rss' AND NOT enabled").fetchone()
  if unhealthy:c.execute("UPDATE verification_work SET status='awaiting_search_provider',error=%s WHERE status='queued' AND source_rules='[]'::jsonb",(unhealthy['reason'],))
  used=c.execute("SELECT count(*) n FROM verification_work WHERE started_at>=current_date").fetchone()['n']
 if used>=cfg.get('verification_work_daily_limit',180):return {'status':'daily_verification_budget_pause','used':used,'materialized':mapped,'closed':closed}
 out=v.run_one()
 with s.db() as c:
  more=d.reconcile(c)
  result={'status':'ran' if out else 'idle','result':out,'materialized':mapped,'registered':new,'legacy_closed':closed+more,'superseded_cached':reused}
  if out or new or closed or more:c.execute('INSERT INTO verification_worker_runs(status,detail) VALUES(%s,%s)',(result['status'],Jsonb(result)))
 return result

if __name__=='__main__':
 guard=socket.socket()
 try:guard.bind(('127.0.0.1',18782));guard.listen(1)
 except OSError:raise SystemExit('Independent verification singleton already running')
 while True:
  try:print(json.dumps({'at':datetime.datetime.now(datetime.timezone.utc).isoformat(),**tick()},ensure_ascii=False,default=str),flush=True)
  except Exception as e:print(json.dumps({'status':'verification_worker_error','error':type(e).__name__+':'+str(e)[:300]}),flush=True)
  time.sleep(p.policy().get('verification_worker_interval_seconds',15))

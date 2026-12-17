"""Persist daily due dates. Scheduling never bypasses a blocked source."""
import uuid
import pg_store as s

def schedule_due():
 with s.db() as c:
  from durable_pipeline import pressure
  if pressure(c)['pause_discovery']:return 0
  c.execute("SELECT pg_advisory_xact_lock(hashtext('xhs_daily_schedule'))")
  rows=c.execute('SELECT * FROM daily_schedules WHERE enabled AND next_run<=now() FOR UPDATE').fetchall()
  for r in rows:
   active=c.execute("SELECT id FROM collection_jobs WHERE kind=%s AND target=%s AND status IN ('queued','running','blocked','retry','paused')",(r['kind'],r['target'])).fetchone()
   if not active:
    c.execute("INSERT INTO collection_jobs(id,scope_id,kind,target,range_start,range_end) VALUES(%s,'scope-20250101-v1',%s,%s,CASE WHEN EXISTS(SELECT 1 FROM collection_jobs prev WHERE prev.kind=%s AND prev.target=%s AND prev.last_success IS NOT NULL) THEN GREATEST('2025-01-01T00:00:00+08:00'::timestamptz,now()-interval '14 days') ELSE '2025-01-01T00:00:00+08:00'::timestamptz END,now())",(uuid.uuid4(),r['kind'],r['target'],r['kind'],r['target']))
   c.execute("UPDATE daily_schedules SET next_run=now()+interval '1 second'*interval_seconds WHERE id=%s",(r['id'],))
 return len(rows)

def install_registry_schedules():
 with s.db() as c:
  c.execute("INSERT INTO daily_schedules(kind,target) SELECT 'account',id FROM source_accounts WHERE enabled ON CONFLICT DO NOTHING")
  c.execute("INSERT INTO daily_schedules(kind,target) SELECT 'keyword',keyword FROM search_keywords WHERE enabled ON CONFLICT DO NOTHING")
if __name__=='__main__':install_registry_schedules();print('Due schedules checked:',schedule_due())

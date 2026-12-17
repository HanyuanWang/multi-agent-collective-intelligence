"""Daily bounded, finance-first body completion. Never submits new search/account jobs."""
import datetime,json,socket,time
import pg_store as s
import durable_pipeline as p
from worker import tick as fetch_one

def tick():
 cfg=p.policy()
 if not cfg.get('backlog_fetch_enabled'):return {'status':'paused_by_policy'}
 with s.db() as c:
  state=c.execute('SELECT * FROM browser_state WHERE id=1').fetchone()
  if state['status'] in ('blocked','login_required','disconnected'):return {'status':'access_paused','reason':state['reason']}
  if state.get('next_allowed_at') and state['next_allowed_at']>datetime.datetime.now(datetime.timezone.utc):return {'status':'cooldown'}
  used=c.execute('SELECT count(*) n FROM backlog_fetch_runs WHERE at>=current_date').fetchone()['n']
  limit=cfg.get('backlog_fetch_daily_limit',50)
  if used>=limit:return {'status':'daily_backlog_fetch_budget_pause','used':used,'limit':limit}
  waiting=c.execute("SELECT count(DISTINCT note_id) n FROM pipeline_tasks WHERE stage='EXTRACT' AND status IN ('queued','waiting_model','deferred')").fetchone()['n']
  if waiting>=cfg.get('extract_backlog_limit',50):return {'status':'extract_backpressure','waiting':waiting}
  row=c.execute("""SELECT j.id job_id,n.note_id FROM collection_jobs j JOIN raw_notes n ON j.task_key='note:'||n.note_id
    LEFT JOIN source_accounts a ON a.id=j.cursor->>'author_id'
    WHERE j.kind='detail' AND j.status IN ('queued','retry') AND j.next_run<=now() AND length(coalesce(n.body,''))=0
    AND coalesce(n.fetch_error,'') NOT LIKE '%%WAIT_CONTENT_CHANGE%%'
    AND coalesce(n.payload->>'title','') ~ '(完成.{0,18}融资|获.{0,12}融资|领投|追加投资|离职创业|成立公司|创办|天使轮|种子轮|Pre-A|技术路线|深度研究|行业研究|架构分析|产业链|市场规模|竞争格局|商业模式|成本结构)'
    AND coalesce(n.payload->>'title','') ~ '(AI|ai|智能|机器人|大模型|芯片|算力|具身|制药|模型|编程|蛋白|材料)'
    AND coalesce(n.payload->>'title','') !~ '(教程|如何|攻略|怎么|技巧|培训|卖课|贷款|融资融券)'
    AND NOT EXISTS(SELECT 1 FROM backlog_fetch_runs f WHERE f.note_id=n.note_id)
    ORDER BY CASE WHEN n.payload->>'title' ~ '(融资|创业|技术突破|模型发布)' THEN 0 WHEN n.payload->>'title' ~ '(技术路线|深度研究|行业研究|架构分析)' THEN 1 WHEN n.payload->>'title' ~ '(产业链|市场规模|竞争格局|商业模式|成本结构)' THEN 2 ELSE 3 END,CASE WHEN a.research_status='priority_candidate' THEN 0 WHEN a.research_status='promising_candidate' THEN 1 ELSE 2 END,
      -coalesce((j.cursor->>'research_signal')::int,0),j.created_at LIMIT 1""").fetchone()
  if not row:return {'status':'no_eligible_backlog'}
  before=c.execute('SELECT count(*) n FROM job_attempts WHERE job_id=%s',(row['job_id'],)).fetchone()['n']
 fetch_one('detail',exclusive_lane=True,job_id=row['job_id'])
 with s.db() as c:
  attempts=c.execute('SELECT * FROM job_attempts WHERE job_id=%s ORDER BY started_at DESC',(row['job_id'],)).fetchall()
  if len(attempts)<=before:return {'status':'not_executed_no_request'}
  a=attempts[0];n=c.execute('SELECT length(body) chars,fetch_error FROM raw_notes WHERE note_id=%s',(row['note_id'],)).fetchone()
  outcome='BODY_OBTAINED' if n['chars'] else a['status']
  c.execute('INSERT INTO backlog_fetch_runs(note_id,job_id,attempt_id,outcome,characters,error) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',(row['note_id'],row['job_id'],a['id'],outcome,n['chars'] or 0,a.get('error') or n['fetch_error']))
  p.sync_fetch(c)
 return {'status':outcome,'note_id':row['note_id'],'characters':n['chars'] or 0}

if __name__=='__main__':
 guard=socket.socket()
 try:guard.bind(('127.0.0.1',18783));guard.listen(1)
 except OSError:raise SystemExit('Backlog fetch singleton already running')
 while True:
  try:print(json.dumps({'at':datetime.datetime.now(datetime.timezone.utc).isoformat(),**tick()},ensure_ascii=False,default=str),flush=True)
  except Exception as e:print(json.dumps({'status':'backlog_fetch_error','error':type(e).__name__+':'+str(e)[:300]}),flush=True)
  time.sleep(p.policy().get('backlog_fetch_interval_seconds',30))

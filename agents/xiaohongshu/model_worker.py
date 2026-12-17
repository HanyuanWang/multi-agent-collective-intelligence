"""Independent bounded reviewer; browser restrictions do not erase saved-text review work."""
import time,json,uuid
import pg_store as s
from model_review import run_batch
from source_selection import refresh_sources

def maintenance():
 with s.db() as c:
  c.execute("INSERT INTO account_month_coverage(account_id,start_at,end_at) SELECT sa.id,m::date,(m+interval '1 month')::date FROM source_accounts sa CROSS JOIN generate_series('2025-01-01'::date,date_trunc('month',now()),interval '1 month') m WHERE sa.profile_url IS NOT NULL AND sa.research_status IN ('priority_candidate','promising_candidate','topic_screened_candidate') ON CONFLICT DO NOTHING")
  for r in c.execute("SELECT n.note_id,n.original_url FROM raw_notes n JOIN note_analysis a USING(note_id) WHERE EXISTS(SELECT 1 FROM note_admission na WHERE na.note_id=n.note_id AND na.status IN ('pending_verification','admitted')) AND n.published_at IS NULL").fetchall():
   c.execute("INSERT INTO collection_jobs(id,scope_id,kind,target,task_key,cursor) VALUES(%s,'scope-20250101-v1','publication',%s,%s,%s) ON CONFLICT DO NOTHING",(uuid.uuid4(),r['original_url'],'date-proof:'+r['note_id'],__import__('psycopg').types.json.Jsonb({'note_id':r['note_id']})))
  for r in c.execute("SELECT id,profile_url FROM source_accounts WHERE research_status IN ('priority_candidate','promising_candidate') AND profile_url IS NOT NULL").fetchall():
   c.execute("INSERT INTO collection_jobs(id,scope_id,kind,target,task_key,cursor) VALUES(%s,'scope-20250101-v1','profile_review',%s,%s,%s) ON CONFLICT DO NOTHING",(uuid.uuid4(),r['profile_url'],'profile-proof:'+r['id'],__import__('psycopg').types.json.Jsonb({'account_id':r['id']})))
def restore_authorized_backlog():
 import sys
 sys.path.insert(0,str(s.ROOT.parent))
 from chatgpt_auth import SESSION
 state=SESSION.status()
 if not state.get('ready'):SESSION.restore();state=SESSION.status()
 with s.db() as c:
  if state.get('ready'):
   rows=c.execute("UPDATE note_analysis SET category='unreviewed',model_status='pending_retry_after_authorization',review_version=NULL WHERE model_status LIKE '%AuthorizationExpired' RETURNING note_id").fetchall()
   if rows:c.execute("INSERT INTO job_logs(status,detail) VALUES('model_authorization_backlog_resumed',%s)",(json.dumps({'notes':len(rows)}),))
   c.execute("UPDATE agent_alerts SET resolved_at=now() WHERE kind='model_authorization_required' AND resolved_at IS NULL")
  else:
   c.execute("INSERT INTO agent_alerts(kind,reason) SELECT 'model_authorization_required','模型官方授权已过期，正文暂存和浏览器采集继续；需本人重新授权' WHERE NOT EXISTS(SELECT 1 FROM agent_alerts WHERE kind='model_authorization_required' AND resolved_at IS NULL)")

if __name__=='__main__':
 while True:
  try:
   restore_authorized_backlog()
   import importlib,model_review
   result=importlib.reload(model_review).run_batch();
   import lead_admission
   verification_gate=importlib.reload(lead_admission).verify_pending();refresh_sources();maintenance();
   import public_verify
   verification=public_verify.run_one();
   if verification.get('status') not in ['idle','paced','busy']:print(json.dumps({'verification':verification},ensure_ascii=False),flush=True)
   print(json.dumps(result,ensure_ascii=False),flush=True)
  except Exception as e:print(json.dumps({'status':'error','reason':type(e).__name__}),flush=True)
  time.sleep(5)

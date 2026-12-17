from pathlib import Path
p=Path('D:/YanXu/investment-agent/xiaohongshu-intelligence/lead_admission.py');t=p.read_text(encoding='utf-8')
t=t.replace("  if not re.search(action,paragraph,re.I):continue","  if not re.search(action,paragraph,re.I):continue\n  if re.search(r'尚未|未完成|否认|not raised|denied|寻求融资|正在融资|计划融资|拟融资|将成立|计划成立',paragraph,re.I):continue")
t=t.replace("ORDER BY created_at LIMIT %s FOR UPDATE SKIP LOCKED","ORDER BY verification->>'checked_at' NULLS FIRST,created_at LIMIT %s FOR UPDATE SKIP LOCKED")
t=t.replace("  for row in rows:\n   match=", "  for row in rows:\n   c.execute(\"UPDATE strict_lead_candidates SET verification=jsonb_build_object('checked_at',now()::text,'reason','Awaiting primary disclosure with consistent subject and round') WHERE id=%s\",(row['id'],))\n   match=")
p.write_text(t,encoding='utf-8')
backfill='''import datetime,json
import pg_store as s
from lead_admission import stage,verify_pending
with s.db() as c:
 c.execute("SET lock_timeout='180s'")
 c.execute("SELECT pg_advisory_lock(hashtext('xhs_model_review'))")
 c.execute("SELECT pg_advisory_lock(hashtext('xhs_browser_worker'))")
 try:
  rows=c.execute("SELECT n.note_id,n.body,a.model_result,a.model_status FROM raw_notes n LEFT JOIN note_analysis a USING(note_id)").fetchall()
  counts={}
  for row in rows:
   result=row['model_result'] or {'category':'unreviewed','claims':[]}
   if row['model_status']=='screen_reviewed':result=dict(result,review_stage='screen')
   state=stage(c,row['note_id'],result,row['body'] or '');counts[state]=counts.get(state,0)+1
  c.execute("INSERT INTO job_logs(status,detail) VALUES('strict_admission_reclassified',%s)",(json.dumps({'counts':counts,'original_rows_preserved':True}),))
 finally:
  c.execute("SELECT pg_advisory_unlock(hashtext('xhs_browser_worker'))")
  c.execute("SELECT pg_advisory_unlock(hashtext('xhs_model_review'))")
print(json.dumps({'reclassified':counts},ensure_ascii=True),flush=True)
print(json.dumps(verify_pending(1000),ensure_ascii=True),flush=True)
from source_selection import refresh_sources
print(json.dumps({'accounts_reassessed':refresh_sources()}),flush=True)
'''
Path('D:/YanXu/investment-agent/xiaohongshu-intelligence/reclassify_strict_leads.py').write_text(backfill,encoding='utf-8')
html=Path('D:/YanXu/investment-agent/xiaohongshu-intelligence/pg-index.html');t=html.read_text(encoding='utf-8');t=t.replace("n.high_value?'原始披露已核验':", "n.high_value?'原始披露已核验':n.lead_status==='pending_verification'?'具体事件 · 待核验':")
t=t.replace("'仅高价值'","'仅已核验事件'").replace("'待复核'","'具体事件待核验'")
html.write_text(t,encoding='utf-8')
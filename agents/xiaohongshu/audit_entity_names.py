import json,time
import pg_store as s
from entity_gate import name_gate
with s.db() as c:
 rejected=[]
 for co in c.execute("SELECT id,name FROM companies WHERE status='candidate'").fetchall():
  reason=name_gate(co['name'])
  if reason:
   c.execute('INSERT INTO entity_validation(company_id,entity_type,status,reason) VALUES(%s,%s,%s,%s) ON CONFLICT(company_id) DO UPDATE SET status=excluded.status,reason=excluded.reason',(co['id'],'noise_or_unresolved','name_review_required',reason))
   if reason!='needs_manual_name_review':c.execute("UPDATE companies SET status='extraction_rejected' WHERE id=%s",(co['id'],));rejected.append(co['name'])
 print(json.dumps({'invalid_names_excluded_not_deleted':rejected},ensure_ascii=False))

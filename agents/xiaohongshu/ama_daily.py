import uuid,json
import pg_store as s
from fastapi import APIRouter
router=APIRouter(prefix='/api/ama/daily')
def ensure(c):
 c.execute('create table if not exists ama_daily_runs(day date primary key,run_id uuid unique references ama_runs,baseline_ids jsonb not null,created_at timestamptz default now())')
@router.post('/collect')
def collect():
 from ama_campaign import enqueue,QUERIES
 with s.db() as c:
  ensure(c);c.execute("select pg_advisory_xact_lock(hashtext('ama_daily_start'))")
  day=c.execute('select current_date as day').fetchone()['day']
  delivery=c.execute("select id from ama_runs where scope->>'delivery_batch'='true' and created_at::date=%s order by created_at desc limit 1",(day,)).fetchone()
  if delivery:return {'run_id':str(delivery['id']),'reused':True}
  old=c.execute('select run_id from ama_daily_runs where day=%s',(day,)).fetchone()
  if old:return {'run_id':str(old['run_id']),'reused':True}
  rid=uuid.uuid4();baseline=[x['note_id'] for x in c.execute('select note_id from ama_materials').fetchall()]
  c.execute("insert into ama_runs(id,label,scope,baseline) values(%s,%s,%s,%s)",(rid,'每日高质量AMA '+str(day),s.Jsonb({'daily':True,'page_budget':2,'budgets':{'keyword':22,'account':10,'fetch':100,'ocr':50,'comments':100},'quality_target':20,'coverage':'public_subset_only'}),s.Jsonb({'material_count':len(baseline)})))
  c.execute('insert into ama_daily_runs(day,run_id,baseline_ids) values(%s,%s,%s)',(day,rid,s.Jsonb(baseline)))
  for query in QUERIES:enqueue(c,rid,'keyword',query,60)
  accounts=c.execute("select distinct n.payload->>'author_id' id from ama_materials m join raw_notes n using(note_id) join source_accounts a on a.id=n.payload->>'author_id' where a.profile_url is not null order by id limit 10").fetchall()
  for x in accounts:enqueue(c,rid,'account',x['id'],70)
 return {'run_id':str(rid),'reused':False}
@router.get('/report')
def report():
 with s.db() as c:
  ensure(c);r=c.execute('select d.*,r.status,r.error,r.scope from ama_daily_runs d join ama_runs r on r.id=d.run_id order by day desc limit 1').fetchone()
  if not r:return {'run':None}
  delivery=c.execute("select created_at::date AS day,id AS run_id,created_at,status,error,scope,coalesce(baseline->'material_ids','[]'::jsonb) baseline_ids from ama_runs where scope->>'delivery_batch'='true' order by created_at desc limit 1").fetchone()
  if delivery and delivery['created_at']>r['created_at']:r=delivery
  tasks=c.execute('select kind,status,count(*) n from ama_tasks where run_id=%s group by kind,status',(r['run_id'],)).fetchall()
  counts=c.execute("select count(*) discovered,count(*) filter(where a.was_new) new_raw,count(*) filter(where length(n.body)>0) bodies,count(*) filter(where a.was_new and length(n.body)>0) new_bodies,count(*) filter(where m.note_id is not null and a.was_new and not (%s::jsonb ? n.note_id)) new_qualified,count(*) filter(where m.note_id is not null and not a.was_new) reused_qualified from ama_notes a join raw_notes n using(note_id) left join ama_materials m using(note_id) where a.run_id=%s",(s.Jsonb(r['baseline_ids']),r['run_id'])).fetchone()
  samples=c.execute("select n.note_id,n.payload->>'title' title,n.original_url,n.collected_at from ama_notes a join raw_notes n using(note_id) join ama_materials m using(note_id) where a.run_id=%s and a.was_new and not (%s::jsonb ? n.note_id) order by m.admitted_at desc limit 100",(r['run_id'],s.Jsonb(r['baseline_ids']))).fetchall()
  r.pop('baseline_ids',None)
 return {'run':r,'counts':counts,'tasks':tasks,'items':samples,'quality_is_not_identity_verification':True}


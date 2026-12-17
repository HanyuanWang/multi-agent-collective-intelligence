import json,uuid
import pg_store as s
from identity import verify_identity,reconcile_event,event_key
s.migrate()
# All synthetic fixtures are rolled back, never committed to the production tables.
c=s.db()
try:
 ids=[uuid.uuid4() for _ in range(2)];eids=[uuid.uuid4() for _ in range(2)];events=[uuid.uuid4() for _ in range(2)]
 for i in range(2):
  nid='isolated-rollback-'+str(uuid.uuid4())
  c.execute("INSERT INTO raw_notes(note_id,original_url,body_status,media_status,payload,content_hash) VALUES(%s,'https://example.invalid','obtained','missing','{}','test')",(nid,))
  c.execute("INSERT INTO evidence_records(id,note_id,locator,quote) VALUES(%s,%s,'body','example.invalid A轮 100万元 CNY 2026-01-01 机构甲')",(eids[i],nid))
  c.execute("INSERT INTO companies(id,name) VALUES(%s,'rollback-test')",(ids[i],))
  c.execute("INSERT INTO investment_events(id,company_id,announcement_status,evidence_id) VALUES(%s,%s,'completion_claim',%s)",(events[i],ids[i],eids[i]))
 assert verify_identity(c,ids[0],'domain','example.invalid',eids[0])==str(ids[0])
 assert verify_identity(c,ids[1],'domain','example.invalid',eids[1])==str(ids[0])
 a=reconcile_event(c,events[0],'A轮','2026-01-01','100万元','CNY',['机构甲'],eids[0])
 b=reconcile_event(c,events[1],'A轮','2026-01-01','100万元','CNY',['机构甲'],eids[1])
 assert a==b
 assert c.execute('SELECT count(*) AS n FROM event_evidence WHERE event_id=%s',(a,)).fetchone()['n']==2
 assert event_key(ids[0],'fundraising','A轮','2026-01-01','100万元','CNY',[]) is None
 assert event_key(ids[0],'completion_claim',None,'2026-01-01','100万元','CNY',[]) is None
 print('PASS: identity link, cross-source dedup, multiple evidence links, incomplete/raising exclusion')
finally:c.rollback();c.close()
from scheduler import install_registry_schedules,schedule_due
install_registry_schedules();n=schedule_due();assert schedule_due()==0
with s.db() as c:
 counts={t:c.execute('SELECT count(*) AS n FROM '+t).fetchone()['n'] for t in ['daily_schedules','raw_notes','companies','investment_events']}
report={'tests':'passed','fixture_isolation':'transaction rolled back','due_schedules':n,'counts':counts}
(s.ROOT/'runtime'/'identity-scheduler-test.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(report)

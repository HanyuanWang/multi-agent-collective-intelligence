"""Persist ambiguous cases; no model-memory verification or unconditional LLM loop."""
import json,hashlib
import pg_store as s

def review_payload(kind,payload):
 if kind=='relationship_gap':
  return {k:payload.get(k) for k in ('name','public_handle','person_basis','name_evidence','unresolved_startup_evidence')}
 return payload
def refresh():
 counts={}
 with s.db() as c:
  c.execute('''CREATE TABLE IF NOT EXISTS entity_review_tasks(subject_type text,subject_id text,kind text,input_hash text,payload jsonb NOT NULL,status text NOT NULL DEFAULT 'pending',result jsonb,updated_at timestamptz DEFAULT now(),PRIMARY KEY(subject_type,subject_id,kind,input_hash));''')
  cases=[]
  for r in c.execute("select x.company_id,x.data from entity_company_classifications x join companies c on c.id=x.company_id where c.merged_into is null and x.data->>'reason'='conflicting_business_directions'").fetchall():cases.append(('company',str(r['company_id']),'sector_conflict',r['data']))
  for r in c.execute("select person_id,data from entity_people where merged_into is null and data ? 'relationship_gap'").fetchall():cases.append(('person',str(r['person_id']),'relationship_gap',r['data']))
  for r in c.execute("select name,jsonb_agg(jsonb_build_object('company_id',id,'status',status,'website',website) order by id) candidates from companies where merged_into is null and status<>'extraction_rejected' group by name having count(*)>1").fetchall():cases.append(('company_name',r['name'],'identity_ambiguity',r))
  for typ,subject,kind,payload in cases:
   payload=review_payload(kind,payload)
   digest=hashlib.sha256(json.dumps(payload,sort_keys=True,default=str,ensure_ascii=False).encode()).hexdigest()
   prior=c.execute('select * from entity_review_tasks where subject_type=%s and subject_id=%s and kind=%s order by updated_at desc',(typ,subject,kind)).fetchall()
   cached=next((r for r in prior if r['status'] in ('reviewed_proposal','reviewed_insufficient') and review_payload(kind,r['payload'])==payload),None)
   c.execute('insert into entity_review_tasks(subject_type,subject_id,kind,input_hash,payload,status,result) values(%s,%s,%s,%s,%s,%s,%s) on conflict do nothing',(typ,subject,kind,digest,s.Jsonb(payload),cached['status'] if cached else 'pending',s.Jsonb(cached['result']) if cached else None))
   # Keep historical rows, but do not spend tokens on obsolete pending copies.
   c.execute("update entity_review_tasks set status='superseded',updated_at=now() where subject_type=%s and subject_id=%s and kind=%s and input_hash<>%s and status='pending'",(typ,subject,kind,digest))
   counts[kind]=counts.get(kind,0)+1
  for kind in ('relationship_gap','identity_ambiguity','sector_conflict'):
   active=[subject for _,subject,k,_ in cases if k==kind]
   c.execute("update entity_review_tasks set status='resolved_by_current_state',updated_at=now() where kind=%s and status in ('pending','failed','superseded') and not(subject_id=ANY(%s::text[]))",(kind,active))
 print(json.dumps({'review_cases':counts,'external_verification':'not_requested'},ensure_ascii=False));return counts
if __name__=='__main__':refresh()

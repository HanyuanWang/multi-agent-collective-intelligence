"""Independent local classification worker. No browser, OCR, paid API or LLM calls."""
import hashlib,json,time,threading
import pg_store as s
def tick():
 with s.db() as lock:
  if not lock.execute("select pg_try_advisory_lock(hashtext('entity_incremental')) ok").fetchone()['ok']:return {'status':'busy'}
  with s.db() as c:
   c.execute('''CREATE TABLE IF NOT EXISTS entity_incremental_state(key text PRIMARY KEY,input_hash text,status text,last_success timestamptz,error text,updated_at timestamptz DEFAULT now())''')
   parts=[]
   for table,expression,order in [('raw_notes',"note_id||md5(coalesce(body,''))||md5(payload::text)",'note_id'),('ama_profile_documents','note_id||content_hash','note_id'),('companies','id::text||md5(to_jsonb(companies)::text)','id'),('company_aliases','id::text||md5(to_jsonb(company_aliases)::text)','id'),('image_evidence','evidence_id::text||md5(evidence_text)','evidence_id')]:
    parts.append(c.execute('select md5(string_agg('+expression+",'' order by "+order+')) h from '+table).fetchone()['h'])
   # Replies, profile text and reviewed proposals are independent source inputs.
   # Ignore observation timestamps: unchanged source material must stay cached.
   for table,expression,order in [
    ('ama_comments',"note_id||comment_key||md5(content)||is_note_author::text",'note_id,comment_key'),
    ('ama_author_profile_evidence',"note_id||author_id||md5(coalesce(profile_text,''))||coalesce(source_url,'')",'note_id,author_id'),
    ('entity_named_mentions',"id::text||md5(evidence::text)||coalesce(company_id::text,'')",'id'),
    ('note_company_mentions',"note_id||company_id::text||md5(coalesce(quote,''))",'note_id,company_id,quote'),
    ('entity_review_tasks',"subject_id||input_hash||status||md5(coalesce(result::text,''))",'subject_type,subject_id,kind,input_hash')]:
    if c.execute('select to_regclass(%s) t',(table,)).fetchone()['t']:
     parts.append(c.execute('select md5(string_agg('+expression+",'' order by "+order+')) h from '+table).fetchone()['h'])
   for filename in ('entity_classification_rules.py','entity_people_store.py','entity_classification_store.py','entity_source_discovery.py','entity_review_queue.py','entity_incremental.py','entity_team_profiles.py','entity_product_profiles.py','entity_relationship_review.py','entity_company_reconcile.py'):
    parts.append(hashlib.sha256((s.ROOT/filename).read_bytes()).hexdigest())
   fingerprint=hashlib.sha256(json.dumps(parts).encode()).hexdigest()
   old=c.execute("select * from entity_incremental_state where key='main'").fetchone()
   if old and old['input_hash']==fingerprint and old['status']=='succeeded':return {'status':'cached'}
   c.execute("insert into entity_incremental_state(key,status) values('main','running') on conflict(key) do update set status='running',error=null,updated_at=now()")
  try:
   from entity_source_discovery import run as discover
   from entity_people_store import run as people
   from entity_classification_store import run as companies
   from entity_review_queue import refresh
   from entity_company_reconcile import run as reconcile
   discover();people();companies()
   if reconcile():
    people();companies()
   refresh()
   with s.db() as c:c.execute("update entity_incremental_state set input_hash=%s,status='succeeded',last_success=now(),updated_at=now() where key='main'",(fingerprint,))
   return {'status':'succeeded'}
  except Exception as e:
   with s.db() as c:c.execute("update entity_incremental_state set status='failed',error=%s,updated_at=now() where key='main'",(type(e).__name__+': '+str(e)[:500],))
   raise

def install(app):
 def loop():
  time.sleep(15)
  while True:
   try:tick()
   except Exception as e:print('entity_incremental_error',type(e).__name__,str(e)[:150],flush=True)
   time.sleep(300)
 @app.on_event('startup')
 def start():threading.Thread(target=loop,name='entity-classification',daemon=True).start()
if __name__=='__main__':print(tick())

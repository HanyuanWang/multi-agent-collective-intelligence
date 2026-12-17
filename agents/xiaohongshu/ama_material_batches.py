"""Twenty-note material commits. Collection/OCR only; no fact verification gate."""
import sys,json,hashlib,uuid,time,threading
sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__)))
import pg_store as s
import ama_profiles
import ama_quality
from fastapi import APIRouter,HTTPException
router=APIRouter(prefix='/api/ama/materials')
DDL="""
CREATE TABLE IF NOT EXISTS ama_material_batches(id uuid PRIMARY KEY,created_at timestamptz DEFAULT now(),item_count int NOT NULL,new_count int NOT NULL,updated_count int NOT NULL);
CREATE TABLE IF NOT EXISTS ama_materials(note_id text PRIMARY KEY REFERENCES raw_notes,first_batch_id uuid REFERENCES ama_material_batches,last_batch_id uuid REFERENCES ama_material_batches,content_hash text NOT NULL,collected_at timestamptz,admitted_at timestamptz DEFAULT now(),updated_at timestamptz DEFAULT now(),image_content jsonb NOT NULL,image_status jsonb NOT NULL,verification_status text DEFAULT 'NOT_REQUESTED');
ALTER TABLE ama_material_batches ADD COLUMN IF NOT EXISTS completion_reason text DEFAULT 'BATCH_SIZE_REACHED';
CREATE TABLE IF NOT EXISTS ama_material_batch_items(batch_id uuid REFERENCES ama_material_batches,note_id text REFERENCES raw_notes,operation text,content_hash text,PRIMARY KEY(batch_id,note_id));
"""
def candidates(c):
 return c.execute("""select n.note_id,n.body,n.collected_at,n.payload,n.original_url,m.content_hash previous_hash,
 coalesce((select jsonb_agg(jsonb_build_object('image_id',i.image_id,'image_index',i.image_index,'evidence_id',e.evidence_id,'text',e.evidence_text,'bbox',e.evidence_bbox,'type',e.evidence_type,'confidence',e.extraction_confidence) order by i.image_index,e.reading_order,e.evidence_id) from image_assets i join image_evidence e using(image_id) where i.note_id=n.note_id),'[]'::jsonb) image_content,
 (select jsonb_build_object('observed',count(*),'ocr_complete',count(*) filter(where extraction_status='OCR_COMPLETE'),'failed',count(*) filter(where access_status='FETCH_FAILED')) from image_assets i where i.note_id=n.note_id) image_status
 from raw_notes n left join ama_materials m using(note_id) where length(coalesce(n.body,''))>0 and exists(select 1 from ama_notes a where a.note_id=n.note_id) order by (m.note_id is null) desc,n.collected_at,n.note_id""").fetchall()

def commit_batch(flush=False):
 with s.db() as c:
  if not c.execute("select pg_try_advisory_xact_lock(hashtext('ama_material_batches')) ok").fetchone()['ok']:return {'busy':True}
  pending=[]
  for n in candidates(c):
   if not ama_quality.admit(c,n):continue
   if c.execute("select 1 from ama_notes a join ama_runs r on r.id=a.run_id where a.note_id=%s and a.was_new and r.scope->>'require_source_review'='true' limit 1",(n['note_id'],)).fetchone():
    images=n.get('image_status') or {}
    if images.get('observed',0)!=images.get('ocr_complete',0):continue
   digest=hashlib.sha256(json.dumps([n['body'],n['image_content'],n['image_status']],ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
   if digest!=n['previous_hash']:pending.append((n,digest))
   if len(pending)==20:break
  if not pending:return {'committed':0,'waiting':0}
  reason='MANUAL_TAIL_FLUSH' if flush and len(pending)<20 else 'BATCH_SIZE_REACHED'
  if len(pending)<20 and not flush:
   drained=c.execute("select exists(select 1 from ama_runs where status='accessible_queue_processed_coverage_partial') and not exists(select 1 from ama_tasks where status in ('queued','running')) and not exists(select 1 from ama_runs where status in ('running','blocked')) ok").fetchone()['ok']
   if not drained:return {'committed':0,'waiting':len(pending)}
   reason='ACCESSIBLE_TASKS_DRAINED_PARTIAL_COVERAGE'
  bid=uuid.uuid4();new=sum(not n['previous_hash'] for n,h in pending)
  c.execute('insert into ama_material_batches(id,item_count,new_count,updated_count,completion_reason) values(%s,%s,%s,%s,%s)',(bid,len(pending),new,len(pending)-new,reason))
  for n,h in pending:
   ama_profiles.persist(c,n)
   c.execute("""insert into ama_materials(note_id,first_batch_id,last_batch_id,content_hash,collected_at,image_content,image_status) values(%s,%s,%s,%s,%s,%s,%s) on conflict(note_id) do update set last_batch_id=excluded.last_batch_id,content_hash=excluded.content_hash,image_content=excluded.image_content,image_status=excluded.image_status,updated_at=now()""",(n['note_id'],bid,bid,h,n['collected_at'],s.Jsonb(n['image_content']),s.Jsonb(n['image_status'])))
   c.execute('insert into ama_material_batch_items values(%s,%s,%s,%s)',(bid,n['note_id'],'NEW' if not n['previous_hash'] else 'IMAGE_OR_TEXT_UPDATE',h))
  assert c.execute('select count(*) n from ama_material_batch_items where batch_id=%s',(bid,)).fetchone()['n']==len(pending)
 result={'batch_id':str(bid),'committed':len(pending),'new':new,'updated':len(pending)-new,'completion_reason':reason}
 return result

@router.get('')
def listing(offset:int=0):
 with s.db() as c:
  counts=c.execute("select count(*) admitted,count(*) filter(where (image_status->>'observed')::int=(image_status->>'ocr_complete')::int) observed_images_processed from ama_materials").fetchone()
  batches=c.execute('select * from ama_material_batches order by created_at desc limit 5').fetchall()
  rows=c.execute("select m.*,n.payload->>'title' title,n.original_url,n.published_at,length(n.body) body_length from ama_materials m join raw_notes n using(note_id) order by admitted_at desc,note_id limit 20 offset %s",(max(0,offset),)).fetchall()
  for r in rows:r.pop('image_content',None)
  return {'counts':counts,'batches':batches,'items':rows,'batch_size':20,'verification_required':False}

@router.get('/{note_id}')
def detail(note_id:str):
 with s.db() as c:r=c.execute("select m.*,n.body,n.original_url,n.payload->>'title' title,n.published_at from ama_materials m join raw_notes n using(note_id) where note_id=%s",(note_id,)).fetchone()
 if not r:raise HTTPException(404,'material not admitted')
 return r

def install(app):
 with s.db() as c:
  c.execute(DDL)
  c.execute(ama_quality.DDL)
  c.execute(ama_profiles.DDL)
 app.include_router(router)
 @app.on_event('startup')
 def begin():
  def loop():
   while True:
    try:
     r=commit_batch()
     if r.get('committed'):continue
    except Exception as e:print('ama_material_batch_error',type(e).__name__,str(e)[:160],flush=True)
    time.sleep(30)
  threading.Thread(target=loop,daemon=True).start()

if __name__=='__main__':
 with s.db() as c:
  c.execute(DDL)
  c.execute(ama_quality.DDL)
  c.execute(ama_profiles.DDL)
 results=[]
 while True:
  r=commit_batch()
  if not r.get('committed'):break
  results.append(r)
 print(json.dumps({'batches':results,'tail':r},ensure_ascii=False))

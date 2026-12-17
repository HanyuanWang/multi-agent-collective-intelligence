"""Additive evidence service. Raw OCR is never a verified financial fact."""
import sys,json,hashlib,uuid,time,re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'.multimodal-deps'),str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps')]
import pg_store as s
DDL='''
CREATE TABLE IF NOT EXISTS image_assets(
 image_id uuid PRIMARY KEY,note_id text NOT NULL REFERENCES raw_notes(note_id),image_index int NOT NULL CHECK(image_index>=0),image_url text,image_hash text,image_width int,image_height int,local_path text,access_status text NOT NULL DEFAULT 'UNKNOWN',screening_status text NOT NULL DEFAULT 'PENDING',extraction_status text NOT NULL DEFAULT 'PENDING',category text NOT NULL DEFAULT 'UNCERTAIN',collected_at timestamptz NOT NULL DEFAULT now(),metadata jsonb NOT NULL DEFAULT '{}',UNIQUE(note_id,image_index));
CREATE TABLE IF NOT EXISTS image_processing_cache(image_hash text NOT NULL,engine_version text NOT NULL,result jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(image_hash,engine_version));
CREATE TABLE IF NOT EXISTS image_evidence(evidence_id uuid PRIMARY KEY,image_id uuid NOT NULL REFERENCES image_assets(image_id),evidence_type text NOT NULL,evidence_text text NOT NULL,evidence_bbox jsonb,reading_order int NOT NULL,extraction_confidence double precision,extraction_method text NOT NULL,verification_status text NOT NULL DEFAULT 'UNVERIFIED',metadata jsonb NOT NULL DEFAULT '{}',UNIQUE(image_id,extraction_method,reading_order));
CREATE TABLE IF NOT EXISTS image_stage_jobs(id uuid PRIMARY KEY,note_id text NOT NULL REFERENCES raw_notes(note_id),image_id uuid REFERENCES image_assets(image_id),stage text NOT NULL,status text NOT NULL DEFAULT 'PENDING',attempts int NOT NULL DEFAULT 0,started_at timestamptz,finished_at timestamptz,lease_until timestamptz,error text,output jsonb NOT NULL DEFAULT '{}',UNIQUE(image_id,stage));
CREATE TABLE IF NOT EXISTS image_processing_runs(id uuid PRIMARY KEY,image_id uuid NOT NULL REFERENCES image_assets(image_id),started_at timestamptz NOT NULL DEFAULT now(),finished_at timestamptz,status text,elapsed_seconds double precision,cache_hit boolean NOT NULL DEFAULT false,model_tokens int NOT NULL DEFAULT 0,error text);
'''
def migrate():
 with s.db() as c:c.execute(DDL)
def jid(image,stage):return uuid.uuid5(uuid.NAMESPACE_URL,str(image)+':'+stage)
def register():
 count=0
 with s.db() as c:
  rows=c.execute("select note_id,payload from raw_notes where jsonb_typeof(payload->'images')='array' and jsonb_array_length(payload->'images')>0").fetchall()
  for row in rows:
   for i,im in enumerate(row['payload']['images']):
    if isinstance(im,str):im={'url':im}
    aid=uuid.uuid5(uuid.NAMESPACE_URL,'xhs:'+row['note_id']+':image:'+str(i));rel=(im.get('evidence') or {}).get('path');local=None;access='URL_ONLY';h=None
    if rel:
     candidate=(ROOT/rel).resolve()
     if candidate.is_relative_to((ROOT/'runtime').resolve()) and candidate.is_file():
      h=hashlib.sha256(candidate.read_bytes()).hexdigest()
      expected=(im.get('evidence') or {}).get('sha256')
      if expected and h!=expected:access='HASH_MISMATCH'
      else:local=str(candidate);access='LOCAL_AVAILABLE'
    c.execute('insert into image_assets(image_id,note_id,image_index,image_url,image_hash,local_path,access_status,metadata) values(%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing',(aid,row['note_id'],i,im.get('url'),h,local,access,s.Jsonb({'origin':'existing_authorized_archive','order_basis':'original_payload_array','legacy_material':im})))
    for stage in ('FETCH','IMAGE_SCREEN','IMAGE_EXTRACT','MULTIMODAL_EXTRACT','VERIFY','UPSERT'):
     status='SUCCEEDED' if stage=='FETCH' and access=='LOCAL_AVAILABLE' else 'WAITING_DEPENDENCY' if stage in ('MULTIMODAL_EXTRACT','VERIFY','UPSERT') else 'PENDING'
     c.execute('insert into image_stage_jobs(id,note_id,image_id,stage,status) values(%s,%s,%s,%s,%s) on conflict do nothing',(jid(aid,stage),row['note_id'],aid,stage,status))
    count+=1
 return {'observed_images':count,'notes':len(rows),'images_missing_is_not_zero_images':True}
def classify(blocks,w,h):
 text='\n'.join(b['text'] for b in blocks)
 if re.search('融资汇总|融资一览|项目清单|对比表|比较表|市场规模.{0,8}(图|表)|产业链图|竞争格局图',text):return 'A'
 if re.search(r'架构图|流程图|技术路线图|Benchmark|benchmark|性能对比|消融实验|Figure [0-9]|Table [0-9]',text):return 'B'
 if len(text)>60:return 'C'
 return 'UNCERTAIN' # absence of OCR is not proof of a low-value photo

def process(limit=20,image_ids=None):
 from PIL import Image
 from .ocr_runtime import recognize
 done=[];version='rapidocr-onnx-blocks-v1'
 for _ in range(limit):
  with s.db() as c:
   a=c.execute("select * from image_assets where access_status='LOCAL_AVAILABLE' and (extraction_status in ('PENDING','FAILED') or (extraction_status='RUNNING' and exists(select 1 from image_stage_jobs j where j.image_id=image_assets.image_id and j.stage='IMAGE_EXTRACT' and j.lease_until<now()))) and (%s::uuid[] is null or image_id=any(%s::uuid[])) order by note_id,image_index for update skip locked limit 1",(image_ids,image_ids)).fetchone()
   if not a:break
   c.execute("update image_assets set extraction_status='RUNNING' where image_id=%s",(a['image_id'],))
   c.execute("update image_stage_jobs set status='RUNNING',started_at=now(),lease_until=now()+interval '10 minutes',attempts=attempts+1 where image_id=%s and stage in ('IMAGE_SCREEN','IMAGE_EXTRACT')",(a['image_id'],))
   rid=uuid.uuid4();c.execute('insert into image_processing_runs(id,image_id) values(%s,%s)',(rid,a['image_id']))
  start=time.monotonic();hit=False;model_metrics={'ocr_model_reused':None,'ocr_initialization_seconds':0.0,'ocr_inference_seconds':0.0}
  try:
   path=Path(a['local_path']).resolve();assert path.is_relative_to((ROOT/'runtime').resolve())
   assert hashlib.sha256(path.read_bytes()).hexdigest()==a['image_hash'],'LOCAL_IMAGE_CHANGED'
   with Image.open(path) as im:w,h=im.size;im.verify()
   with s.db() as c:cached=c.execute('select result from image_processing_cache where image_hash=%s and engine_version=%s',(a['image_hash'],version)).fetchone()
   if cached:result=cached['result'];hit=True
   else:
    raw,elapsed,model_metrics=recognize(path);blocks=[{'box':x[0],'text':x[1],'confidence':float(x[2])} for x in raw or []]
    result={'blocks':blocks,'category':classify(blocks,w,h),'width':w,'height':h,'timing':elapsed,'table_status':'NOT_EXTRACTED','chart_status':'NOT_EXTRACTED','diagram_status':'NOT_EXTRACTED','classification_method':'local_ocr_keyword_screen_not_visual_confirmation'}
   with s.db() as c:
    c.execute('insert into image_processing_cache(image_hash,engine_version,result) values(%s,%s,%s) on conflict do nothing',(a['image_hash'],version,s.Jsonb(result)))
    for order,b in enumerate(result['blocks']):
     eid=uuid.uuid5(uuid.NAMESPACE_URL,str(a['image_id'])+':'+version+':'+str(order))
     c.execute('insert into image_evidence(evidence_id,image_id,evidence_type,evidence_text,evidence_bbox,reading_order,extraction_confidence,extraction_method) values(%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing',(eid,a['image_id'],'IMAGE_OCR',b['text'],s.Jsonb(b['box']),order,b['confidence'],version))
    c.execute("update image_assets set image_width=%s,image_height=%s,category=%s,screening_status=%s,extraction_status='OCR_COMPLETE' where image_id=%s",(w,h,result['category'],'NEEDS_REVIEW' if result['category']=='UNCERTAIN' else 'RULE_SCREENED',a['image_id']))
    c.execute("update image_stage_jobs set status='SUCCEEDED',finished_at=now(),lease_until=NULL,output=%s,error=NULL where image_id=%s and stage in ('IMAGE_SCREEN','IMAGE_EXTRACT')",(s.Jsonb({'ocr_blocks':len(result['blocks']),'structure_complete':False,'cache_hit':hit,**model_metrics}),a['image_id']))
    c.execute("update image_processing_runs set status='SUCCEEDED',finished_at=now(),elapsed_seconds=%s,cache_hit=%s where id=%s",(time.monotonic()-start,hit,rid))
    done.append({'image_id':str(a['image_id']),'category':result['category'],'blocks':len(result['blocks']),'cache_hit':hit,**model_metrics})
  except Exception as e:
   with s.db() as c:
    c.execute("update image_assets set extraction_status='FAILED' where image_id=%s",(a['image_id'],))
    c.execute("update image_stage_jobs set status='FAILED',error=%s,finished_at=now(),lease_until=NULL where image_id=%s and stage in ('IMAGE_SCREEN','IMAGE_EXTRACT')",(str(e)[:800],a['image_id']))
    c.execute("update image_processing_runs set status='FAILED',error=%s,finished_at=now(),elapsed_seconds=%s where id=%s",(str(e)[:800],time.monotonic()-start,rid))
   done.append({'image_id':str(a['image_id']),'error':str(e)});break
 return done

def search(query,limit=15):
 limit=max(1,min(int(limit),20));terms=[x for x in re.split(r'\s+',query.strip()) if x][:6]
 if not terms:raise ValueError('query required')
 with s.db() as c:
  rows=c.execute("""select n.note_id,n.payload->>'title' title,n.payload->>'author_nickname' author,n.original_url,n.published_at,n.collected_at,length(coalesce(n.body,''))>0 content_available,(select count(*) from image_evidence e join image_assets a using(image_id) where a.note_id=n.note_id) image_evidence_count from raw_notes n where (coalesce(n.payload->>'title','')||' '||coalesce(n.body,'')) ilike any(%s) or exists(select 1 from image_assets a join image_evidence e using(image_id) where a.note_id=n.note_id and e.evidence_text ilike any(%s)) order by image_evidence_count desc,n.collected_at desc limit %s""",(['%'+t+'%' for t in terms],['%'+t+'%' for t in terms],limit)).fetchall()
  for row in rows:
   row.update(research_topics=[],key_findings=[],verification_status='UNVERIFIED',evidence_items=c.execute("select e.evidence_id,a.image_index,e.evidence_type,left(e.evidence_text,180) evidence_text,e.evidence_bbox,e.verification_status from image_evidence e join image_assets a using(image_id) where a.note_id=%s order by a.image_index,e.reading_order limit 6",(row['note_id'],)).fetchall())
 return {'results':rows,'returned':len(rows),'discovery_executed':False,'scope':'existing_database','image_order':'zero_based'}
def images(note_id):
 with s.db() as c:return c.execute('select image_id,note_id,image_index,image_url,image_hash,image_width,image_height,access_status,screening_status,extraction_status,category,collected_at from image_assets where note_id=%s order by image_index',(note_id,)).fetchall()
def image_evidence(image_id):
 with s.db() as c:return c.execute('select e.*,a.note_id,a.image_index from image_evidence e join image_assets a using(image_id) where image_id=%s order by reading_order',(uuid.UUID(image_id),)).fetchall()
def evidence(eid):
 with s.db() as c:return c.execute('select e.*,a.note_id,a.image_index,a.image_hash from image_evidence e join image_assets a using(image_id) where evidence_id=%s',(uuid.UUID(eid),)).fetchone()
def note(nid):
 with s.db() as c:
  x=c.execute('select note_id,original_url,body,published_at,collected_at,payload->>\'title\' title from raw_notes where note_id=%s',(nid,)).fetchone()
 if x:x['images']=images(nid)
 return x
if __name__=='__main__':
 migrate();print(json.dumps(register(),ensure_ascii=False));print(json.dumps(process(),ensure_ascii=False))

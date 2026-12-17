"""Public image retrieval and bounded, cached local OCR. No session extraction."""
import hashlib,urllib.request,urllib.parse,uuid,time
from pathlib import Path
import pg_store as s

def register_images(task,nid,urls):
 from research_evidence.service import jid
 with s.db() as c:
  for index,url in enumerate(urls):
   aid=uuid.uuid5(uuid.NAMESPACE_URL,'xhs:'+nid+':image:'+str(index))
   c.execute("insert into image_assets(image_id,note_id,image_index,image_url,access_status,metadata) values(%s,%s,%s,%s,'URL_ONLY',%s) on conflict(note_id,image_index) do nothing",(aid,nid,index,url,s.Jsonb({'order_basis':'detail_swiper_dom_unique_order','completeness':'not_proven','origin':'authorized_visible_note'})))
   for stage in ['FETCH','IMAGE_SCREEN','IMAGE_EXTRACT']:
    c.execute('insert into image_stage_jobs(id,note_id,image_id,stage) values(%s,%s,%s,%s) on conflict do nothing',(jid(aid,stage),nid,aid,stage))
   count=c.execute("select count(*) n from daily_lead_tasks where day=%s and kind='ocr' and status<>'deferred_backlog'",(task['day'],)).fetchone()['n']
   if count<task['budgets']['ocr']:
    c.execute("insert into daily_lead_tasks(id,day,kind,target) values(%s,%s,'ocr',%s) on conflict do nothing",(uuid.uuid4(),task['day'],str(aid)))

def allowed(url):
 u=urllib.parse.urlsplit(url);host=(u.hostname or '').lower()
 return u.scheme=='https' and (host.endswith('.xhscdn.com') or host.endswith('.xiaohongshu.com')) and not u.username and u.port in (None,443)

class SafeRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,req,fp,code,msg,headers,newurl):
  if not allowed(newurl):raise ValueError('IMAGE_REDIRECT_NOT_ALLOWED')
  return super().redirect_request(req,fp,code,msg,headers,newurl)

def run_image(task):
 from research_evidence import service
 with s.db() as c:a=c.execute('select * from image_assets where image_id=%s',(uuid.UUID(task['target']),)).fetchone()
 if a['extraction_status']=='OCR_COMPLETE':return {'ocr_cache_reused':1,'ocr_processed':0}
 start=time.monotonic()
 if a['access_status']!='LOCAL_AVAILABLE':
  if not allowed(a['image_url']):raise ValueError('PUBLIC_IMAGE_URL_NOT_ALLOWED')
  try:
   with urllib.request.build_opener(SafeRedirect()).open(a['image_url'],timeout=20) as response:
    if not response.headers.get_content_type().startswith('image/'):raise ValueError('IMAGE_CONTENT_TYPE_INVALID')
    content=response.read(12*1024*1024+1)
   if len(content)>12*1024*1024:raise ValueError('IMAGE_SIZE_BUDGET_EXCEEDED')
   from PIL import Image
   import io
   with Image.open(io.BytesIO(content)) as im:
    w,h=im.size
    if w*h>40_000_000:raise ValueError('IMAGE_PIXEL_BUDGET_EXCEEDED')
    im.verify()
   digest=hashlib.sha256(content).hexdigest();folder=s.ROOT/'runtime'/'daily-image-cache';folder.mkdir(exist_ok=True)
   path=folder/(digest+'.image')
   if not path.exists():path.write_bytes(content)
   with s.db() as c:
    c.execute("update image_assets set image_hash=%s,local_path=%s,access_status='LOCAL_AVAILABLE',image_width=%s,image_height=%s where image_id=%s",(digest,str(path),w,h,a['image_id']))
    c.execute("update image_stage_jobs set status='SUCCEEDED',finished_at=now() where image_id=%s and stage='FETCH'",(a['image_id'],))
  except Exception as e:
   with s.db() as c:
    c.execute("update image_assets set access_status='FETCH_FAILED' where image_id=%s",(a['image_id'],))
    c.execute("update image_stage_jobs set status='FAILED',error=%s,finished_at=now() where image_id=%s and stage='FETCH'",(type(e).__name__+':'+str(e)[:200],a['image_id']))
   raise
 results=service.process(limit=1,image_ids=[a['image_id']])
 if not results or results[0].get('error'):raise RuntimeError('OCR_FAILED:'+str(results)[:300])
 from daily_lead_tables import save
 table_status=save(a['image_id'])
 from daily_leads import save_score
 with s.db() as c:save_score(c,c.execute('select * from raw_notes where note_id=%s',(a['note_id'],)).fetchone())
 return {'ocr_processed':1,'ocr_cache_reused':int(results[0].get('cache_hit',False)),'ocr_blocks':results[0].get('blocks',0),'ocr_category':results[0].get('category'),'ocr_seconds':time.monotonic()-start,'ocr_external_cost':0,'table_structure':table_status,**{k:results[0].get(k) for k in ('ocr_model_reused','ocr_initialization_seconds','ocr_inference_seconds')}}

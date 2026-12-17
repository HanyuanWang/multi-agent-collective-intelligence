"""Read-only image evidence routes for the existing workbench."""
import uuid,hashlib
from pathlib import Path
from fastapi import APIRouter,HTTPException,Query
from fastapi.responses import Response
from . import service as s
from PIL import Image
router=APIRouter()
def uid(v):
 try:return uuid.UUID(v)
 except ValueError:raise HTTPException(400,'图片ID格式不正确')
@router.get('/api/research/xhs/gallery')
def gallery(q:str=Query('',max_length=300),limit:int=Query(20,ge=1,le=50)):
 words=q.strip().split()[:8];patterns=['%'+w.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%' for w in words]
 with s.s.db() as c:
  stats=c.execute("select count(*) images,count(distinct note_id) notes,count(*) filter(where extraction_status='OCR_COMPLETE') ocr_complete from image_assets").fetchone()
  rows=c.execute("""select n.note_id,n.payload->>'title' title,n.payload->>'author_nickname' author,n.original_url,n.published_at,count(a.image_id) image_count from raw_notes n join image_assets a using(note_id) where %s or (coalesce(n.payload->>'title','')||' '||coalesce(n.body,'')) ilike any(%s) or exists(select 1 from image_assets z join image_evidence e using(image_id) where z.note_id=n.note_id and e.evidence_text ilike any(%s)) group by n.note_id order by n.collected_at desc limit %s""",(not words,patterns,patterns,limit)).fetchall()
 return {'stats':stats,'results':rows,'limit':limit,'scope':'已保存图片；未保存图片的笔记不等于没有图片'}
@router.get('/api/research/xhs/gallery/notes/{note_id}')
def detail(note_id:str):
 n=s.note(note_id)
 if not n:raise HTTPException(404,'笔记不存在')
 return n
@router.get('/api/research/xhs/gallery/images/{image_id}')
def image_detail(image_id:str):
 iid=uid(image_id)
 with s.s.db() as c:
  a=c.execute('select image_id,note_id,image_index,image_width,image_height,access_status,extraction_status,screening_status,category from image_assets where image_id=%s',(iid,)).fetchone()
  if not a:raise HTTPException(404,'图片不存在')
  blocks=s.image_evidence(image_id)
  claims=c.execute('select * from multimodal_candidate_claims where image_id=%s order by created_at',(iid,)).fetchall()
  for cl in claims:
   cl['verification_attempts']=c.execute("select v.status,v.evidence_level,v.conclusion,v.created_at,vs.url,vs.title from image_claim_verification_attempts v left join lateral jsonb_array_elements_text(v.source_ids) ids(sid) on true left join verification_sources vs on vs.id=ids.sid::uuid where v.claim_id=%s order by v.created_at desc",(cl['claim_id'],)).fetchall()
 return {'image':a,'blocks':blocks,'claims':claims}
@router.get('/api/research/xhs/gallery/images/{image_id}/original')
def original(image_id:str):
 with s.s.db() as c:a=c.execute('select local_path,image_hash,access_status from image_assets where image_id=%s',(uid(image_id),)).fetchone()
 if not a:raise HTTPException(404,'图片不存在')
 if a['access_status']!='LOCAL_AVAILABLE' or not a['local_path']:raise HTTPException(409,'原图未保存或不可访问')
 p=Path(a['local_path']).resolve()
 if not p.is_relative_to((s.ROOT/'runtime').resolve()) or not p.is_file():raise HTTPException(404,'原图文件缺失')
 if p.stat().st_size>15000000:raise HTTPException(413,'原图超出读取限制')
 data=p.read_bytes()
 if hashlib.sha256(data).hexdigest()!=a['image_hash']:raise HTTPException(409,'原图哈希不一致，暂停展示')
 with Image.open(p) as im:kind=im.format
 media={'JPEG':'image/jpeg','PNG':'image/png','WEBP':'image/webp','GIF':'image/gif'}.get(kind)
 if not media:raise HTTPException(415,'图片格式不支持')
 return Response(data,media_type=media,headers={'X-Content-Type-Options':'nosniff','Cache-Control':'private, max-age=3600','ETag':'"'+a['image_hash']+'"'})
@router.get('/image-research-ui.js')
def script():return Response((s.ROOT/'research_evidence/image-ui.js').read_text(encoding='utf-8'),media_type='application/javascript')

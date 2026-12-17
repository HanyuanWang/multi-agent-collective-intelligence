from fastapi import FastAPI,HTTPException
from pydantic import BaseModel,Field
import service
app=FastAPI(title='Xiaohongshu Research Evidence Service',version='0.1.0')
class Search(BaseModel):
 query:str=Field(min_length=1,max_length=300)
 limit:int=Field(default=15,ge=1,le=20)
@app.post('/api/research/xhs/search')
def search(p:Search):return service.search(p.query,p.limit)
@app.get('/api/research/xhs/notes/{note_id}')
def note(note_id:str):
 result=service.note(note_id)
 if not result:raise HTTPException(404)
 return result
@app.get('/api/research/xhs/notes/{note_id}/images')
def images(note_id:str):return service.images(note_id)
@app.get('/api/research/xhs/evidence/{evidence_id}')
def evidence(evidence_id:str):
 try:result=service.evidence(evidence_id)
 except ValueError:raise HTTPException(400,'Invalid evidence ID')
 if not result:raise HTTPException(404)
 return result
@app.get('/api/research/xhs/images/{image_id}/evidence')
def image_evidence(image_id:str):
 try:return service.image_evidence(image_id)
 except ValueError:raise HTTPException(400,'Invalid image ID')
@app.post('/api/research/xhs/refresh')
def refresh():return {'registration':service.register(),'status':'REGISTERED_NOT_PROCESSED','discovery_executed':False}

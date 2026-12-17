import json,uuid
from pathlib import Path
import pg_store as s
from pipeline import archive
root=Path(__file__).resolve().parent
p=json.loads((root/'runtime/browser-note-visual.json').read_text(encoding='utf-8'))
p['visual_evidence']=archive('visual_transcription',p['images'][1])
result=s.store(p)
with s.db() as c:
 cid=None
 # Idempotent candidate association, with exact image-location evidence.
 evidence=c.execute("SELECT id FROM evidence_records WHERE note_id=%s AND locator='image:1' AND quote=%s",(p['note_id'],'项目：蓝之炭')).fetchone()
 if not evidence:
  cid=uuid.uuid4();eid=uuid.uuid4()
  c.execute("INSERT INTO companies(id,name,sector,status) VALUES(%s,%s,%s,'candidate')",(cid,'蓝之炭','大模型／图像生成'))
  c.execute('INSERT INTO company_aliases(company_id,alias) VALUES(%s,%s)',(cid,'蓝之炭'))
  c.execute("INSERT INTO evidence_records(id,note_id,locator,quote,asset_hash,verification_status) VALUES(%s,%s,'image:1',%s,%s,'unverified')",(eid,p['note_id'],'项目：蓝之炭',p['images'][1]['evidence']['sha256']))
  c.execute("INSERT INTO technology_events(id,company_id,kind,description,evidence_id) VALUES(%s,%s,'company_candidate','图片项目标签：蓝之炭；尚未核实法人主体',%s)",(uuid.uuid4(),cid,eid))
  c.execute("INSERT INTO verification_tasks(id,kind,subject_id,reason,evidence_id) VALUES(%s,'company_identity',%s,'核验项目名、法人主体及官网；图片标签不足以确认企业身份',%s)",(uuid.uuid4(),str(cid),eid))
  c.execute("UPDATE investment_events SET company_id=%s WHERE evidence_id IN (SELECT id FROM evidence_records WHERE note_id=%s AND locator='image:1') AND company_id IS NULL",(cid,p['note_id']))
 # Link every OCR/visual image evidence to immutable image bytes.
 c.execute("UPDATE evidence_records SET asset_hash=%s WHERE note_id=%s AND locator='image:1'",(p['images'][1]['evidence']['sha256'],p['note_id']))
 c.execute("INSERT INTO job_logs(status,detail) VALUES('partial',%s)",('Browser DOM detail stored; 8 images obtained; image:1 partial visual transcription; publication year unknown; no official verification',))
 counts={t:c.execute('SELECT count(*) AS n FROM '+t).fetchone()['n'] for t in ['raw_notes','companies','investment_events','evidence_records','verification_tasks']}
report={'result':result,'counts':counts,'images_obtained':8,'images_partially_visually_transcribed':1,'auto_ocr_complete':False,'publication_year_known':False,'verified_funding':False}
(root/'runtime/browser-e2e-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False))

import sys,json
from pathlib import Path
root=Path(__file__).resolve().parent
if not json.loads((root/'collection-policy.json').read_text(encoding='utf-8-sig')).get('image_ocr',False):raise SystemExit('OCR_DISABLED_TEXT_ONLY')
sys.path.insert(0,str(root/'.vendor'))
from rapidocr_onnxruntime import RapidOCR
engine=RapidOCR()
p=json.loads((root/'runtime/browser-note-enriched.json').read_text(encoding='utf-8'))
for i,im in enumerate(p['images']):
 if im.get('fetch_status')!='obtained':continue
 try:
  blocks,_=engine(str(root/im['evidence']['path']))
  im['ocr_blocks']=[{'box':b[0],'text':b[1],'confidence':float(b[2])} for b in blocks or []]
  im['ocr_text']='\n'.join(b['text'] for b in im['ocr_blocks']);im['ocr_status']='obtained'
  print(i,im['ocr_text'][:2400],flush=True)
 except Exception as e:im['ocr_status']='failed';im['ocr_error']=str(e)
(root/'runtime/browser-note-ocr.json').write_text(json.dumps(p,ensure_ascii=False,indent=2),encoding='utf-8')

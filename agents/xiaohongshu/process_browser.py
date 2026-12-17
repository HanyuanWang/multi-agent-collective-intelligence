import json
from pathlib import Path
from pipeline import fetch_image,archive
root=Path(__file__).resolve().parent
p=json.loads((root/'runtime/browser-note-6acf13ed.json').read_text(encoding='utf-8'))
p['dom_evidence']=archive('browser_dom',p)
for i,im in enumerate(p['images']):
 try:im['evidence']=fetch_image(im['url']);im['fetch_status']='obtained';print(i,'obtained',flush=True)
 except Exception as e:im['fetch_status']='blocked';im['error']=str(e);print(i,type(e).__name__,flush=True)
(root/'runtime/browser-note-enriched.json').write_text(json.dumps(p,ensure_ascii=False,indent=2),encoding='utf-8')

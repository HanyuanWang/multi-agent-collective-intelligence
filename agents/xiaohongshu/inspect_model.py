import sys,json,urllib.request
from pathlib import Path
root=Path(__file__).resolve().parent
sys.path[:0]=[str(root.parent/'.local-deps'),str(root.parent)]
from chatgpt_auth import SESSION
st=SESSION.status();print(json.dumps({k:st[k] for k in ['connected','ready','model','persisted']},ensure_ascii=False))
from dotenv import dotenv_values
cfg=dotenv_values(root/'.env')
print(json.dumps({'xhs_local_model_configured':bool(cfg.get('XHS_LOCAL_MODEL') and cfg.get('XHS_LOCAL_MODEL_URL'))}))
for url in ['http://127.0.0.1:11434/api/tags','http://127.0.0.1:1234/v1/models']:
 try:
  with urllib.request.urlopen(url,timeout=2) as r:d=json.load(r)
  print(json.dumps({'url':url,'models':d},ensure_ascii=False))
 except Exception as e:print(json.dumps({'url':url,'status':type(e).__name__}))

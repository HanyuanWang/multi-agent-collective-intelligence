import sys,time,json
from pathlib import Path
ROOT=Path(__file__).resolve().parent
from author_worker_lifecycle import Lifetime
lifetime=Lifetime(ROOT/'data/service/author_collection.lock')
if not lifetime.acquire():
 print(json.dumps({'event':'author_worker_duplicate_exit'}),flush=True)
 sys.exit(0)
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT/'.vendor'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import author_batch
last_seed=0
while lifetime.parent_alive():
 item=None
 try:
  if time.time()-last_seed>3600:
   print(json.dumps(author_batch.seed()),flush=True);author_batch.structured_refresh();last_seed=time.time()
  item=author_batch.collect_one()
  if item:print(json.dumps(item,ensure_ascii=False),flush=True)
 except Exception as e:print(json.dumps({'error':str(e)[:300]}),flush=True)
 time.sleep(10 if item else 60)

print(json.dumps({'event':'author_worker_parent_exited'}),flush=True)
lifetime.close()

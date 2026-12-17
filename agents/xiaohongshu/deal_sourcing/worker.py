"""Low-token local projection worker. Does not invoke a model or fetch platform content."""
import sys,socket,time,json,datetime
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from deal_sourcing import service as s

def tick():
 result=s.sync();result['jobs']=s.process_jobs();return result

if __name__=='__main__':
 guard=socket.socket()
 try:guard.bind(('127.0.0.1',18789));guard.listen(1)
 except OSError:raise SystemExit('Project worker already running')
 while True:
  try:result=tick()
  except Exception as exc:result={'error':type(exc).__name__+':'+str(exc)[:500]}
  print(json.dumps({'at':datetime.datetime.now().isoformat(),**result},ensure_ascii=False),flush=True)
  time.sleep(60)

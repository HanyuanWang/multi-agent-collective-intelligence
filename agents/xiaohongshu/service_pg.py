"""Supervise API and collector independently with a localhost singleton socket."""
import subprocess,sys,time,socket,json,os,datetime
from pathlib import Path
root=Path(__file__).resolve().parent
runtime=root/'runtime';runtime.mkdir(exist_ok=True)
def record(status,**data):
 with (runtime/'service.log').open('a',encoding='utf-8') as f:f.write(json.dumps({'at':datetime.datetime.now().isoformat(),'status':status,**data})+'\n')
guard=socket.socket()
try:
 if sys.platform=='win32':guard.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
 guard.bind(('127.0.0.1',18778));guard.listen(1)
except OSError:
 record('already_running');raise SystemExit(0)
children={};streams={};attempts={}
def start(file):
 if file not in streams:streams[file]=(runtime/(file+'.log')).open('a',encoding='utf-8')
 p=subprocess.Popen([sys.executable,'-u','-B',str(root/file)],cwd=root,stdout=streams[file],stderr=streams[file]);children[file]=p
 record('child_started',file=file,pid=p.pid)
try:
 record('service_started',pid=os.getpid())
 for file in ['api.py','worker.py','model_worker.py']:start(file)
 while True:
  for file,p in list(children.items()):
   if p.poll() is not None:
    attempts[file]=attempts.get(file,0)+1;record('child_exited',file=file,code=p.returncode,attempt=attempts[file])
    time.sleep(min(60,attempts[file]*5));start(file)
  time.sleep(5)
finally:
 for p in children.values():
  if p.poll() is None:p.terminate()
 for f in streams.values():f.close()
 guard.close()

"""Supervise only the XHS API. Never starts legacy collectors or other projects."""
import socket,time,subprocess,sys,json,datetime
from pathlib import Path
root=Path(__file__).resolve().parent
guard=socket.socket();guard.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
try:guard.bind(('127.0.0.1',18793));guard.listen(1)
except OSError:raise SystemExit(0)
log=root/'runtime'/'daily-leads-host.log'
while True:
 try:
  with socket.create_connection(('127.0.0.1',18777),timeout=2):pass
 except OSError:
  with (root/'runtime'/'daily-leads-api.log').open('a',encoding='utf-8') as out:
   p=subprocess.Popen([sys.executable,'-X','utf8','-u','-B',str(root/'api.py')],cwd=root,stdout=out,stderr=out,creationflags=subprocess.CREATE_NO_WINDOW)
  with log.open('a',encoding='utf-8') as f:f.write(json.dumps({'time':datetime.datetime.now().isoformat(),'action':'start_xhs_api_only','pid':p.pid})+'\n')
 time.sleep(30)

"""Alpha派 本机 OAuth 入口：在工作台点一次按钮即可完成授权。

凭据只写入 runtime/alphapai-lite/credentials.dpapi（Windows DPAPI 加密，仅当前
Windows 用户可解）。浏览器回调落在本机 127.0.0.1，因此该入口只适用于
agent 与浏览器在同一台机器的场景。
"""
import json,os,subprocess,sys,threading,time
from fastapi import APIRouter
import wi_db

ALPHA_DIR=wi_db.ROOT/'runtime'/'alphapai-lite'
ALPHA_STATUS=ALPHA_DIR/'status.json'
ALPHA_CREDS=ALPHA_DIR/'credentials.dpapi'
ALPHA_URL_FILE=ALPHA_DIR/'authorization-url.txt'
AUTH_LOCK=threading.Lock()
AUTH={'proc':None,'started_at':0.0,'url':''}
AUTH_WINDOW=900
router=APIRouter(prefix='/api/split')


def _status_file():
 try:return json.loads(ALPHA_STATUS.read_text('utf-8'))
 except Exception:return {}


def _phase():
 st=_status_file();proc=AUTH['proc'];alive=bool(proc and proc.poll() is None)
 started=float(st.get('started_at') or AUTH['started_at'] or 0)
 creds=ALPHA_CREDS.exists()
 if alive and time.time()-started<AUTH_WINDOW:
  return 'WAITING',st,creds,started,alive
 if creds:
  return ('CONNECTED' if st.get('status')=='AUTHORIZED' else 'CONNECTED_STALE'),st,creds,started,alive
 if st.get('status')=='FAILED':
  return 'FAILED',st,creds,started,alive
 return 'DISCONNECTED',st,creds,started,alive


@router.get('/alpha-auth')
def alpha_auth_state():
 phase,st,creds,started,alive=_phase()
 return {'phase':phase,'credential_present':creds,'status':st.get('status') or '',
         'error':st.get('error') or '','started_at':started or None,
         'authorize_url':(AUTH['url'] if alive else ''),'can_authorize':not alive}


@router.post('/alpha-auth')
def alpha_auth_start():
 with AUTH_LOCK:
  proc=AUTH['proc']
  if proc and proc.poll() is None:
   try:proc.terminate()
   except Exception:pass
   deadline=time.time()+3
   while proc.poll() is None and time.time()<deadline:time.sleep(0.1)
   if proc.poll() is None:
    try:proc.kill()
    except Exception:pass
   AUTH['url']=''
  started=time.time();env=dict(os.environ)
  env['ALPHA_NO_BROWSER']='1';env['PYTHONIOENCODING']='utf-8'
  flags=getattr(subprocess,'CREATE_NO_WINDOW',0) if os.name=='nt' else 0
  AUTH['proc']=subprocess.Popen([sys.executable,'-B',str(ALPHA_DIR/'oauth_connection.py'),'login'],
   cwd=str(ALPHA_DIR),env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)
  AUTH['started_at']=started;AUTH['url']=''
 url=''
 deadline=time.time()+8
 while time.time()<deadline:
  try:
   if ALPHA_URL_FILE.stat().st_mtime>=started-2:
    url=ALPHA_URL_FILE.read_text('utf-8').strip()
    if url.startswith('https://'):break
  except OSError:pass
  time.sleep(0.2)
 AUTH['url']=url if url.startswith('https://') else ''
 if not AUTH['url']:
  alive=AUTH['proc'].poll() is None
  return {'phase':'WAITING' if alive else 'FAILED','authorize_url':'',
          'message':'授权链接尚未生成，请稍后再点一次'}
 return {'phase':'WAITING','authorize_url':AUTH['url'],
         'message':'已生成授权链接，请在新页面用讯兔账号登录并同意'}

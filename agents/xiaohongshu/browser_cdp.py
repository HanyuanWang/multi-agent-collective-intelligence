"""Local CDP only. Normal page navigation/visible DOM, no cookies or request signing."""
import json,time,urllib.request,urllib.parse,socket
import websocket
from pathlib import Path
HOME_FILE=Path(__file__).resolve().parent/'runtime/browser-home.json'
# Loopback CDP must not traverse system HTTP proxies.
_LOCAL_HTTP=urllib.request.build_opener(urllib.request.ProxyHandler({}))

BASE='http://127.0.0.1:9228'
_LAST_NAV=0.0
class BrowserBlocked(RuntimeError):pass
class CDP:
 def __init__(self,tab=None):
  try:
   if tab is None:
    req=urllib.request.Request(BASE+'/json/new?about:blank',method='PUT')
    with _LOCAL_HTTP.open(req,timeout=15) as r:tab=json.load(r)
   self.tab=tab;self.ws=websocket.create_connection(tab['webSocketDebuggerUrl'],timeout=30,suppress_origin=True,http_no_proxy=['127.0.0.1','localhost']);self.seq=0
  except Exception as e:raise BrowserBlocked('BROWSER_DISCONNECTED: '+type(e).__name__) from e
 def call(self,method,params=None):
  self.seq+=1;seq=self.seq;self.ws.send(json.dumps({'id':seq,'method':method,'params':params or {}}))
  while True:
   r=json.loads(self.ws.recv())
   if r.get('id')==seq:
    if r.get('error'):raise RuntimeError(str(r['error']))
    return r.get('result',{})
 def evaluate(self,expression):
  r=self.call('Runtime.evaluate',{'expression':expression,'returnByValue':True,'awaitPromise':True})
  if r.get('exceptionDetails'):raise RuntimeError('BROWSER_SCRIPT_ERROR')
  return r.get('result',{}).get('value')
 def navigate(self,url,wait_selector=None):
  from urllib.parse import urlsplit
  if urlsplit(url).hostname not in ['www.xiaohongshu.com','www.rednote.com']:raise ValueError('Only official XHS navigation permitted')
  global _LAST_NAV
  remaining=8-(time.monotonic()-_LAST_NAV)
  if remaining>0:time.sleep(remaining)
  self.call('Page.navigate',{'url':url});_LAST_NAV=time.monotonic()
  time.sleep(5) # Wait for normal site hydration before evaluating transient login overlays.
  until=time.monotonic()+30
  while time.monotonic()<until:
   state=self.evaluate("(()=>({url:location.href,text:document.body?.innerText?.slice(0,2000)||'',ready:document.readyState,notes:!!document.querySelector('#detail-desc,section.note-item'),login:[...document.querySelectorAll('.login-container,.login-modal')].some(e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden')}))()") or {}
   self.check(state)
   if state.get('ready') in ['interactive','complete'] and (not wait_selector or self.evaluate('!!document.querySelector('+json.dumps(wait_selector)+')')):return
   time.sleep(1)
  raise TimeoutError('VISIBLE_CONTENT_TIMEOUT')
 @staticmethod
 def check(state):
  url=state.get('url','');text=state.get('text','')
  if any(x in url for x in ['/captcha','/website-login','/security']):raise BrowserBlocked('CAPTCHA_OR_SECURITY_CHECK: complete verification in dedicated browser')
  if not state.get('notes') and any(x in text for x in ['访问频繁','访问受限','IP存在风险','安全验证','请完成验证']):raise BrowserBlocked('ACCESS_RESTRICTED: platform check, no automatic retry')
  if state.get('login'):raise BrowserBlocked('LOGIN_REQUIRED: '+urllib.parse.urlsplit(url).netloc+urllib.parse.urlsplit(url).path+'; sign in normally')
 def close(self):
  self.ws.close()
  try:_LOCAL_HTTP.open(BASE+'/json/close/'+self.tab['id'],timeout=3).close()
  except Exception:pass
 def detach(self):
  # Release the websocket only: probing must never close the user's page,
  # otherwise a single-tab window quits as soon as the probe finishes.
  try:self.ws.close()
  except Exception:pass

def probe():
 try:
  with _LOCAL_HTTP.open(BASE+'/json/list',timeout=15) as r:tabs=json.load(r)
  # 只认国内站：rednote.com 是国际站，登录态与国内站不通用，
  # 把它当候选会让"已登录"永远判不出来。
  candidates=[t for t in tabs if t.get('type')=='page' and urllib.parse.urlsplit(t.get('url','')).hostname=='www.xiaohongshu.com']
  if any(any(x in urllib.parse.urlsplit(t.get('url','')).path for x in ['/captcha','/website-login','/security']) for t in candidates):return {'status':'blocked','reason':'CAPTCHA_OR_SECURITY_CHECK: official verification tab present'}
  try:preferred=json.loads(HOME_FILE.read_text(encoding='utf-8')).get('id')
  except (OSError,ValueError):preferred=None
  candidates.sort(key=lambda t:-1 if t.get('id')==preferred else 0 if urllib.parse.urlsplit(t.get('url','')).path in ['/','/explore','/livelist'] else 1)
  if not candidates:
   redirected=[t for t in tabs if t.get('type')=='page' and urllib.parse.urlsplit(t.get('url','')).hostname=='www.rednote.com']
   if redirected:return {'status':'region_redirect','reason':'REGION_REDIRECT: only www.rednote.com (international) pages present; overseas exit IP'}
   return {'status':'login_required','reason':'Open dedicated browser and sign in'}
  failures=[]
  for tab in candidates[:3]:
   c=None
   try:
    c=CDP(tab);c.ws.settimeout(12)
    c.call('Page.bringToFront') # Normal UI activation, no navigation or lifecycle override.
    st=c.evaluate("(()=>({url:location.href,text:document.body?.innerText?.slice(0,1500)||'',notes:!!document.querySelector('#detail-desc,section.note-item'),login:[...document.querySelectorAll('.login-container,.login-modal')].some(e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden'),signed:[...document.querySelectorAll('a,li,div,span')].some(e=>e.getClientRects().length&&(e.innerText||'').trim()==='我')}))()")
    if not isinstance(st,dict):raise RuntimeError('VISIBLE_STATE_UNAVAILABLE')
    CDP.check(st)
    if st.get('signed'):
     HOME_FILE.write_text(json.dumps({'id':tab['id']}),encoding='utf-8')
     return {'status':'ready','reason':None}
    # Missing navigation alone can be a blank/waking renderer. An actual login
    # overlay is handled by CDP.check and must not fall through to another tab.
    failures.append('VISIBLE_SESSION_UNCONFIRMED')
   except BrowserBlocked as e:
    if not str(e).startswith('BROWSER_DISCONNECTED:'):return {'status':'blocked','reason':str(e)}
    failures.append(type(e).__name__)
   except Exception as e:failures.append(type(e).__name__)
   finally:
    if c:c.ws.close()
  return {'status':'disconnected','reason':'No responsive existing tab: '+','.join(failures)}
 except BrowserBlocked as e:return {'status':'blocked','reason':str(e)}
 except Exception as e:return {'status':'disconnected','reason':type(e).__name__}
def probe_manual_resume():
 """A healthy homepage cannot override an unresolved challenge in another tab."""
 try:
  with _LOCAL_HTTP.open(BASE+'/json/list',timeout=15) as r:tabs=json.load(r)
  for tab in tabs:
   url=urllib.parse.urlsplit(tab.get('url',''))
   if tab.get('type')=='page' and url.hostname in ['www.xiaohongshu.com','www.rednote.com'] and any(x in url.path for x in ['/captcha','/website-login','/security']):
    return {'status':'blocked','reason':'CAPTCHA_OR_SECURITY_CHECK: verification tab still present; complete official verification'}
  return probe()
 except Exception as e:return {'status':'disconnected','reason':type(e).__name__}

if __name__=='__main__':print(json.dumps(probe_manual_resume(),ensure_ascii=False))

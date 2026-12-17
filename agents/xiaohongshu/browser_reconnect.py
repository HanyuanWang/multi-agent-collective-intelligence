"""Click-triggered transport recovery using the original dedicated browser profile."""
import threading,time,subprocess,json,os,urllib.request
from pathlib import Path
import pg_store as s

# Loopback CDP must not traverse system HTTP proxies.
_LOCAL_HTTP=urllib.request.build_opener(urllib.request.ProxyHandler({}))

def transport(error):return 'BROWSER_DISCONNECTED' in (error or '')

def _launch_via_wmi(chrome,profile,port=9228):
 """Windows：交给 WMI 服务创建进程。

 直接 subprocess.Popen 的浏览器是当前服务进程的子进程，如果服务跑在受限作业对象里
 （例如被上层守护/沙箱托管），请求结束时会连带被回收，表现为「窗口一闪就没了」。
 WMI 创建出来的进程挂在 WmiPrvSE 下，不受这层作业对象约束。
 失败返回 None，由调用方回落到普通 Popen。
 """
 if os.name!='nt':return None
 # --no-proxy-server 是硬要求：本机开着系统代理（127.0.0.1:12000）时，
 # Chrome 默认走代理出境，小红书会把境外 IP 302 到国际站 www.rednote.com，
 # 而登录态只在 www.xiaohongshu.com 域下，于是每次点发送都要求重新登录。
 cmd='"%s" --remote-debugging-port=%d --remote-debugging-address=127.0.0.1 --user-data-dir="%s" --no-first-run --no-proxy-server https://www.xiaohongshu.com/explore'%(chrome,port,profile)
 script=("Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine='%s'} "
         "| ConvertTo-Json -Compress"%cmd.replace("'","''"))
 try:
  p=subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command',script],
                   capture_output=True,text=True,timeout=45)
  data=json.loads((p.stdout or '').strip() or '{}')
  if int(data.get('ReturnValue',1))==0:return int(data.get('ProcessId') or 0)
 except Exception:return None
 return None

def launch_original_browser():
 try:
  with _LOCAL_HTTP.open('http://127.0.0.1:9228/json/version',timeout=2):return False
 except Exception:pass
 paths=[Path(os.environ.get(k,''))/'Google/Chrome/Application/chrome.exe' for k in ('ProgramFiles','ProgramFiles(x86)')]
 chrome=next((p for p in paths if p.is_file()),None)
 if not chrome:raise RuntimeError('CHROME_EXECUTABLE_NOT_FOUND')
 profile=s.ROOT/'runtime'/'browser-profile'
 if _launch_via_wmi(str(chrome),str(profile)):return True
 subprocess.Popen([str(chrome),'--remote-debugging-port=9228','--remote-debugging-address=127.0.0.1','--user-data-dir='+str(profile),'--no-first-run','https://www.xiaohongshu.com/explore'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
 return True

def recover(day,manual=False):
 from browser_cdp import probe_manual_resume
 from browser_executor import browser_status
 with s.db() as lock:
  if not lock.execute("select pg_try_advisory_lock(hashtext('daily_lead_worker')) ok").fetchone()['ok']:return {'status':'busy'}
  with s.db() as c:
   c.execute('''create table if not exists browser_reconnect_attempts(id bigserial primary key,day date,started_at timestamptz default now(),finished_at timestamptz,status text,result jsonb)''')
   run=c.execute('select status,error from daily_lead_runs where day=%s',(day,)).fetchone()
   state=c.execute('select status,reason from browser_state where id=1').fetchone()
   if not manual and run and run['status'] not in ('queued','running','blocked'):return {'status':'daily_budget_finished'}
   if not manual and run and run['status']=='blocked' and not transport(run['error']):return {'status':'manual_verification_required'}
   if not manual and state and state['status'] in ('blocked','login_required') and not transport(state['reason']):return {'status':'manual_verification_required'}
   if c.execute("select 1 from browser_reconnect_attempts where started_at>now()-interval '60 seconds'").fetchone():return {'status':'cooldown'}
   aid=c.execute("insert into browser_reconnect_attempts(day,status) values(%s,'running') returning id",(day,)).fetchone()['id']
  try:
   result=probe_manual_resume();launched=False
   if result['status']=='disconnected':
    # Use the existing D-drive profile; no cookie copying, process killing or
    # security-page dismissal. Hidden startup avoids flashing a shell window.
    launched=launch_original_browser()
    for _ in range(5):
     time.sleep(2);result=probe_manual_resume()
     if result['status']!='disconnected':break
   if manual and result.get('status')=='login_required' and result.get('reason')=='Open dedicated browser and sign in':
    from browser_cdp import CDP
    home=CDP()
    try:
     home.call('Page.navigate',{'url':'https://www.xiaohongshu.com/explore'})
     home.call('Page.bringToFront')
    finally:home.ws.close()
    result['reason']='LOGIN_REQUIRED: 请在已打开的专用浏览器完成登录，再点击检查登录'
   result['browser_launch_requested']=launched
   if result['status']=='disconnected':result['reason']='BROWSER_DISCONNECTED: '+(result.get('reason') or 'transport unavailable')
   if result['status']=='ready':
    browser_status('ready')
    with s.db() as c:
     c.execute("update daily_lead_tasks set status='queued',attempts=greatest(attempts-1,0),lease_until=null,finished_at=null,error=null where day=%s and status='blocked' and (error like '%%BROWSER_DISCONNECTED%%' or error like '%%LOGIN_REQUIRED%%' or error like '%%CAPTCHA_OR_SECURITY_CHECK%%' or error like '%%ACCESS_RESTRICTED%%')",(day,))
     c.execute("update daily_lead_runs set status='queued',error=null where day=%s and status='blocked' and (error like '%%BROWSER_DISCONNECTED%%' or error like '%%LOGIN_REQUIRED%%' or error like '%%CAPTCHA_OR_SECURITY_CHECK%%' or error like '%%ACCESS_RESTRICTED%%')",(day,))
     c.execute("update agent_alerts set resolved_at=now() where resolved_at is null and kind='disconnected'")
   else:
    browser_status(result['status'],result.get('reason'))
    with s.db() as c:
     c.execute("update daily_lead_runs set status='blocked',error=%s where day=%s and status in ('queued','running','blocked')",(result.get('reason') or result['status'],day))
  except Exception as e:result={'status':'disconnected','reason':type(e).__name__+': '+str(e)[:160]}
  with s.db() as c:c.execute('update browser_reconnect_attempts set finished_at=now(),status=%s,result=%s where id=%s',(result['status'],s.Jsonb(result),aid))
  return result

def schedule(day,manual=True):
 def work():
  try:
   for _ in range(5):
    if recover(day,manual=manual).get('status')!='busy':return
    time.sleep(2)
  except Exception as e:print('browser_reconnect_error',type(e).__name__,flush=True)
 threading.Thread(target=work,name='xhs-browser-reconnect',daemon=True).start()
 return {'status':'checking','message':'正在检查专用浏览器；连接断开时自动拉起并续接今日任务。'}


def connection_state():
 """Transport check only: polling never navigates or brings a browser to front."""
 try:
  with _LOCAL_HTTP.open('http://127.0.0.1:9228/json/version',timeout=2) as r:
   connected=bool(json.load(r).get('webSocketDebuggerUrl'))
 except Exception:connected=False
 with s.db() as c:state=c.execute('select status,reason,updated_at from browser_state where id=1').fetchone()
 return {'connected':connected,'status':(state or {}).get('status','unknown') if connected else 'disconnected','reason':(state or {}).get('reason'),'checked_at':(state or {}).get('updated_at'),'login_basis':'last_visible_page_check' if connected else 'transport_disconnected'}

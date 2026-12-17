"""Read only visible public navigation in existing dedicated-browser tabs."""
import json,urllib.request,urllib.parse,sys
sys.stdout.reconfigure(encoding='utf-8')
from browser_cdp import CDP,BASE
with urllib.request.urlopen(BASE+'/json/list',timeout=5) as r:tabs=json.load(r)
for tab in [t for t in tabs if t.get('type')=='page' and urllib.parse.urlsplit(t.get('url','')).hostname=='www.xiaohongshu.com' and urllib.parse.urlsplit(t.get('url','')).path in ['/explore','/livelist','/search_result']][:3]:
 page=None
 try:
  page=CDP(tab);page.ws.settimeout(4);page.call('Page.bringToFront')
  value=page.evaluate("({path:location.pathname,ready:document.readyState,text:document.body?.innerText?.slice(0,600),nav:[...document.querySelectorAll('a')].map(a=>a.innerText.trim()).filter(x=>x==='我'||x==='登录'||x==='发现'||x==='消息')})")
  print(json.dumps({'id':tab['id'],'visible':value},ensure_ascii=False),flush=True)
 except Exception as e:print(json.dumps({'id':tab['id'],'error':type(e).__name__}),flush=True)
 finally:
  if page:page.ws.close()

import json,urllib.request
from browser_cdp import CDP,BASE
with urllib.request.urlopen(BASE+'/json/list') as r:tabs=json.load(r)
for tab in tabs:
 if tab.get('type')=='page' and any(x in tab.get('url','') for x in ['xiaohongshu.com','rednote.com']):
  c=CDP(tab)
  try:print(json.dumps(c.evaluate("({url:location.origin+location.pathname,title:document.title,login:[...document.querySelectorAll('.login-container,.login-modal')].map(e=>({class:e.className,visible:!!e.getClientRects().length,text:e.innerText.slice(0,250)})),nav:[...document.querySelectorAll('a')].filter(a=>['我','登录'].includes(a.innerText.trim())).map(a=>a.innerText)})"),ensure_ascii=False))
  finally:c.ws.close()

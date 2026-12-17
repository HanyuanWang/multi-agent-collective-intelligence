import json
import pg_store as s
from browser_cdp import CDP,BrowserBlocked
with s.db() as c:j=c.execute("SELECT target FROM collection_jobs WHERE status='blocked' AND kind='detail' AND blocked_reason LIKE 'LOGIN_%' ORDER BY started_at DESC LIMIT 1").fetchone()
if j:
 page=CDP()
 try:
  try:page.navigate(j['target'],'#detail-desc')
  except BrowserBlocked as e:print('Preserved note verification tab:',str(e),flush=True)
  print(json.dumps(page.evaluate("({url:location.origin+location.pathname,title:document.querySelector('#detail-title')?.innerText,bodyAvailable:!!document.querySelector('#detail-desc'),login:[...document.querySelectorAll('.login-modal,.login-container')].map(e=>({class:e.className,visible:!!e.getClientRects().length,text:e.innerText.slice(0,220)}))})"),ensure_ascii=False))
 finally:page.ws.close()

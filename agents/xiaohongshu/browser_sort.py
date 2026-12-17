"""Select platform-provided newest sort through ordinary visible UI when available."""
import time

def newest(page):
 box=page.evaluate("(()=>{const es=[...document.querySelectorAll('button,span,div')].filter(e=>e.getClientRects().length&&e.innerText?.trim()==='筛选');const e=es.sort((a,b)=>a.children.length-b.children.length)[0];if(!e)return null;const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
 if not box:return 'platform_default_sort'
 page.call('Input.dispatchMouseEvent',{'type':'mouseMoved',**box});time.sleep(1)
 target=page.evaluate("(()=>{const es=[...document.querySelectorAll('button,span,div')].filter(e=>e.getClientRects().length&&e.innerText?.trim()==='最新');const e=es.sort((a,b)=>a.children.length-b.children.length)[0];if(!e)return null;const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
 if not target:return 'platform_default_sort'
 for type in ['mousePressed','mouseReleased']:page.call('Input.dispatchMouseEvent',{'type':type,'button':'left','clickCount':1,**target})
 # A click is not proof that results have refreshed. Keep uncertainty explicit.
 time.sleep(1);return 'newest_requested_refresh_unconfirmed'

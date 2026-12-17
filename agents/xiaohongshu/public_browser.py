"""Anonymous public-document renderer for local TLS/HTML transport failures only.
No login state, proxies, fingerprint changes or certificate bypasses. HTTP restrictions stop reads.
"""
import json,time,urllib.request
from urllib.parse import urlsplit
import pg_store as s
from public_verify import valid_public_url,public_source_requires_verification,PublicFetchRestricted

BASE='http://127.0.0.1:9231'
def fetch(url,wait_text=None):
    valid_public_url(url)
    import websocket
    req=urllib.request.Request(BASE+'/json/new?about:blank',method='PUT')
    with urllib.request.urlopen(req,timeout=4) as r:tab=json.load(r)
    ws=websocket.create_connection(tab['webSocketDebuggerUrl'],timeout=8,suppress_origin=True)
    seq=0
    def call(method,params=None):
        nonlocal seq
        seq+=1;target=seq;ws.send(json.dumps({'id':target,'method':method,'params':params or {}}))
        while True:
            row=json.loads(ws.recv())
            if row.get('id')==target:
                if row.get('error'):raise RuntimeError('PUBLIC_BROWSER_PROTOCOL_ERROR')
                return row.get('result',{})
    try:
        call('Page.enable');call('Page.navigate',{'url':url})
        for attempt in range(24 if wait_text else 12):
            time.sleep(1)
            result=call('Runtime.evaluate',{'expression':"(()=>({url:location.href,title:document.title,ready:document.readyState,text:document.body?.innerText||'',status:performance.getEntriesByType('navigation')[0]?.responseStatus}))()",'returnByValue':True})
            data=result.get('result',{}).get('value') or {}
            if data.get('url','about:blank')=='about:blank':continue
            if data.get('url','').startswith('chrome-error:'):raise RuntimeError('PUBLIC_BROWSER_NETWORK_ERROR')
            valid_public_url(data['url'])
            if data.get('status') in (401,403,429):raise PublicFetchRestricted('HTTP_'+str(data['status']))
            if public_source_requires_verification(data.get('title',''),data.get('text','')):raise PublicFetchRestricted('PUBLIC_SOURCE_VERIFICATION_REQUIRED')
            if data.get('ready')=='complete' and len(data.get('text',''))>100 and (not wait_text or wait_text.casefold() in data.get('text','').casefold()):
                return data.get('title') or url,data['text'],None
        raise TimeoutError('PUBLIC_BROWSER_VISIBLE_TEXT_TIMEOUT')
    finally:
        ws.close()
        try:urllib.request.urlopen(BASE+'/json/close/'+tab['id'],timeout=2).close()
        except Exception:pass

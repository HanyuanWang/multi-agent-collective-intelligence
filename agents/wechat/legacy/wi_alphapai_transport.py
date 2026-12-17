"""Windows Schannel Streamable HTTP transport; bounded calls and no automatic replay."""
import asyncio,json
from types import SimpleNamespace

def error_detail(exc):
    seen=set();parts=[]
    def visit(e):
        if id(e) in seen:return
        seen.add(id(e))
        from wi_channels import sanitize
        parts.append(type(e).__name__+': '+sanitize(str(e))[:300])
        for child in getattr(e,'exceptions',[]):visit(child)
        cause=e.__cause__ or e.__context__
        if cause:visit(cause)
    visit(exc)
    return ' | '.join(parts)[-1200:]

def call_sync(resource,token,tool,args):
    import subprocess,os
    session=None;protocol='2025-03-26'
    def quote(value):return '"'+value.replace('\\','\\\\').replace('"','\\"').replace('\n','\\n').replace('\r','\\r')+'"'
    def send(method,params,rid=None):
        nonlocal session
        headers={'Authorization':'Bearer '+token,'Content-Type':'application/json','Accept':'application/json, text/event-stream','MCP-Protocol-Version':protocol}
        if session:headers['Mcp-Session-Id']=session
        payload={'jsonrpc':'2.0','method':method,'params':params}
        if rid is not None:payload['id']=rid
        config=['silent','show-error','include','max-time = 35','connect-timeout = 15','request = "POST"','url = '+quote(resource),'data = '+quote(json.dumps(payload))]
        config += ['header = '+quote(k+': '+v) for k,v in headers.items()]
        # Credentials travel over stdin, never command-line, files, or logs.
        exe=os.path.join(os.environ.get('SystemRoot',r'C:\Windows'),'System32','curl.exe')
        proc=subprocess.run([exe,'--disable','--config','-'],input='\n'.join(config),capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=40,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if proc.returncode:raise RuntimeError('MCP Schannel transport exit='+str(proc.returncode)+'; request not replayed')
        raw=proc.stdout.replace('\r\n','\n')
        if len(raw)>12000000:raise RuntimeError('MCP response too large')
        if not raw.startswith('HTTP/'):raise RuntimeError('MCP invalid HTTP response')
        while raw.startswith('HTTP/'):
            head,sep,raw=raw.partition('\n\n')
            code=int(head.splitlines()[0].split()[1]);h={}
            for line in head.splitlines()[1:]:
                if ':' in line:
                    k,v=line.split(':',1);h[k.lower()]=v.strip()
            if code!=100 and not raw.startswith('HTTP/'):break
        if not 200<=code<300:raise RuntimeError('HTTP '+str(code)+'; retry_after='+h.get('retry-after','unspecified')+'; request not replayed')
        session=h.get('mcp-session-id') or session
        if rid is None:return None
        if 'text/event-stream' in h.get('content-type',''):
            messages=[]
            for event in raw.split('\n\n'):
                lines=[line[5:].lstrip() for line in event.splitlines() if line.startswith('data:')]
                if lines:messages.append(json.loads('\n'.join(lines)))
            found=[m for m in messages if m.get('id')==rid]
            if not found:raise RuntimeError('MCP missing response ID')
            message=found[-1]
        else:message=json.loads(raw)
        if message.get('id')!=rid:raise RuntimeError('MCP response ID mismatch')
        if 'error' in message:raise RuntimeError('MCP RPC error code='+str(message['error'].get('code')))
        return message['result']
    init=send('initialize',{'protocolVersion':protocol,'capabilities':{},'clientInfo':{'name':'yanxu-alphapai','version':'1.1'}},1)
    protocol=init.get('protocolVersion',protocol)
    send('notifications/initialized',{})
    result=send('tools/call',{'name':tool,'arguments':args},2)
    return SimpleNamespace(isError=result.get('isError',False),content=[SimpleNamespace(**c) for c in result.get('content',[])])

async def call(resource,token,tool,args):
    try:return await asyncio.to_thread(call_sync,resource,token,tool,args)
    except Exception as e:raise RuntimeError(error_detail(e)) from None

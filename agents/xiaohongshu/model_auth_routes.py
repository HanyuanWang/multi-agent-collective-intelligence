"""Official OAuth UI and auditable callback status; never log codes or tokens."""
import json,time,sys
from html import escape
from fastapi import Request
from fastapi.responses import HTMLResponse

def session(store):
 sys.path.insert(0,str(store.ROOT.parent))
 from chatgpt_auth import SESSION
 return SESSION

def install_model_auth(app,store):
 def audit(status,detail):
  with store.db() as c:c.execute('INSERT INTO job_logs(status,detail) VALUES(%s,%s)',(status,json.dumps(detail,ensure_ascii=False)))
 @app.get('/api/model/status')
 def status():
  current=session(store);state=current.status()
  if not state.get('ready'):current.restore();state=current.status()
  pending=current.pending
  remaining=max(0,int(pending['expires']-time.time())) if pending else 0
  return dict({k:state[k] for k in ['connected','ready','model','message','persisted']},pending_authorization=remaining>0,authorization_seconds_remaining=remaining)
 @app.post('/api/model/authorize')
 def authorize():
  url=session(store).begin(18777)
  audit('model_auth_started',{'callback_port':18777,'expires_in_seconds':600})
  return {'url':url}
 @app.post('/api/model/models')
 def models():
  try:session(store).load_models()
  except Exception as exc:
   from fastapi import HTTPException
   raise HTTPException(409,str(exc) if isinstance(exc,ValueError) else '模型目录读取失败，可稍后重试')
  return status()
 @app.get('/auth/callback',response_class=HTMLResponse)
 def callback(request:Request):
  current=session(store)
  try:
   current.finish({k:request.query_params.getlist(k) for k in request.query_params})
  except Exception as exc:
   detail=str(exc) if isinstance(exc,ValueError) else '授权回调处理失败：'+type(exc).__name__
   audit('model_auth_callback_failed',{'reason':detail})
   return HTMLResponse('<html><meta charset="utf-8"><h2>授权尚未完成</h2><p>'+escape(detail)+'</p><a href="/model/connect">返回连接页，重新发起</a></html>',status_code=400,headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
  try:
   current.load_models();ready=current.status()['ready']
   audit('model_auth_callback_completed',{'model_ready':ready})
   message='模型已就绪，授权已加密保存；后台会自动恢复待复核正文。' if ready else '账号授权已保存，模型目录尚未就绪。'
  except Exception as exc:
   message='账号已授权，但模型目录尚未读取成功。请在连接页点击重试读取模型。'
   audit('model_auth_models_pending',{'error_type':type(exc).__name__})
  return HTMLResponse('<html><meta charset="utf-8"><h2>'+message+'</h2><a href="/model/connect">查看实时模型状态</a> · <a href="/">返回工作台</a></html>',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
 @app.get('/model/connect',response_class=HTMLResponse)
 def connect():
  return HTMLResponse('''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>研序 · 模型连接</title><main><h1>模型连接</h1><p>点击时才生成有效期10分钟的官方授权链接。请完成后返回本页，以“模型已就绪”为准。</p><p id="status">检查中…</p><button id="connect" data-oai-siwc-button>Continue with ChatGPT</button><button id="models">重试读取模型</button><p>授权后仅处理已获准的公开笔记正文。Qovia停用、不充值。</p><a href="/">返回小红书工作台</a></main><script>
const label=document.querySelector('#status');
async function check(){try{const r=await fetch('/api/model/status');if(!r.ok)throw Error('状态服务暂不可用');const d=await r.json();label.textContent=d.ready?'模型已就绪：'+d.model:d.connected?'账号已授权，等待读取可用模型':d.pending_authorization?'等待官方授权回调，剩余 '+d.authorization_seconds_remaining+' 秒':'尚未连接模型；请点击 Continue with ChatGPT';}catch(e){label.textContent=e.message}}
document.querySelector('#connect').onclick=async()=>{try{const r=await fetch('/api/model/authorize',{method:'POST'});if(!r.ok)throw Error('无法发起授权');const d=await r.json();location.assign(d.url)}catch(e){label.textContent=e.message}};
document.querySelector('#models').onclick=async()=>{try{const r=await fetch('/api/model/models',{method:'POST'});if(!r.ok){const d=await r.json();throw Error(d.detail)}await check()}catch(e){label.textContent=e.message}};check();setInterval(check,5000);
</script></html>''',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})

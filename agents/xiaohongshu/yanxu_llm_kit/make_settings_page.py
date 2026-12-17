"""Generate a self-contained model-settings page for an agent."""
import sys
from pathlib import Path

TEMPLATE = '''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI 模型设置 · {agent}</title>
<style>
:root{{--bg:#f7f7f5;--ink:#1c1c1c;--muted:#767676;--line:#e6e6e6;--accent:#1f3d33;--wash:#eef3ef}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:14px "Segoe UI","Microsoft YaHei",sans-serif}}
main{{max-width:960px;margin:0 auto;padding:38px 24px 70px}}a{{color:var(--accent)}}h1{{font-size:28px;letter-spacing:-1px;margin:6px 0 12px}}h2{{font-size:16px;margin:0 0 16px}}
.crumb{{font-size:12px;color:var(--muted)}}.lede{{color:#4a4a4a;line-height:1.75;margin:0 0 24px;max-width:760px}}
.card{{background:#fff;border:1px solid var(--line);border-radius:12px;padding:22px 24px;margin:16px 0}}
.presets{{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px}}.preset{{border:1px solid var(--line);background:#fff;border-radius:7px;padding:8px 12px;cursor:pointer}}
.preset.on{{border-color:var(--accent);background:var(--wash);color:var(--accent);font-weight:600}}
label{{display:block;font-size:12px;color:var(--muted);margin-bottom:12px}}input,select{{display:block;width:100%;margin-top:6px;padding:9px 11px;border:1px solid var(--line);border-radius:7px;background:#fff;color:var(--ink)}}
.row{{display:grid;grid-template-columns:1fr 1fr;gap:14px}}.key-wrap{{display:flex;gap:8px}}.key-wrap input{{flex:1}}
.actions{{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:8px}}
button{{border:1px solid var(--line);background:#fff;border-radius:7px;padding:9px 14px;cursor:pointer}}button.primary{{background:var(--accent);border-color:var(--accent);color:#fff}}
button:disabled{{opacity:.55;cursor:default}}.notice{{margin-top:12px;font-size:13px;line-height:1.6;min-height:1em}}.notice.ok{{color:#1d7a4f}}.notice.bad{{color:#b23b2e}}
.badge{{display:inline-block;font-size:12px;padding:5px 10px;border-radius:20px;background:#eef1ee;color:#666}}.badge.ok{{background:#e4f3ea;color:#1d7a4f}}.badge.bad{{background:#fbe9e6;color:#b23b2e}}
.stats{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:14px 0}}.stat{{background:#fff;border:1px solid var(--line);border-radius:9px;padding:14px}}.stat span{{display:block;font-size:12px;color:var(--muted)}}.stat b{{font-size:22px;font-weight:600}}
.auto-state{{background:var(--wash);border-radius:8px;padding:12px 14px;line-height:1.7}}.switch-label{{display:flex;align-items:center;gap:8px;color:var(--ink)}}.switch-label input{{width:auto;margin:0}}
.hint,.caption{{color:var(--muted);font-size:12px;line-height:1.7}}
@media(max-width:720px){{.row,.stats{{grid-template-columns:1fr}}}}
</style></head><body><main>
<div class="crumb"><a href="{home}">{agent}</a> · AI 模型设置</div>
<h1>AI 模型设置</h1>
<p class="lede">填写你自己的模型 API Key，按内嵌规则从内容中抽取企业与赛道。密钥经 Windows DPAPI 加密后只保存在本机，不上传、不回显；识别结果必须命中正文原文才入库。</p>
<div id="ready" class="badge">检查中</div>
<section class="card"><h2>1 · 选择服务商</h2><div class="presets" id="presets"></div></section>
<section class="card"><h2>2 · 填写密钥与模型</h2><form id="form" autocomplete="off">
<label>API Key<div class="key-wrap"><input name="api_key" type="password" placeholder="sk-..."><button type="button" id="toggle">显示</button></div></label>
<div class="row"><label>接口地址 Base URL<input name="base_url" required placeholder="https://api.deepseek.com/v1"></label><label>模型名称<input name="model" required placeholder="deepseek-chat"></label></div>
<div class="row"><label>请求协议<select name="protocol"><option value="openai-chat-json">OpenAI 兼容 · JSON 模式（推荐）</option><option value="openai-chat">OpenAI 兼容 · 提示词约束 JSON</option><option value="openai-responses">OpenAI Responses</option></select></label><label>服务商标识<input name="provider" value="openai-compatible"></label></div>
<div class="actions"><button type="submit" class="primary">保存配置</button><button type="button" id="test">测试连接</button><a href="{home}">返回工作台</a></div>
<div id="message" class="notice"></div></form></section>
<section class="card"><h2>3 · 自动提取</h2><div class="auto-state" id="auto-state">读取中…</div>
<div class="actions" style="margin-top:12px"><label class="switch-label"><input type="checkbox" id="auto-enabled"> 启用自动提取</label><label style="margin:0">每轮篇数<input id="auto-batch" type="number" min="1" max="20" value="5" style="width:80px;margin-top:0"></label><button type="button" class="primary" id="auto-save">保存自动设置</button></div>
<p class="hint">开启后后台每 60 秒检查新内容，按每日调用上限与失败熔断保护额度；同一份正文版本不会重复计费。</p></section>
</main><script>
const API='{prefix}',HOME='{home}';
const PRESETS=[['DeepSeek','https://api.deepseek.com/v1','deepseek-chat','deepseek'],['千问 DashScope','https://dashscope.aliyuncs.com/compatible-mode/v1','qwen-plus','dashscope'],['Kimi','https://api.moonshot.cn/v1','moonshot-v1-8k','moonshot'],['智谱','https://open.bigmodel.cn/api/paas/v4','glm-4','zhipu'],['硅基流动','https://api.siliconflow.cn/v1','Qwen/Qwen2.5-7B-Instruct','siliconflow'],['OpenAI','https://api.openai.com/v1','gpt-4o-mini','openai']];
const $=s=>document.querySelector(s),form=$('#form'),msg=$('#message');
function say(t,k){{msg.textContent=t;msg.className='notice'+(k?' '+k:'')}}
async function req(path,opts){{const o=Object.assign({{}},opts);o.headers=Object.assign({{'X-Local-Request':'1'}},(opts&&opts.headers)||{{}});const r=await fetch(API+path,o);let d={{}};try{{d=await r.json()}}catch(e){{}}if(!r.ok)throw new Error(typeof d.detail==='string'?d.detail:'请求失败 '+r.status);return d}}
function presets(){{$('#presets').innerHTML=PRESETS.map((p,i)=>'<button type="button" class="preset" data-i="'+i+'">'+p[0]+'</button>').join('');}}
$('#presets').onclick=e=>{{const b=e.target.closest('.preset');if(!b)return;const p=PRESETS[+b.dataset.i];form.base_url.value=p[1];form.model.value=p[2];form.provider.value=p[3];document.querySelectorAll('.preset').forEach(x=>x.classList.toggle('on',x===b));}};
$('#toggle').onclick=()=>{{form.api_key.type=form.api_key.type==='password'?'text':'password';$('#toggle').textContent=form.api_key.type==='password'?'显示':'隐藏';}};
async function ready(){{try{{const c=await req('/model-settings');form.base_url.value=c.base_url||'';form.model.value=c.model||'';form.provider.value=c.provider||'';form.protocol.value=c.protocol||'openai-chat-json';$('#ready').textContent=c.api_key_configured?'模型已配置':'未配置 API Key';$('#ready').className='badge '+(c.api_key_configured?'ok':'bad');$('#key-status')&&$('#key-status').remove();return c}}catch(e){{say(e.message,'bad');return null}}}}
form.onsubmit=async e=>{{e.preventDefault();const data=Object.fromEntries(new FormData(form));if(!data.api_key)delete data.api_key;say('保存中…');try{{await req('/model-settings',{{method:'PUT',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(data)}});say('配置已保存，密钥已加密。','ok');ready();}}catch(x){{say(x.message,'bad')}}}};
$('#test').onclick=async()=>{{say('正在调用模型…');try{{const r=await req('/ai-extract/test',{{method:'POST'}});say('连接成功：'+JSON.stringify(r.result),'ok');ready();}}catch(x){{say(x.message,'bad')}}}};
async function autoState(){{try{{const [s,a]=await Promise.all([req('/ai-extract/status'),req('/ai-extract/auto')]);$('#auto-state').innerHTML='<b>'+(a.enabled?'自动提取已开启':'自动提取未开启')+'</b> · 待提取 '+(s.pending_articles||0)+' 条 · 今日已调用 '+(s.today?.calls||0)+' / '+(s.daily_call_limit||0)+' 次'+(a.last_error?'<br>上轮错误：'+a.last_error:'');$('#auto-enabled').checked=!!a.enabled;$('#auto-batch').value=a.batch||5;}}catch(x){{$('#auto-state').textContent=x.message}}}}
$('#auto-save').onclick=async()=>{{try{{const r=await req('/ai-extract/auto',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{enabled:$('#auto-enabled').checked,batch:+$('#auto-batch').value}})}});say('自动设置已保存：'+(r.enabled?'已开启':'已关闭'),'ok');autoState();}}catch(x){{say(x.message,'bad')}}}};
presets();ready().then(autoState);
</script></body></html>
'''


def write(path, agent, home, prefix):
    text = TEMPLATE.format(agent=agent, home=home, prefix=prefix)
    Path(path).write_text(text, encoding="utf-8")
    print("wrote", path, len(text))


if __name__ == "__main__":
    target, agent, home, prefix = sys.argv[1:5]
    write(target, agent, home, prefix)

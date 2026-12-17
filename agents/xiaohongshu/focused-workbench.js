(()=>{
const el=(t,text)=>{const e=document.createElement(t);if(text!==undefined)e.textContent=text;return e};
const css=el('style');css.textContent=`body.focused main:not(#focused-workbench){display:none}body:not(.focused) #focused-workbench{display:none}#focused-workbench{max-width:1500px}#focused-workbench .filters{display:flex;gap:10px;flex-wrap:wrap;margin:20px 0}#focused-workbench input,#focused-workbench select{padding:10px;border:1px solid #d5ddd2;border-radius:7px}#focused-workbench .tags{display:flex;gap:8px;flex-wrap:wrap;margin:18px 0}#focused-workbench .tags button[aria-pressed=true]{background:#3e5a40;color:white}#focused-workbench td{vertical-align:top;overflow-wrap:anywhere}#focused-workbench td p{font-size:13px;line-height:1.65}#focused-workbench td:first-child{width:18%}#focused-workbench .pager{display:flex;gap:14px;align-items:center;margin:20px 0}#focus-detail{max-width:900px;width:90vw;border:1px solid #ddd;border-radius:12px;padding:24px}#focus-detail::backdrop{background:#17261c88}#focus-detail pre{white-space:pre-wrap;line-height:1.8}#focus-detail img{max-width:100%;max-height:500px;object-fit:contain}`;document.head.append(css);
const sideNav=document.querySelector('#nav');
if(sideNav){
 for(const label of ['融资字段核验','AI行业研究','图片研究资料']){const b=[...sideNav.querySelectorAll('button')].find(x=>x.textContent.includes(label));if(b)b.remove()}
 sideNav.querySelectorAll('button').forEach(b=>{
  let sp=b.querySelector('span');if(!sp){sp=el('span');b.prepend(sp)}
  if(!sp.textContent.trim()){const tn=[...b.childNodes].find(n=>n.nodeType===3&&n.textContent.trim());if(tn){const m=tn.textContent.match(/^\s*([^\u4e00-\u9fa5A-Za-z0-9]+)\s*/);if(m){sp.textContent=m[1].trim();tn.textContent=tn.textContent.slice(m[0].length)}}}
 });
 const order=[['href','/coverage'],['href','/model-settings'],['href','/accounts'],['href','/entities'],['href','/outreach']];
 let cursor=null;
 for(const [kind,val] of order){
  let n;
  if(kind==='view')n=sideNav.querySelector('button[data-view="'+val+'"]');
  else if(kind==='href')n=sideNav.querySelector('a[href="'+val+'"]');
  else n=[...sideNav.querySelectorAll('button')].find(b=>b.textContent.includes(val));
  if(!n)continue;
  if(cursor)cursor.after(n);else sideNav.prepend(n);
  cursor=n;
 }

}
const root=el('main');root.id='focused-workbench';document.body.append(root);const _qp=new URLSearchParams(location.search);document.body.classList.add('focused');
root.innerHTML=`<header class="topline"><span class="eyebrow">研序 / AI 创业线索</span><span>每日发现 · 全库检索</span></header><div class="heading"><div><h1>Agent 工作台</h1><p>内置关键词库按优先级轮转覆盖创业、团队、融资、高校与技术方向；点一次自动拉起专用浏览器逐条采集入库。</p></div></div><section class="agent-box"><button class="primary" id="fw-run">拉起浏览器并采集今日线索</button> <button class="quiet" id="fw-refresh">刷新进度</button><button class="quiet" id="fw-connect">检查登录 / 连接浏览器</button><p id="fw-connection" role="status">正在读取浏览器连接状态…</p><p id="fw-receipt" role="status"></p><p id="fw-progress" role="status"></p><p class="hint">逐条读取、提取并入库，确认提交后继续下一条；图片文字按额度补充。今天采集不等于今天发布。</p><details><summary>查看任务与失败原因</summary><pre id="fw-log" style="white-space:pre-wrap"></pre></details></section><section class="agent-box" id="fw-touch-box"><div style="margin:0 0 12px"><h2 style="margin:0;font-size:19px">触达发送</h2><p style="margin:6px 0 0">点一次按钮，agent 自己挑对象、自己发：个人号优先，企业库只发官方号，按今日额度与条间隔逐条发，关掉页面也会继续。</p></div><button class="primary" id="fw-send">一键发送结构化私信</button> <button class="quiet" id="fw-send-stop" disabled>停止</button><p id="fw-send-status" role="status">点击开始</p><details open><summary>发送日志</summary><pre id="fw-send-log" style="white-space:pre-wrap;max-height:240px;overflow:auto;margin:8px 0 0"></pre></details></section><section class="panel"><div class="panel-head"><h2>线索库</h2><span id="fw-count"></span></div><div style="padding:0 24px"><div class="tags" id="fw-tags"></div><form class="filters" id="fw-form"><input id="fw-q" aria-label="搜索线索" placeholder="搜索人物、公司、产品或正文"><select id="fw-scope" aria-label="资料范围"><option value="body">已取得正文</option><option value="ama">已整理高质量AMA</option><option value="all">全部原始记录</option></select><select id="fw-period" aria-label="日期范围"><option value="all">全部日期</option><option value="published_today">今天发布</option><option value="collected_today">今天采集</option></select><button class="quiet">检索</button></form><p class="caption">标签数字为全库正文统计；AMA只展示已整理资料。其余标签依据原文匹配。清北创业为同篇共现线索，不代表背景或融资事实已核实。</p><div class="table-scroll" id="fw-list"></div><div class="pager"><button class="quiet" id="fw-prev">上一页</button><span id="fw-page"></span><button class="quiet" id="fw-next">下一页</button></div></div></section>`;
const $=id=>root.querySelector('#fw-'+id);let offset=0,tag='',seq=0;const api=async(url,options)=>{let r=await fetch(url,options);if(!r.ok)throw Error('请求失败 '+r.status+': '+await r.text());return r.json()};
const cleanFields=values=>{const xs=[...new Set((values||[]).map(x=>(x.text||x.url||'').split('\n').filter(l=>!l.trim().startsWith('#')).join('\n').trim()).filter(Boolean))];const norm=s=>s.replace(/\s+/g,'');return xs.filter((x,i)=>!xs.some((y,j)=>j!==i&&norm(y).length>norm(x).length&&norm(y).includes(norm(x))))};
const dialog=el('dialog');dialog.id='focus-detail';document.body.append(dialog);
async function detail(id){dialog.replaceChildren(el('p','正在读取资料…'));dialog.showModal();try{const n=await api('/api/workbench/notes/'+encodeURIComponent(id));dialog.replaceChildren();let close=el('button','关闭');close.className='quiet';close.onclick=()=>dialog.close();dialog.append(close,el('h2',n.payload.title||id),el('p','采集日期：'+n.collected_at),el('pre',n.body||'正文尚未取得'));let a=el('a','查看原始笔记');try{let u=new URL(n.original_url);if(u.protocol==='https:'){a.href=u.href;a.target='_blank';a.rel='noopener noreferrer'}}catch{}dialog.append(a);let bio=el('details');bio.append(el('summary','人物／项目结构化字段与原文定位'),el('pre',JSON.stringify(n.structured,null,2)));dialog.append(bio);for(const im of n.images){let d=el('details');d.append(el('summary','图片 '+(im.image_index+1)+' · '+im.extraction_status));let image=el('img');image.loading='lazy';image.alt='原始笔记图片';image.src='/api/research/xhs/gallery/images/'+im.image_id+'/original';d.append(image,el('pre',im.ocr||'图片文字尚未取得'));dialog.append(d)}}catch(e){dialog.replaceChildren(el('p',e.message));let b=el('button','关闭');b.onclick=()=>dialog.close();dialog.append(b)}}
async function load(){const request=++seq;$('count').textContent='正在查询…';try{let p=new URLSearchParams({q:$('q').value,tag,offset,limit:30,scope:$('scope').value,period:$('period').value});let r=await api('/api/workbench/library?'+p);if(request!==seq)return;$('count').textContent=r.total+' 条匹配资料';$('tags').replaceChildren();for(const f of [{label:'全部',count:null},...r.facets]){let b=el('button',f.label+(f.count===null?'':' '+f.count));b.className='quiet';b.setAttribute('aria-pressed',String((tag||'全部')===f.label));b.onclick=()=>{tag=f.label==='全部'?'':f.label;offset=0;load()};$('tags').append(b)}let table=el('table'),head=el('tr');for(let h of ['姓名 / 公开账号','单位、职位（原文）','履历 / 教育','项目及方向','来源、日期与证据'])head.append(el('th',h));table.append(head);for(const n of r.items){let tr=el('tr'),td=el('td'),s=n.structured||{},b=el('button',s.name||s.public_handle||n.author||'未披露姓名');b.className='quiet';b.onclick=()=>detail(n.note_id);td.append(b,el('p',s.fields_context||''));if(s.mentioned_name)td.append(el('p','文中人物：'+s.mentioned_name));if(s.profile_url){try{const u=new URL(s.profile_url);if(u.protocol==='https:'){let a=el('a','作者主页');a.href=u.href;a.target='_blank';a.rel='noopener noreferrer';td.append(el('p'),a)}}catch{}}if(s.name&&s.public_handle)td.append(el('p','公开账号：'+s.public_handle));tr.append(td);for(const values of [s.affiliations,[...(s.career||[]),...(s.education||[])],[...(s.primary_sectors||[]).map(x=>({text:x.name+' · 主赛道：'+(x.primary_sector||'资料不足，无法判断')+'（模型判断）'})),...(s.projects||[]),...(s.topics||[])]]){let cell=el('td');const entries=cleanFields(values);if(!entries.length)cell.append(el('p','原文未明确披露'));for(const text of entries.slice(0,3))cell.append(el('p',text));if(entries.length>3){let more=el('details');more.append(el('summary','其余 '+(entries.length-3)+' 项'));for(const text of entries.slice(3))more.append(el('p',text));cell.append(more)}tr.append(cell)}let source=el('td'),open=el('button',n.title||'查看原文证据');open.className='quiet';open.onclick=()=>detail(n.note_id);source.append(open,el('p','发布：'+(n.published_at||'未知')),el('p','采集：'+n.collected_at),el('p',s.basis==='CURATED_SOURCE_PROFILE'?'已整理档案 · 来源陈述':'原文提取 · 未独立核验'));tr.append(source);table.append(tr)}$('list').replaceChildren(table);if(!r.items.length)$('list').append(el('p','没有符合当前条件的记录。'));$('page').textContent=(Math.floor(offset/30)+1)+' / '+Math.max(1,Math.ceil(r.total/30));$('prev').disabled=offset===0;$('next').disabled=offset+30>=r.total}catch(e){$('count').textContent=e.message}}
let clickId=sessionStorage.getItem('fw-click-id');
const statusLabel=(s,error='')=>s==='processing_failed'&&String(error).includes('SECTOR_MODEL')?'主赛道模型判断未完成，采集已暂停':s==='blocked'&&String(error).includes('BROWSER_DISCONNECTED')?'采集浏览器连接已断开，点击采集可自动重连':({processing_failed:'入库失败，已暂停后续采集',budget_reached:'今日处理额度已用完',running:'逐条采集并入库中',queued:'等待执行',blocked:'需要本人验证',completed:'今日任务已完成',completed_with_gaps:'今日任务结束，部分失败'}[s]||s);
async function progress(){try{let r=await api('/api/daily-leads/report');$('progress').textContent=r.run?`今日累计（含点击前）：发现 ${r.counts.unique_discovered} · 新增搜索记录 ${r.counts.new_notes} · 已有正文 ${r.counts.available_body} · ${statusLabel(r.run.status,r.run.error)}`:'今天尚未开始采集。';$('progress').textContent+=' · 待读取正文 '+r.tasks.filter(t=>t.kind==='fetch'&&t.status==='queued').reduce((n,t)=>n+t.n,0)+' 篇';$('log').textContent=JSON.stringify({任务:r.tasks,失败:r.failures,覆盖:r.coverage},null,2);if(clickId){let c=await api('/api/workbench/clicks/'+clickId);$('receipt').textContent=`本次点击 ${new Date(c.clicked_at).toLocaleTimeString('zh-CN')}：${statusLabel(c.run.status,c.run.error)}。点击后新增搜索记录 ${c.since_click.new_notes} 条（不等于正文），正文增加 ${c.since_click.bodies} 篇。`+(c.action==='attached_running'?'已接续今日任务，共享每日额度，不重复创建任务。':c.action==='daily_budget_finished'?'今日额度已执行完，请在完整管理中查看结果；不会重复抓取。':'')+(c.run.error?' 原因：'+c.run.error:'');}if(r.failures.length)$('progress').textContent+=' · 部分任务失败 '+r.failures.length+' 项，请展开原因';}catch(e){$('progress').textContent='读取进度失败：'+e.message}}

async function connection(){try{const r=await api('/api/workbench/browser/connection');const labels={ready:'浏览器已连接 · 最近检查已登录',blocked:'浏览器已连接 · 需要登录或安全验证',login_required:'浏览器已连接 · 请本人扫码登录',disconnected:'浏览器未连接 · 点击可自动拉起',unknown:'浏览器已连接 · 登录状态待检查'};$('connection').textContent=(labels[r.status]||r.status)+(r.checked_at?'（最近登录检查 '+new Date(r.checked_at).toLocaleTimeString('zh-CN')+'）':'')}catch(e){$('connection').textContent='连接状态读取失败：'+e.message}}
$('connect').onclick=async()=>{$('connect').disabled=true;$('connection').textContent='正在检查登录并连接原专用浏览器…';try{await api('/api/workbench/browser/connect',{method:'POST'});setTimeout(connection,3000);setTimeout(connection,12000)}catch(e){$('connection').textContent='连接失败：'+e.message}finally{$('connect').disabled=false}};
connection();setInterval(()=>{if(!document.hidden)connection()},15000);

$('run').onclick=async()=>{$('run').disabled=true;$('receipt').textContent='正在检查浏览器并提交采集请求；断线时自动重连…';try{const r=await api('/api/workbench/collect',{method:'POST'});clickId=r.click_id;sessionStorage.setItem('fw-click-id',clickId);offset=0;tag='';$('period').value='collected_today';await progress();await load()}catch(e){$('receipt').textContent='本次采集请求失败：'+e.message}finally{$('run').disabled=false}};
$('refresh').onclick=()=>{progress();load()};$('form').onsubmit=e=>{e.preventDefault();offset=0;load()};for(let id of ['scope','period'])$(id).onchange=()=>{offset=0;load()};$('prev').onclick=()=>{offset=Math.max(0,offset-30);load()};$('next').onclick=()=>{offset+=30;load()};load();progress();setInterval(()=>{if(!document.hidden&&document.body.classList.contains('focused'))progress()},15000);
// ---- 触达发送：点一次 → 后台自动挑对象并逐条发送，这里只轮询进度 ----
let sendTimer=null;
async function sendStatus(){
 try{
  const r=await api('/api/outreach/agent/status');
  const t=r.task||{},q=r.quota||{};
  const stage=t.stage_label||t.stage||'';
  const quotaTxt='（今日 '+(q.used_today||0)+'/'+(q.daily_limit||20)+'）';
  const txt = t.running
   ? stage+'：已发 '+(t.sent||0)+' · 失败 '+(t.failed||0)+' / 本批 '+(t.limit||0)+quotaTxt+'　'+(t.detail||'')
   : (t.stage==='idle'||!t.stage ? '点击开始'
      : stage+'：成功 '+(t.sent||0)+' · 失败 '+(t.failed||0)+quotaTxt+'　'+(t.detail||''));
  $('send-status').textContent = (t.login_required?'👉 请在弹出的专用浏览器里扫码登录，登录后自动继续 —— ':'')+txt;
  const el=$('send-log');
  if(el){el.textContent=(t.logs||[]).map(x=>'['+x.at+'] '+x.text).join('\n');el.scrollTop=el.scrollHeight}
  $('send').disabled=!!t.running;
  $('send-stop').disabled=!t.running;
  if(t.running&&!sendTimer)sendTimer=setInterval(sendStatus,4000);
  if(!t.running&&sendTimer){clearInterval(sendTimer);sendTimer=null}
 }catch(e){$('send-status').textContent='读取发送状态失败：'+e.message}
}
$('send').onclick=async()=>{
 $('send').disabled=true;$('send-status').textContent='正在挑选对象…';
 let pv=null;
 try{pv=await api('/api/outreach/agent/preview?limit=20')}catch(e){}
 if(!pv||!pv.count){
  $('send-status').textContent=(pv&&pv.notice)||'没有可发对象：需要来源账号已确认、未停止触达、今天还没发过';
  $('send').disabled=false;return;
 }
 const names=pv.items.slice(0,8).map(x=>(x.target_type==='person'?'个人·':'企业·')+x.object_name).join('、');
 const q=pv.quota||{};
 const stuck=pv.items.filter(x=>x.stuck).length;
 if(!confirm('agent 将向下列对象发送固定结构化私信（共 '+pv.count+' 个候选，今日剩余额度 '+(q.remaining||0)+' 条）：\n\n'+names+(pv.count>8?' 等':'')+'\n\n'+(stuck?'其中 '+stuck+' 条是上次入队后没发出去的，本批优先补发。\n\n':'')+'个人号优先、企业库只发官方号，媒体号不发；按条间隔逐条发送，关掉页面也会继续。开始？')){
  $('send-status').textContent='已取消';$('send').disabled=false;return;
 }
 $('send-status').textContent='正在启动…';
 try{
  const r=await api('/api/outreach/agent/send',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  $('send-status').textContent=r.notice||'已开始';
  await sendStatus();
 }catch(e){$('send-status').textContent='启动失败：'+e.message;$('send').disabled=false}
};
$('send-stop').onclick=async()=>{
 try{const r=await api('/api/outreach/agent/stop',{method:'POST'});$('send-status').textContent=r.notice||'已请求停止'}catch(e){}
};
sendStatus();
})();

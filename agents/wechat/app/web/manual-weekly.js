(()=>{'use strict';
const $=s=>document.querySelector(s),esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let channel=sessionStorage.getItem('weekly-channel')||'alpha',current=null,offset=0,busy=false,feedback='';
const live={running:false,stop:false,done:0,total:0,rows:[]};
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const verdict=r=>{const base={in_range:'日期在范围内',out_of_range:'超出日期范围',date_unconfirmed:'日期不明',NAME_MISMATCH:'公众号不匹配'}[r.decision]||r.decision;return r.name_ok?base+(r.keyword_hit?' · 命中融资词':' · 无融资词'):base;};
function liveRender(){
 const box=$('#weekly-live');if(!box)return;
 box.hidden=channel!=='yuanbao';
 $('#weekly-live-count').textContent=live.total?(live.done+' / '+live.total):'';
 $('#weekly-live-stop').disabled=!live.running;
 $('#weekly-live-stop').textContent=live.running?'停止':'已停止';
 $('#weekly-live-rows').innerHTML=live.rows.slice(-300).map(r=>`<tr><td>${esc(r.query)}</td><td>${esc(r.account||'—')}</td><td>${esc(r.title||'')}</td><td>${esc(r.date||'—')}</td><td>${esc(r.verdict||'')}</td><td>${/^https?:/.test(r.url||'')?`<a href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">原文</a>`:'—'}</td></tr>`).join('')||'<tr><td colspan="6">尚未开始。点上方「开始页面采集」，检索结果会逐条出现在这里。</td></tr>';
}
const panel=document.createElement('section');panel.id='manual-weekly-progress';panel.className='panel';
panel.innerHTML=`<div class="section-head"><div><span class="eyebrow">WEEKLY COLLECTION</span><h2 id="weekly-channel-title"></h2></div><button id="weekly-reload">刷新进度</button></div><p id="weekly-help" class="muted"></p><div class="toolbar"><label>开始日期 <input id="weekly-start" type="date" required></label><label>截止日期 <input id="weekly-end" type="date" required></label><label>任务记录 <select id="manual-weekly-jobs"></select></label><button id="weekly-default" class="primary">每周定向采集</button><button id="weekly-action"></button><label id="weekly-headful-wrap" hidden><input id="weekly-headful" type="checkbox"> 显示浏览器窗口（可当场过验证）</label><a class="button" href="/static/financing-projects.html">查看融资库</a></div><p id="manual-weekly-message" role="status"></p><div id="weekly-cards" class="stats"></div><div class="pipeline" id="weekly-stages"></div><h3>来源检索进度</h3><div class="table-scroll"><table><thead><tr><th>公众号</th><th>状态</th><th>检查点 / 原因</th><th>操作</th></tr></thead><tbody id="weekly-source-rows"></tbody></table></div><div id="weekly-live" hidden><div class="section-head"><div><span class="eyebrow">LIVE COLLECTION</span><h3>页面内采集</h3></div><div class="toolbar"><span id="weekly-live-count" class="muted"></span><button id="weekly-live-stop">停止</button></div></div><p id="weekly-live-status" role="status" class="muted">点击上方「开始页面采集」，元宝检索会在这个页面里逐条进行，结果实时显示在下方。</p><div class="table-scroll"><table><thead><tr><th>检索来源</th><th>结果显示公众号</th><th>文章标题</th><th>页面日期</th><th>判定</th><th>原文</th></tr></thead><tbody id="weekly-live-rows"></tbody></table></div></div><details id="weekly-import"><summary>人工补录元宝搜索证据</summary><form id="weekly-import-form"><div class="fields"><label>任务来源<select name="source" required></select></label><label>结果显示的公众号<input name="source_account" required></label><label>文章标题<input name="title" required></label><label>确认的发布日期<input name="published_at" type="date"></label><label>页面显示日期<input name="displayed_date"></label><label>微信原文链接<input name="original_url" type="url" required></label><label>元宝搜索结果页链接<input name="discovery_url" type="url" required></label><label>摘要<textarea name="snippet"></textarea></label></div><a id="weekly-import-search" target="_blank" rel="noopener noreferrer">打开元宝搜索</a> <button type="submit">保存搜索证据</button><p role="status" id="weekly-import-status"></p></form></details><h3 id="weekly-results-title">本渠道采集文章</h3><p class="muted">仅展示已关联原文记录；搜索线索不计为完整正文。</p><div class="table-scroll"><table><thead><tr><th>公众号</th><th>文章标题</th><th>发布时间</th><th>正文状态</th><th>原文</th></tr></thead><tbody id="weekly-article-rows"></tbody></table></div><div class="pager"><button id="weekly-prev">上一页</button><span id="weekly-page"></span><button id="weekly-next">下一页</button></div><details><summary>调用及业务结果</summary><p id="weekly-details"></p></details>`;
$('#config').before(panel);
for(const [value,title] of [['alpha','已核实账号 · Alpha派周采集'],['yuanbao','未核实账号 · 元宝周检索']]){const b=document.createElement('button');b.id='weekly-tab-'+value;b.textContent=title;b.onclick=()=>{channel=value;feedback='';offset=0;sessionStorage.setItem('weekly-channel',value);render();showArticles();panel.scrollIntoView({behavior:'smooth'});};$('header .actions').append(b);}
const labels={DATE_UNCONFIRMED:'日期待确认 · 尚未取得正文',SOURCE_MISMATCH:'公众号不匹配',OUT_OF_RANGE:'超出本周范围',AUTO_QUEUED:'待页面采集',AUTO_RUNNING:'正在检索',SEARCH_PARTIAL:'已检索，覆盖有限',SEARCH_FAILED:'检索失败',BUDGET_PAUSED:'预算暂停',RUNNING:'采集中',MANUAL_QUEUED:'排队中',QUEUED:'排队中',COMPLETED:'已处理',IDENTITY_PENDING:'待采集',BROWSER_SEARCH_PENDING:'待采集',FAILED:'失败',AUTH_REQUIRED:'需要验证',QUOTA_EXHAUSTED:'额度不足',RATE_LIMITED:'限流暂停',BODY_PENDING:'待正文读取',FULL_VERIFIED:'完整正文',TEXT_COMPLETE_ASSETS_PARTIAL:'正文完整，附件待核',PARTIAL_CONTENT:'部分正文 / 完整性待确认',TITLE_ONLY:'仅标题'};
async function api(path='',post){const r=await fetch('/api/investment/manual-weekly'+path,post?{method:'POST',headers:{'Content-Type':'application/json','X-Local-Request':'1'},body:JSON.stringify(typeof post==='object'?post:{})}:{});const d=await r.json();if(!r.ok)throw Error(d.detail||'请求失败');return d;}
function render(){
const y=channel==='yuanbao';$('#weekly-channel-title').textContent=y?'未核实账号 · 元宝周检索':'已核实账号 · Alpha派周采集';$('#weekly-help').textContent=y?'按所选日期范围 · 内嵌AI融资关键词 · 点开始后在本页逐条检索，每条结果（含范围外、日期不明、号不匹配）实时回显，命中项自动入库。':'按所选日期范围 · 已核实白名单 · Alpha目录与正文 · 每20篇处理一批';
$('#weekly-action').textContent=y?'开始页面采集':'开始 / 继续Alpha周采集';$('#weekly-default').textContent=y?'每周定向采集 · 元宝':'每周定向采集';$('#weekly-headful-wrap').hidden=!y;$('#weekly-action').disabled=busy;$('#weekly-default').disabled=busy;
for(const v of ['alpha','yuanbao'])$('#weekly-tab-'+v).classList.toggle('primary',channel===v);
if(!current){liveRender();return;}$('#weekly-results-title').textContent=y?'元宝搜索结果（与已入库正文区分）':'本渠道采集文章';const d=current,sources=d.sources.filter(s=>y?s.provider==='COLLECTOR_YUANBAO_FALLBACK':s.provider==='COLLECTOR_ALPHA');
const form=$('#weekly-import-form'),selected=form.elements.source.value;
const supplemental=d.sources.filter(s=>s.provider==='COLLECTOR_YUANBAO_FALLBACK'||(s.provider==='COLLECTOR_ALPHA'&&['ALPHA_NO_ARTICLES_UNVERIFIED','ALPHA_PARTIAL','ACCESS_RESTRICTED','SOURCE_UNAVAILABLE'].includes(s.search_status)));
form.elements.source.replaceChildren(...supplemental.map(s=>new Option(s.account_name,s.whitelist_id)));
if(supplemental.some(s=>s.whitelist_id===selected))form.elements.source.value=selected;
const updateSearchLink=()=>{
 const source=supplemental.find(s=>s.whitelist_id===form.elements.source.value);
 if(source)$('#weekly-import-search').href='https://so.qq.com/isearch?tab=weixin_article&query='+encodeURIComponent(source.search_query);
};
form.elements.source.onchange=updateSearchLink;
updateSearchLink();
$('#weekly-import').hidden=!supplemental.length;
const done=sources.filter(s=>s.status==='COMPLETED').length,ev=d.yuanbao_evidence||[];
$('#manual-weekly-message').textContent=d.start_date+' 至 '+d.end_date+' · '+(y?(feedback||'自动检索进度如下；待确认日期的结果尚未进入正文库'):(labels[d.status]||d.status));
const cards=y?[['来源',sources.length],['已检索',sources.filter(s=>s.browser_status==='SEARCH_PARTIAL').length],['日期待确认',ev.filter(r=>r.match_status==='DATE_UNCONFIRMED').reduce((n,r)=>n+r.n,0)],['导入证据',ev.reduce((n,r)=>n+r.n,0)],['正文读取完成',ev.filter(r=>r.fetch_state==='COMPLETED').reduce((n,r)=>n+r.n,0)]]:[['来源',sources.length],['目录已处理',done],['实际调用',d.calls.reduce((n,r)=>n+r.n,0)]];
$('#weekly-cards').innerHTML=cards.map(([k,v])=>`<div class="stat"><span>${esc(k)}</span><strong>${v}</strong></div>`).join('');
$('#weekly-stages').innerHTML=(y?['01 元宝浏览器检索','02 来源与日期校对','03 后台正文读取','04 文章与融资证据入库']:['01 Alpha目录检索','02 AI融资候选筛选','03 20篇正文批次','04 文章与融资证据入库']).map(t=>`<div><strong>${t}</strong></div>`).join('');
$('#weekly-source-rows').innerHTML=sources.map(s=>`<tr><td>${esc(s.account_name)}</td><td>${esc(labels[s.status]||s.status)}</td><td>${esc((y&&s.browser_status==='AUTO_QUEUED')?'待采：点行末「采集这一条」，或点上方「每周定向采集 · 元宝」批量跑':(s.error||s.reason||''))}${s.checkpoint?'<br>第 '+s.checkpoint.page+' 页 · 条目 '+s.checkpoint.item:''}</td><td>${y?`<button data-collect="${esc(s.whitelist_id)}"${live.running?' disabled':''}>采集这一条</button> <a href="https://so.qq.com/isearch?tab=weixin_article&query=${encodeURIComponent(s.search_query||s.account_name+' AI 融资 '+d.start_date+' 至 '+d.end_date)}" target="_blank" rel="noopener noreferrer">元宝</a>`:`<button data-view="${esc(s.plan_id)}">查看任务日志</button>`}</td></tr>`).join('')||'<tr><td colspan="4">暂无本渠道任务</td></tr>';
const business=d.business||{};
const outcomes=[
 ['本期实际发生',business.new_events_occurred_in_window],
 ['本期披露',business.new_events_disclosed_in_window],
 ['新收录且发生于本期之前',business.new_events_occurred_before_window],
 ['已有唯一主赛道的关联公司',business.companies_with_primary_sector]
].filter(([,n])=>Number.isInteger(n)).map(([label,n])=>label+' '+n);
$('#weekly-details').textContent=['任务 '+d.job_id,'两渠道新增融资候选 '+(business.new_financing_candidates||0),...outcomes,'费用未返回时为未知'].join(' · ');
liveRender();
}
async function showArticles(){if(!current)return;const key=current.job_id,mode=channel,start=offset;const d=mode==='yuanbao'?await api('/'+key+'/search-results?offset='+start):await api('/'+key+'/articles?channel='+mode+'&offset='+start);if(mode==='yuanbao')d.articles=d.items.map(r=>({publisher:r.source_account,title:r.title,published_at:r.published_at||r.displayed_date||'未知',url:r.original_url,integrity_status:r.article_id?r.content_status:r.match_status}));if(key!==current.job_id||mode!==channel||start!==offset)return;
$('#weekly-article-rows').innerHTML=d.articles.map(a=>`<tr><td>${esc(a.publisher)}</td><td>${esc(a.title)}</td><td>${esc(a.published_at)}</td><td>${esc(labels[a.integrity_status]||a.integrity_status)}</td><td>${/^https?:\/\//.test(a.url||'')?`<a target="_blank" rel="noopener noreferrer" href="${esc(a.url)}">原文</a>`:'无链接'}</td></tr>`).join('')||'<tr><td colspan="5">本任务尚无已入库文章，不代表没有检索结果。</td></tr>';$('#weekly-prev').disabled=offset===0;$('#weekly-next').disabled=!d.has_more;$('#weekly-page').textContent='第 '+(offset/20+1)+' 页';}
async function refresh(){const id=$('#manual-weekly-jobs').value;if(id){current=await api('/'+id);if(!$('#weekly-start').value){$('#weekly-start').value=current.start_date;$('#weekly-end').value=current.end_date;}}render();await showArticles();}
async function load(preferred){const d=await api();$('#manual-weekly-jobs').replaceChildren(...d.jobs.map(j=>new Option(j.start_date+' 至 '+j.end_date,j.job_id)));if(preferred)$('#manual-weekly-jobs').value=preferred;await refresh();}
const error=e=>$('#manual-weekly-message').textContent='读取失败：'+e.message;
async function startYuanbao(start,end){
 busy=true;render();
 try{
  const body={yuanbao_only:true};if(start&&end){body.start_date=start;body.end_date=end;}
  const d=await api('',body);const id=d.job_id;await load(id);
  const all=(current?.sources||[]).filter(s=>s.provider==='COLLECTOR_YUANBAO_FALLBACK');
  let list=all.filter(s=>s.browser_status!=='SEARCH_PARTIAL');
  feedback='';
  if(!list.length&&all.length){list=all;feedback='本期来源此前已检索过，这次重新检索一遍。';}
  if(!list.length){$('#weekly-live-status').textContent='本任务没有可检索的元宝来源。';return;}
  await collectQueue(id,list);
 }catch(e){error(e);}finally{busy=false;render();}
}
$('#weekly-default').onclick=async()=>{
 if(channel==='yuanbao'){
  const start=$('#weekly-start').value,end=$('#weekly-end').value;
  if(start&&end&&start>end){error(Error('开始日期不能晚于截止日期'));return;}
  await startYuanbao(start,end);return;
 }
busy=true;render();
try{
 const d=await api('',true);
 channel='alpha';offset=0;feedback='';sessionStorage.setItem('weekly-channel',channel);
 $('#weekly-start').value='';$('#weekly-end').value='';
 await load(d.job_id);
}catch(e){error(e);}finally{busy=false;render();}
};
async function collectQueue(id,list){
 live.running=true;live.stop=false;live.done=0;live.total=list.length;live.rows=[];
 const status=$('#weekly-live-status');$('#weekly-live').hidden=false;
 liveRender();status.textContent='准备采集 '+list.length+' 个来源…';
 for(let i=0;i<list.length&&!live.stop;i++){
  const s=list[i];
  status.textContent='正在检索：'+(s.account_name||'')+'（'+(i+1)+'/'+list.length+'）';
  let r=null;
  for(let t=0;t<4;t++){
   try{r=await api('/'+id+'/yuanbao-collect',{whitelist_id:s.whitelist_id,headful:$('#weekly-headful').checked});}catch(e){r={status:'SEARCH_FAILED',message:e.message};}
   if(r&&r.status!=='BUSY')break;
   status.textContent='浏览器被其他检索占用，等待重试（'+(s.account_name||'')+'）…';
   await sleep(8000);
  }
  if(!r||r.status==='BUSY'){live.rows.push({query:s.account_name,title:'未能接管浏览器，本条跳过',verdict:'稍后重试'});liveRender();continue;}
  const rows=(r.rows||[]).map(x=>({query:s.account_name,account:x.matched_name,title:x.title,date:x.displayed_date||x.resolved_date,verdict:verdict(x),url:x.url}));
  if(!rows.length)rows.push({query:s.account_name,title:r.message||'页面暂无搜索结果',verdict:r.status==='OK'?'无结果':(labels[r.status]||r.status)});
  live.rows.push(...rows);live.done++;
  const src=(current?.sources||[]).find(x=>x.whitelist_id===s.whitelist_id);
  if(src){src.browser_status=r.status;src.status=r.status;src.reason=r.message||('页面内采集完成，新增入库 '+(r.imported||0)+' 条');}
  render();liveRender();
  if(r.status==='AUTH_REQUIRED'){live.stop=true;status.textContent='触发腾讯验证，采集已暂停。双击 wechat-collector-core 目录下的「元宝过验证.cmd」完成验证，再点「开始页面采集」继续。';}
 }
 live.running=false;liveRender();
 if(!live.stop)status.textContent='页面内采集完成：共处理 '+live.done+' 个来源，命中项已入库。逐条结果见下表。';
 busy=false;await refresh().catch(()=>{});
}
$('#weekly-action').onclick=async()=>{
const start=$('#weekly-start').value,end=$('#weekly-end').value;
if(!start||!end||start>end){error(Error('请选择有效的开始日期和截止日期，开始日期不能晚于截止日期'));return;}
if(channel==='yuanbao'){await startYuanbao(start,end);return;}
busy=true;render();try{
let id=current?.job_id;
if(!current||current.start_date!==start||current.end_date!==end){const d=await api('',{start_date:start,end_date:end});id=d.job_id;await load(id);}
}catch(e){error(e);}finally{busy=false;render();}};
$('#weekly-import-form').onsubmit=async e=>{
 e.preventDefault();
 if(!current)return;
 const form=e.currentTarget,{source,...item}=Object.fromEntries(new FormData(form));
 if(!item.published_at)delete item.published_at;
 const status=$('#weekly-import-status'),submit=form.querySelector('button[type="submit"]');
 submit.disabled=true;
 try{
  const result=await api('/'+current.job_id+'/yuanbao-import',{whitelist_id:source,items:[item]});
  status.textContent='已保存 '+result.imported+' 条，已有 '+result.existing+' 条。';
  await refresh();
 }catch(e){status.textContent=e.message;}finally{submit.disabled=false;}
};
const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
$('#weekly-start').max=today;$('#weekly-end').max=today;
$('#weekly-start').onchange=()=>{$('#weekly-end').min=$('#weekly-start').value;};
$('#weekly-end').onchange=()=>{$('#weekly-start').max=$('#weekly-end').value||today;};

$('#weekly-reload').onclick=()=>refresh().catch(error);$('#manual-weekly-jobs').onchange=()=>{offset=0;$('#weekly-start').value='';refresh().catch(error);};$('#weekly-prev').onclick=()=>{offset=Math.max(0,offset-20);showArticles().catch(error);};$('#weekly-next').onclick=()=>{offset+=20;showArticles().catch(error);};
panel.addEventListener('click',async e=>{
 if(e.target.dataset.collect){
  if(!current||live.running)return;
  const s=(current.sources||[]).find(x=>x.whitelist_id===e.target.dataset.collect);
  if(!s)return;
  busy=true;render();
  try{await collectQueue(current.job_id,[s]);}finally{busy=false;render();}
  return;
 }
 if(e.target.dataset.view){const b=document.createElement('button');b.dataset.view=e.target.dataset.view;$('#tasks').append(b);b.click();b.remove();$('#tasks').scrollIntoView({behavior:'smooth'});}});
$('#weekly-live-stop').onclick=()=>{live.stop=true;$('#weekly-live-status').textContent='已请求停止：当前这一条跑完就结束。';liveRender();};
render();load().catch(error);setInterval(()=>{if(!document.hidden&&!busy)refresh().catch(error);},10000);
})();
window.addEventListener('DOMContentLoaded',()=>{const old=document.getElementById('weekly-collection');if(!old)return;const fold=document.createElement('details');fold.className='panel';fold.id='weekly-legacy-fold';const title=document.createElement('summary');title.textContent='历史周度任务与元宝结果导入';fold.append(title);old.before(fold);fold.append(old);window.addEventListener('manual-weekly-yuanbao',()=>fold.open=true);});

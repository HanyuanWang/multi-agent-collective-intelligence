'use strict';
const $=s=>document.querySelector(s), esc=v=>String(v??'待补充').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const link=(name,url)=>{if(!url)return esc(name);try{const u=new URL(url,location.origin);if(!['http:','https:'].includes(u.protocol))return esc(name);return `<a href="${esc(u.href)}" target="_blank" rel="noopener noreferrer">${esc(name)}</a>`;}catch{return esc(name);}};
const evidenceCell=o=>esc(o.verification_status)+(o.evidence_items?.length?'<details><summary>查看依据</summary>'+o.evidence_items.map(e=>'<p>'+link('原始来源',e.source_url)+' · '+esc(e.source_claim_type)+'</p><blockquote>'+esc(e.quote)+'</blockquote>').join('')+'</details>':'');
const author=r=>link(r.name||r.author_name,`/authors?id=${encodeURIComponent(r.author_id)}`);
const params=new URLSearchParams(location.search);if(params.get('view')==='candidates'){params.delete('view');history.replaceState(null,'',location.pathname+(params.size?'?'+params.toString():''));}let offset=0,total=0;
async function get(url){const r=await fetch(url);if(!r.ok)throw Error(`读取失败（${r.status}）`);return r.json();}
function table(head,rows){return `<div class="scroll"><table><thead><tr>${head.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(c=>`<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;}
function section(title,body){return `<section><h2>${esc(title)}</h2>${body}</section>`;}
function companyBasics(d){const labels={founded_at:'成立时间',headquarters_city:'总部城市',registered_city:'注册城市',company_status:'经营状态',credit_code:'统一社会信用代码',company_description:'主营业务'};return Object.entries(labels).map(([key,label])=>{const ev=d.basic_field_evidence?.[key]||(key==='company_description'?d.company_description_evidence:null);let value=d[key];if(key==='founded_at'&&d.founded_date_precision==='year')value+='年（具体日期待补充）';return '<p><b>'+label+'</b>：'+(ev?.source_url?link(value,ev.source_url):esc(value))+(ev?' · '+esc(ev.verification_status):'')+'</p>';}).join('')+'<p><b>主赛道</b>：'+esc(d.primary_sector_label||d.primary_sector||'主赛道待核实')+'</p>'+(d.sector_evidence?.rationale?'<p><b>分类依据或待核实原因</b>：'+esc(d.sector_evidence.rationale)+'</p>':'')+(d.sector_evidence?.source_url?'<p>'+link('分类核验来源',d.sector_evidence.source_url)+'</p>':'');}
function facts(obj){return Object.entries(obj||{}).map(([k,v])=>`<p><b>${esc(k)}</b>：${esc(typeof v==='object'?JSON.stringify(v):v)}</p>`).join('')||'<p>待补充</p>';}
const technologyLabels={core_product:'核心产品',core_technology:'核心技术',technical_route:'技术路线',application_scenario:'应用场景',commercialization_status:'商业化阶段',technical_advantage:'技术优势',proprietary_assets:'技术资产',founder_advantage:'团队研究基础',product_differentiation:'产品差异化',commercial_progress:'商业化进展',moat_evidence:'竞争力证据'};
function technologyFacts(data){return Object.entries(technologyLabels).map(([key,label])=>{
 const item=data?.[key],v=item&&typeof item==='object'&&!Array.isArray(item)?item.value:item;
 const display=v==null||v===''||(Array.isArray(v)&&!v.length)?'待补充':Array.isArray(v)?v.join('；'):typeof v==='object'?Object.values(v).filter(x=>typeof x==='string').join('；')||'待补充':v;
 return '<p><b>'+esc(label)+'</b>：'+esc(display)+'</p>'+(item?.source_url?'<p>'+link('原始来源',item.source_url)+' · '+esc(item.verification_status)+' · '+esc(item.collected_at)+'</p>':'')+(item?.note?'<p>'+esc(item.note)+'</p>':'')+(item?.source_scope?'<p class="muted">证据范围：'+esc(item.source_scope)+'</p>':'');
}).join('');}
const sectorCell=d=>{const l2=d.sector_l2&&d.sector_l2!=='PRIMARY_SECTOR_PENDING'?d.sector_l2+' '+d.sector_l2_label:(d.primary_sector_label||'待分类');const l1=d.sector_l1&&d.sector_l1!=='PRIMARY_SECTOR_PENDING'?d.sector_l1_label:'待分类';return '<span class="sector-l2">'+esc(l2)+'</span><div class="sector-l1">'+esc(l1)+'</div>';};
async function load(){
 $('#status').textContent='正在读取';$('#content').innerHTML='';
 try{
 if(params.get('id')){
 const r=await get('/api/research-startups/'+encodeURIComponent(params.get('id'))),d=r.document;
 $('#filters').hidden=true;$('#prev').hidden=$('#next').hidden=true;
 $('#content').innerHTML=section(d.company_name,`<p>${link(d.company_name,d.official_website)}</p>${companyBasics(d)}`)
 +section('创始学者与核心团队',r.founders.map(f=>`<p>${author(f)} · ${esc(f.relationship_type)} · ${link('创始关系证据',f.evidence_url)}</p>`).join(''))
 +section('学历与任职来源',(d.founder_background_observations||[]).map(o=>'<p>'+esc(o.field_name)+'：'+esc(typeof o.field_value==='object'?JSON.stringify(o.field_value):o.field_value)+' · '+evidenceCell(o)+' · '+link('原始来源',o.source_url)+'</p>').join(''))
 +section('核心产品与技术路线',technologyFacts({...r.technology,core_product:r.technology?.core_product||d.core_product_evidence||d.core_product}))
 +section('竞争力研究：已有事实与限制',(d.competitiveness_facts||[]).map(f=>'<p>'+esc(f.value)+'</p><p class="muted">'+esc(f.limitation)+'</p>'+(f.evidence_items||[]).map(e=>'<details><summary>'+link(e.title,e.url)+'</summary><blockquote>'+esc(e.quote)+'</blockquote></details>').join('')).join('')||'<p>待补充；不根据作者头衔推断技术优势。</p>')
 +section('科研成果关联','<p>创始学者研究不代表企业技术资产。共 '+r.output_count+' 条。</p><div id="output-list">'+table(['成果','类型','与企业的关系','核验状态'],r.outputs.map(o=>[link(o.title,o.source_url),esc(o.output_type),esc(o.relationship_type),evidenceCell(o)]))+'</div><button id="output-prev">上一页成果</button> <button id="output-next">下一页成果</button>')
 +section('融资与商业化',['unavailable','unmapped'].includes(d.financing_status)?'<p>'+ (d.financing_status==='unmapped'?'共享融资公司映射待核实。':'融资来源暂不可用，请稍后重试。')+'</p>':(d.financing_events?.length?d.financing_events.map(e=>facts({融资轮次:e.round,融资日期:e.event_date,披露日期:e.announcement_date,金额:e.financing_amount,币种:e.currency,核验状态:e.verification_status})+'<p>投资机构：'+esc((e.investors||[]).map(i=>i.name).join('、'))+'</p>'+(e.evidence_items||[]).map(v=>'<p>'+link('融资原始证据',v.source_url)+'：'+esc(v.quote)+'</p>').join('')).join(''):'<p>未获取到公开融资证据</p>'))
 +section('公司映射核验',(r.registry_mappings||[]).map(m=>'<p>'+esc(m.source_namespace)+' · '+esc(m.verification_status)+'：'+esc(m.identity_evidence?.reason)+'</p>'+(m.identity_evidence?.source_url?'<p>'+link('映射核验原始来源',m.identity_evidence.source_url)+'</p>':'')+(m.identity_evidence?.quote?'<details><summary>来源片段（不代表已确认融资）</summary><blockquote>'+esc(m.identity_evidence.quote)+'</blockquote></details>':'')).join('')||'<p>尚无外部公司映射</p>')
 +section('原始证据',(d.evidence_items||[]).map(e=>`<p>${link(e.title||'来源',e.url)}：${esc(e.note)}</p>`).join('')||'<p>请查看创始关系及成果条目中的来源链接。</p>');
 let outputOffset=0;const outputPage=async()=>{try{const p=await get('/api/research-startups/'+encodeURIComponent(params.get('id'))+'/outputs?offset='+outputOffset);$('#output-list').innerHTML=table(['成果','类型','与企业的关系','核验状态'],p.items.map(o=>[link(o.title,o.source_url),esc(o.output_type),esc(o.relationship_type),evidenceCell(o)]));$('#output-prev').disabled=outputOffset===0;$('#output-next').disabled=outputOffset+50>=p.total;}catch(e){$('#status').textContent=e.message;}};$('#output-prev').disabled=true;$('#output-next').disabled=r.output_count<=50;$('#output-prev').onclick=()=>{outputOffset=Math.max(0,outputOffset-50);outputPage();};$('#output-next').onclick=()=>{outputOffset+=50;outputPage();};
 }else{
 const candidate=params.get('view')==='candidates';const query=new URLSearchParams(new FormData($('#filters')));query.set('offset',offset);query.set('limit',50);
 const r=await get('/api/research-startups'+(candidate?'/candidates':'')+'?'+query);total=r.total;
 $('#content').innerHTML=candidate?table(['学者','候选企业','状态','待核实原因','证据'],r.items.map(x=>[author(x),esc(x.details?.company_name),esc(x.startup_status),esc((x.details?.reasons||[]).join('；')),link('原文',x.evidence_url)])):table(['公司','赛道（二级 / 一级）','创始学者','院校','核心产品','研究方向','代表成果','融资轮次','城市','竞争力依据','证据状态'],r.items.map(x=>{const d=x.document;return [link(d.company_name,'/research-startups?id='+encodeURIComponent(x.company_id)),sectorCell(d),(d.founders||[]).map(author).join('<br>'),esc(d.institutions_text),esc(d.core_product),esc(d.research_topics),esc(d.representative_output),esc(d.latest_financing_round||(d.financing_status==='unmapped'?'公司映射待核实':d.financing_status==='unavailable'?'融资来源暂不可用':'未获取到公开融资证据')),esc(d.city),esc(d.competitiveness_summary),esc(d.verification_status)];}));
 if(candidate){
 $('#content').insertAdjacentHTML('beforeend',section('企业方向与成果转化待核验','<div id="company-review-items"></div>'));
 let reviewOffset=0;
 const renderReviews=async()=>{const pending=await get('/api/research-startups/review-items?limit=50&offset='+reviewOffset);$('#company-review-items').innerHTML='<p>共 '+pending.total+' 条；与上方人物创业关系分开统计。</p>'+table(['类型','公司','待核验内容','原因','证据'],pending.items.map(x=>[esc(x.kind==='sector'?'主营方向待确认':'转化关系待确认'),link(x.company_name,'/research-startups?id='+encodeURIComponent(x.company_id)),esc(x.title),esc(x.reason),link('原始来源',x.source_url)]))+'<button id="review-prev">上一页</button> <button id="review-next">下一页</button>';$('#review-prev').disabled=reviewOffset===0;$('#review-next').disabled=reviewOffset+50>=pending.total;$('#review-prev').onclick=()=>{reviewOffset=Math.max(0,reviewOffset-50);renderReviews().catch(e=>$('#status').textContent=e.message);};$('#review-next').onclick=()=>{reviewOffset+=50;renderReviews().catch(e=>$('#status').textContent=e.message);};};
 await renderReviews();
 }
 $('#prev').disabled=offset===0;$('#next').disabled=offset+50>=total;
 }$('#status').textContent=params.get('id')?'':'共 '+total+' 条';
 }catch(e){$('#status').textContent=e.message;}
}
(function buildFilters(){
 const style=document.createElement('style');
 style.textContent='#filters{display:block}#filters .filter-primary{display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end;margin-bottom:10px}'
  +'#filters label{display:flex;flex-direction:column;gap:4px;font-size:13px;color:#555}'
  +'#filters .filter-more{margin:4px 0 10px}#filters .filter-more summary{cursor:pointer;font-size:13px;color:#555}'
  +'#filters .filter-grid{display:flex;gap:12px;flex-wrap:wrap;margin-top:10px}'
  +'#filters .sector-note{font-size:12px;color:#777;margin:6px 0 0}'
  +'#content th:nth-child(2),#content td:nth-child(2){min-width:190px}#content td .sector-l2{font-weight:600;line-height:1.4}#content td .sector-l1{font-size:12px;color:#777;line-height:1.4}';
 document.head.append(style);
 const more=[['output_query','论文、DOI或技术成果'],['institution','高校或机构'],['founder','创始学者'],
  ['year','成立年份'],['stage','融资阶段'],['city','地域'],['output_type','成果类型'],['relation_type','成果关联类型']];
 $('#filters').innerHTML='<div class="filter-primary">'
  +'<label>公司或产品<input name="q" aria-label="公司或产品" placeholder="公司名或产品名"></label>'
  +'<label>一级赛道<select name="sector_l1" aria-label="一级赛道"><option value="">全部</option></select></label>'
  +'<label>二级赛道<select name="sector_l2" aria-label="二级赛道"><option value="">全部</option></select></label>'
  +'<button>筛选</button></div>'
  +'<details class="filter-more"><summary>更多筛选（论文、机构、创始学者、融资与成果）</summary>'
  +'<div class="filter-grid">'+more.map(([n,l])=>`<label>${l}<input name="${n}" aria-label="${l}"></label>`).join('')+'</div></details>'
  +'<p class="sector-note">赛道口径 YX-AI-1.0：一级为支撑层 / 技术层 / 应用层，二级为 A1–C5；未取得分类证据的企业归「待分类」。</p>';
 for(const [name,value] of new URLSearchParams(location.search)){if(name==='sector_l1'||name==='sector_l2')continue;const node=$('#filters [name="'+name+'"]');if(node&&node.tagName==='INPUT')node.value=value;}
 if(params.get('view')==='candidates')$('#filters').hidden=true;
 const l1=$('#filters select[name="sector_l1"]'),l2=$('#filters select[name="sector_l2"]');
 let groups=[];
 const fillL2=(parent,keep)=>{const kids=parent?(groups.find(g=>g.code===parent)?.children||[]):groups.flatMap(g=>g.children);
  l2.innerHTML='<option value="">全部</option>'+(parent==='PRIMARY_SECTOR_PENDING'?'':kids.filter(x=>x.count>0||keep===x.code).map(x=>'<option value="'+x.code+'">'+esc(x.code+' '+x.label)+'（'+x.count+'）</option>').join(''));
  if(keep&&[...l2.options].some(o=>o.value===keep))l2.value=keep;else l2.value='';};
 l1.onchange=()=>fillL2(l1.value,'');
 get('/api/research-startups/sector-options').then(s=>{
  groups=s.groups;
  l1.innerHTML='<option value="">全部</option>'+s.groups.filter(g=>g.count>0).map(g=>'<option value="'+g.code+'">'+esc(g.label)+'（'+g.count+'）</option>').join('')
   +(s.pending.count?'<option value="PRIMARY_SECTOR_PENDING">待分类（'+s.pending.count+'）</option>':'');
  if(params.get('sector_l1'))l1.value=params.get('sector_l1');
  fillL2(l1.value,params.get('sector_l2')||'');
  if(params.get('sector_l1')||params.get('sector_l2')){offset=0;load();}
 }).catch(()=>{});
})();

const options={output_type:{paper:'论文',repository:'GitHub仓库',model:'模型',dataset:'数据集',patent:'专利',project:'项目'},relation_type:{DIRECT_TECH_TRANSFER:'直接成果转化',COMPANY_REFERENCED:'企业引用或采用',FOUNDER_RESEARCH:'创始学者研究',THEMATIC_RELATED:'仅主题相关'}};
for(const [name,values] of Object.entries(options)){const input=$('#filters input[name='+name+']');const select=document.createElement('select');select.name=name;select.setAttribute('aria-label',input.getAttribute('aria-label'));select.innerHTML='<option value="">全部</option>'+Object.entries(values).map(([k,v])=>'<option value="'+k+'">'+esc(v)+'</option>').join('');input.replaceWith(select);}
if(params.get('view')==='candidates')$('#filters').hidden=true;
$('#filters').onsubmit=e=>{e.preventDefault();offset=0;load();};$('#prev').onclick=()=>{offset=Math.max(0,offset-50);load();};$('#next').onclick=()=>{offset+=50;load();};
get('/api/research-startups/summary').then(s=>{$('#stats').innerHTML=Object.entries({confirmed_companies:'已确认企业',confirmed_founders:'已确认创业学者',classified_companies:'已分类企业',companies_with_financing:'有融资记录',direct_transfer_companies:'直接成果转化',candidate_relationships:'待核验关系'}).map(([k,v])=>`<div class="stat">${v}<br><b>${esc(s[k])}</b></div>`).join('');}).catch(()=>{$('#stats').textContent='统计暂不可用';});load();

const linkedCompanyQuery=new URLSearchParams(location.search).get('q');if(linkedCompanyQuery)document.querySelector('#search [name=q]').value=linkedCompanyQuery;
'use strict';
const $=s=>document.querySelector(s),esc=v=>String(v??'未披露').replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const fields={round:'轮次',event_date:'融资发生日期',financing_amount:'融资金额',currency:'币种',fund_use:'资金用途',primary_sector:'AI主赛道',product:'核心产品',team:'创始团队'};
const missing=a=>(a||[]).map(f=>fields[f]||f).join('、')||'无';
const original=(u,label='原始文章')=>{try{const x=new URL(u);if(!['http:','https:'].includes(x.protocol)||x.username||x.password)return '无有效原文链接';return `<a href="${esc(x.href)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`;}catch{return '无有效原文链接';}};
async function api(p){const r=await fetch('/api/investment'+p);const x=await r.json();if(!r.ok)throw Error(typeof x.detail==='string'?x.detail:JSON.stringify(x.detail));return x;}
let offset=0,serial=0;const limit=50;
async function search(){const id=++serial;try{const p=new URLSearchParams(new FormData($('#search')));for(const k of ['founded_from','founded_to'])if(!p.get(k))p.delete(k);p.set('offset',offset);p.set('limit',limit);const [result,coverage]=await Promise.all([api('/projects?'+p),api('/field-coverage')]);if(id!==serial)return;$('#notice').textContent=`共 ${result.total} 家，本页 ${result.rows.length} 家。${result.date_basis}`;$('#results').innerHTML='<table><thead><tr>'+['企业','最新融资日期（原文）','融资披露日期','原文链接','核心业务','核心产品','主赛道','最新披露轮次','融资金额','投资机构'].map(t=>'<th>'+t+'</th>').join('')+'</tr></thead><tbody>'+result.rows.map(c=>`<tr><td><button data-company="${esc(c.company_id)}">${esc(c.standard_name)}</button></td><td>${esc(c.latest_financing_date||'未披露具体日期')}</td><td>${esc(c.announcement_date?String(c.announcement_date).slice(0,10):'未披露')}</td><td>${(c.latest_original_articles||[]).length?(c.latest_original_articles||[]).map(a=>`<div title="${esc(a.title)}">${original(a.url,a.title||'原始文章')}<small style="display:block">${esc(a.publisher)}</small></div>`).join(''):'暂无可用原文'}</td><td>${esc(c.core_business)}</td><td>${esc(c.product)}</td><td>${esc(c.sector_label||'待确认')}</td><td>${esc(c.round)}</td><td>${esc(c.financing_amount)} ${esc(c.currency||'')}</td><td>${esc(c.investor_names)}</td></tr>`).join('')+'</tbody></table>';applyColumnCoverage($('#results'),coverage.fields);$('#prev').disabled=offset===0;$('#next').disabled=offset+limit>=result.total;}catch(e){$('#notice').textContent=e.message;}}
function renderCompany(c){return `<h2>${esc(c.standard_name)} · 融资证据详情</h2><p>主赛道：${esc(c.sector_label||'待确认')}</p><p>AI归属：${c.profile?.ai_relevance?.status==='SOURCE_REPORTED'?'公司级原文披露，尚未独立核验':'待确认，不计为已确认AI企业'}</p>${companyFieldPanel(c)}${renderValidatedProfile(c.validated_profile,esc,original)}<p>企业阶段：${esc(({LISTED_SOURCE_REPORTED:'原文明示已上市',IPO_APPLICATION_REPORTED:'已披露上市申请，非上市完成'})[c.profile?.company_lifecycle]||'尚未取得明确上市状态证据')}</p>${c.events.map(e=>`<article><h3>${esc(e.round)} · ${esc(({SOURCE_REPORTED:'来源披露，尚未独立核验',HISTORICAL_REFERENCE:'历史融资案例，不计本周新增',REVIEW_PENDING:'待复核，不计有效融资'})[e.verification_status]||e.verification_status)}</h3>${populatedFacts([['融资发生日期',e.event_date],['披露日期',e.announcement_date]])}${populatedFacts([['本轮金额',e.financing_amount],['币种',e.currency],['估值',e.valuation],['累计融资',e.cumulative_financing]])}<p>投资方：${esc(e.investors.map(i=>i.name+'（'+i.role+'）').join('、')||null)}</p><p>未披露具体机构的投资方类别：${esc((e.disclosure?.unnamed_investor_descriptions||[]).map(i=>i.name).join('、')||null)}</p>${populatedFacts([['资金用途',e.fund_use]])}${e.conflicts.map(f=>`<details open><summary>待复核冲突：${esc(f.field_name)}</summary><pre>${esc(JSON.stringify(f.observations,null,2))}</pre></details>`).join('')}<h4>原始证据</h4>${e.evidence.map(f=>`<article><p>${esc(f.publisher)} · ${esc(f.title)}</p><p>正文 ${esc(f.integrity_status)}；独立核验 ${esc(f.independent_support_status||'未核验')}；${f.current_version?'当前正文版本':'历史版本证据，需复核'}</p><p>字段 ${esc(fields[f.field_name]||f.field_name)} · 字符位置 ${f.start_offset}–${f.end_offset}</p><blockquote>${esc(f.quote)}</blockquote><p>来源文章 · ${original(f.url,f.title||'原始文章')}</p></article>`).join('')}</article>`).join('')}<details><summary>企业库关联 · ${c.registry_links.length} 条</summary>${c.registry_links.map(l=>`<p>${esc(l.registry)} · ${esc(l.registry_company_id)} · ${esc(l.match_status)} · ${esc(l.match_basis)}</p>`).join('')}</details><details><summary>企业档案原文 · ${c.profile_evidence.length} 条</summary>${c.profile_evidence.map(p=>`<p>${esc(p.publisher)} · ${original(p.url)}</p><blockquote>${esc(p.quote)}</blockquote>`).join('')}</details>`;}
$('#search').onsubmit=e=>{e.preventDefault();offset=0;search();};$('#prev').onclick=()=>{offset=Math.max(0,offset-limit);search();};$('#next').onclick=()=>{offset+=limit;search();};
$('#results').onclick=async e=>{const b=e.target.closest('[data-company]');if(!b)return;try{const c=await api('/projects/'+encodeURIComponent(b.dataset.company));$('#detail').innerHTML=renderCompany(c);$('#detail').scrollIntoView({behavior:'smooth',block:'start'});}catch(x){$('#notice').textContent=x.message;}};
api('/sectors').then(rows=>{for(const row of rows){const o=document.createElement('option');o.value=row.sector_id;o.textContent=row.label;$('#sectors').appendChild(o);}return search();}).catch(e=>$('#notice').textContent=e.message);

api('/project-stats').then(s=>{const c=s.counts,w=s.weekly_event_counts;$('#library-stats').innerHTML='<div class="metric-grid">'+[['候选企业（排除已明确上市）',c.company_candidates],['保留的已上市档案',c.listed_companies_retained],['有公司级AI证据',c.company_ai_evidence],['本周首次收录企业（按证据）',c.companies_first_evidence_this_week],['本周新发现融资（按证据）',w.first_evidence_collected_this_week],['本周明确发生融资',w.occurred_this_week],['本周首次收录但事件身份待核实',w.identity_pending_first_collected_this_week],['唯一赛道已分类',c.primary_sector_assigned],['AI 结构化提取覆盖',c.ai_extracted_companies],['企业名称待重识别',c.entity_name_suspect],['待复核事件',c.events_pending_review],['正文失败记录',c.body_failure_records]].map(([k,v])=>'<div class="metric"><span>'+esc(k)+'</span><strong>'+esc(v)+'</strong></div>').join('')+'</div><details class="stat-basis"><summary>查看统计口径</summary><p>'+esc(s.basis)+'</p></details>';}).catch(e=>$('#library-stats').textContent=e.message);

let leadOffset=0,leadSerial=0;
async function searchLeads(){const turn=++leadSerial;try{
 const p=new URLSearchParams(new FormData($('#lead-search')));p.set('offset',leadOffset);p.set('limit',20);
 const r=await api('/startup-leads?'+p);if(turn!==leadSerial)return;
 $('#lead-notice').textContent=`共 ${r.total} 篇待核实线索文章。${r.basis}`;
 $('#lead-results').innerHTML=r.rows.map(a=>`<article><h3>${esc(a.title)}</h3><p>${esc(a.publisher)} · ${esc(a.published_at)} · ${original(a.url)}</p><p>正文状态：${esc(a.integrity_status)}；公司身份待核实，融资未确认</p>${a.evidence.map(e=>`<blockquote>${esc(e.quote)}</blockquote><p>原文字符位置 ${esc(e.start)}–${esc(e.end)}</p>`).join('')}</article>`).join('');
 $('#lead-prev').disabled=leadOffset===0;$('#lead-next').disabled=leadOffset+r.rows.length>=r.total;
 }catch(e){$('#lead-notice').textContent=e.message;}}
$('#lead-search').addEventListener('submit',e=>{e.preventDefault();leadOffset=0;searchLeads();});
$('#lead-prev').addEventListener('click',()=>{leadOffset=Math.max(0,leadOffset-20);searchLeads();});
$('#lead-next').addEventListener('click',()=>{leadOffset+=20;searchLeads();});
searchLeads();

let relationshipOffset=0,relationshipSerial=0,relationshipLoaded=false;
async function searchRelationships(){const serial=++relationshipSerial;try{
 const p=new URLSearchParams(new FormData($('#relationship-search')));p.set('offset',relationshipOffset);p.set('limit',20);
 const r=await api('/investment-relationships?'+p);if(serial!==relationshipSerial)return;
 $('#relationship-notice').textContent=`共 ${r.total} 条原文关系证据。${r.basis}`;
 $('#relationship-results').innerHTML=r.rows.map(e=>`<article><h3>${esc(e.company_name)}</h3><p>${e.attribution_status==='SOURCE_REPORTED'?'原文明确披露的投资机构：'+esc(e.investor_name):'投资机构归属待核实；发布来源候选：'+esc(e.candidate_investor_name)}</p><p>${esc(e.publisher)} · ${esc(e.title)} · ${original(e.url)}</p><p>正文状态：${esc(e.integrity_status)}；原文字符位置 ${esc(e.start_offset)}–${esc(e.end_offset)}</p><blockquote>${esc(e.evidence_text)}</blockquote></article>`).join('');
 $('#relationship-prev').disabled=relationshipOffset===0;$('#relationship-next').disabled=relationshipOffset+r.rows.length>=r.total;
 }catch(e){$('#relationship-notice').textContent=e.message;}}
$('#relationship-panel').addEventListener('toggle',()=>{if($('#relationship-panel').open&&!relationshipLoaded){relationshipLoaded=true;searchRelationships();}});
$('#relationship-search').addEventListener('submit',e=>{e.preventDefault();relationshipOffset=0;searchRelationships();});
$('#relationship-prev').addEventListener('click',()=>{relationshipOffset=Math.max(0,relationshipOffset-20);searchRelationships();});
$('#relationship-next').addEventListener('click',()=>{relationshipOffset+=20;searchRelationships();});

function companyFieldPanel(c){
 const rows=Object.entries(c.company_fields||{}).filter(([key,f])=>!['team','founders','headquarters_city','registered_city','location'].includes(key) && f.value!=null && String(f.value).trim() && (f.evidence||[]).length);
 if(!rows.length)return '';
 return '<section id="company-field-evidence"><h3>企业档案与字段证据</h3><p>仅显示与当前正文版本及字符位置对应的提取结果。来源披露不等于独立核验；未提取不等于原文未披露。</p>'+rows.map(([key,f])=>{
 const value=f.value==null?'尚未取得可靠提取结果':(Array.isArray(f.value)?f.value.join('；'):f.value);
 return `<details data-field="${esc(key)}"><summary>${esc(f.label)} · ${esc(({CONFLICT:'存在冲突',SOURCE_OBSERVATION:'来源披露，未独立核验',NOT_EXTRACTED:'未提取'})[f.status]||f.status)}</summary><p>${esc(value)}</p>${f.conflicting_values.length?'<p>冲突值：'+esc(f.conflicting_values.join(' / '))+'</p>':''}${f.evidence.map(e=>`<blockquote>${esc(e.quote)}</blockquote><p>${esc(e.publisher)} · ${original(e.source_url)} · 原文字符位置 ${esc(e.start_offset)}–${esc(e.end_offset)}</p>`).join('')}</details>`;
 }).join('')+'</section>';
}

$('#reset-search').onclick=()=>{$('#search').reset();offset=0;search();};

'use strict';

function renderValidatedProfile(profile, escapeHtml, articleLink) {
  if (!profile || profile.status === 'SOURCE_VERSION_CHANGED') return '';
  const evidenceScopeNote = profile.source_scope === 'EXACT_SAVED_EXCERPTS_ONLY'
    ? '<p>赛道判断依据为可逐字核验的公众号原文摘录；相关文章正文不完整，核心业务与产品字段保留待补。</p>'
    : '';
  const labels = {
    core_business: '核心业务',
    core_products: '核心产品',
    core_technology: '核心技术',
    application_scenario: '应用场景',
    competitive_advantage: '竞争力证据',
  };
  const panels = Object.entries(profile.fields || {}).map(([name, field]) => {
    if (!labels[name] || !field?.extracted_value || !field.evidence?.length) return '';
    const evidence = field.evidence.map(item => `
      <blockquote>${escapeHtml(item.evidence_text)}</blockquote>
      <p>${escapeHtml(item.source_account)} · ${articleLink(item.source_url, item.source_title)}</p>
    `).join('');
    return `<section><h3>${labels[name]}</h3><p>${escapeHtml(field.extracted_value)}</p>
      <details><summary>原文依据</summary>${evidence}</details></section>`;
  });
  if (profile.primary_sector && profile.classification_basis) {
    const evidence = (profile.classification_evidence || []).map(item => `
      <blockquote>${escapeHtml(item.evidence_text)}</blockquote>
      <p>${escapeHtml(item.source_account)} · ${articleLink(item.source_url, item.source_title)}</p>
    `).join('');
    panels.unshift(`<section><h3>${escapeHtml(profile.primary_sector)} · ${escapeHtml(profile.sector_label)}</h3>
      <p>${escapeHtml(profile.classification_basis)}</p>${evidence}</section>`);
  } else if (profile.classification_basis || profile.classification_evidence?.length) {
    const evidence = (profile.classification_evidence || []).map(item => `
      <blockquote>${escapeHtml(item.evidence_text)}</blockquote>
      <p>${escapeHtml(item.source_account)} · ${articleLink(item.source_url, item.source_title)}</p>
    `).join('');
    panels.unshift(`<section><h3>主赛道待确认</h3>
      ${profile.classification_basis ? `<p>${escapeHtml(profile.classification_basis)}</p>` : ''}${evidence}</section>`);
  }
  return evidenceScopeNote + panels.join('');
}

function applyColumnCoverage(container, coverage) {
 const columns=['standard_name','latest_financing_date','announcement_date',null,'core_business','core_products','primary_sector','round','financing_amount',null];
 // Required identity/business columns and source links remain available.
 for (const row of container.querySelectorAll('tr')) {
  Array.from(row.children).forEach((cell,index)=>{
   const field=columns[index];
   if(field && coverage[field]?.visibility==='hidden') cell.hidden=true;
  });
 }
}

function populatedFacts(entries) {
 const present=entries.filter(([,v])=>v!=null && String(v).trim() && !['未披露','暂无数据','NULL'].includes(String(v)));
 return present.length?'<p>'+present.map(([label,value])=>esc(label)+'：'+esc(value)).join('；')+'</p>':'';
}

const profileProgress=document.createElement('section');
profileProgress.id='profile-job-progress';
profileProgress.setAttribute('aria-label','企业业务回填进度');
$('#library-stats').insertAdjacentElement('afterend',profileProgress);
async function refreshProfileProgress(){
 try{
  const status=await api('/profile-job-status');
  const labels={QUEUED:'等待抽取',RUNNING:'正在处理',RETRY:'等待重试',REVIEW_REQUIRED:'待补充或复核',BUDGET_PAUSED:'预算暂停',COMPLETED:'已完成',ROLLED_BACK:'已回滚',SUPERSEDED:'旧证据版本已替换'};
  const reasons={NO_COMPLETE_BODY:'缺少完整正文',NO_CURRENT_LINKED_ARTICLE:'缺少当前有效原文',SOURCE_EXCEEDS_CONTEXT_BUDGET:'正文超出预算'};
  const usage=status.usage;
  profileProgress.innerHTML='<details><summary>企业业务回填进度</summary><p>'+esc(status.basis)+'</p>'+status.jobs.map(j=>'<p>'+esc(labels[j.status]||j.status)+' · '+esc(j.count)+(j.error_code?' · '+esc(reasons[j.error_code]||j.error_code):'')+'</p>').join('')+'<p>模型调用 '+esc(usage.calls)+' 次 · 输入 Token '+esc(usage.input_tokens??(usage.calls===0?0:'未返回'))+' · 输出 Token '+esc(usage.output_tokens??(usage.calls===0?0:'未返回'))+(usage.unknown_usage_calls?' · 用量未完整返回 '+esc(usage.unknown_usage_calls)+' 次':'')+'</p></details>';
 }catch(error){profileProgress.textContent='回填状态暂不可用：'+error.message;}
}
refreshProfileProgress();
setInterval(()=>{if(!document.hidden)refreshProfileProgress();},30000);

/* AI 配置与自动提取状态条：把 API Key 入口直接放到融资库首屏 */
(()=>{
 const bar=document.querySelector('#ai-status-bar');if(!bar)return;
 async function load(){
  try{
   const s=await api('/ai-extract/status'),auto=s.auto||{},ready=Boolean(s.ready),on=Boolean(auto.enabled),pending=s.pending_articles||0;
   let text;
   if(!ready){
    text='<b>AI 提取未启用</b> · 尚未配置可用的模型 API Key，当前只有文章抓取与筛选在跑，'+esc(pending)+' 篇文章待结构化提取。<br>填入自己的 Key 后，Agent 会按内嵌规则自动识别企业、主赛道、核心业务与融资信息。';
   }else if(!on){
    text='<b>模型 '+esc(s.model||'')+' 已就绪</b> · 自动提取未开启，'+esc(pending)+' 篇文章待处理。<br>开启后新文章入库会自动继续结构化提取，无需每次手动点运行。';
   }else{
    text='<b>自动提取已开启</b> · 模型 '+esc(s.model||'')+' · 今日已调用 '+esc(s.today?.calls||0)+' 次 / 上限 '+esc(s.daily_call_limit||0)+' 次，'+esc(pending)+' 篇待处理'+(auto.last_processed?' · 上轮处理 '+esc(auto.last_processed)+' 篇':'')+'。';
   }
   bar.className='ai-status-bar '+(ready&&on?'ok':'warn');
   bar.innerHTML='<span class="ai-dot"></span><div class="ai-text">'+text+'</div><div class="ai-links"><a href="/static/model-settings.html" class="'+(ready?'':'primary')+'">'+(ready?'修改模型 / 自动提取':'配置 API Key')+'</a><a href="/static/collection.html#ai-extract">AI 结构化提取</a></div>';
  }catch(e){
   bar.className='ai-status-bar warn';
   bar.innerHTML='<span class="ai-dot"></span><div class="ai-text">AI 状态暂不可用：'+esc(e.message)+'</div><div class="ai-links"><a href="/static/model-settings.html" class="primary">配置 API Key</a><a href="/static/collection.html#ai-extract">AI 结构化提取</a></div>';
  }
 }
 load();setInterval(()=>{if(!document.hidden)load();},30000);
})();

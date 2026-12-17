'use strict';

const $ = (id) => document.getElementById(id);
const state = {view:'workbench', sources:[], jobs:[], activeJob:null, refreshing:false, refreshRequested:false, refreshRun:null, sourceLoaded:false,libraryOffset:0,libraryLimit:50,libraryTotal:null,libraryTimer:null,libraryComposing:false,lastRouteURL:'',readOnly:false,lastLibraryEditAt:0};
const STATUS = {queued:'排队中',pending:'等待处理',running:'执行中',paused:'暂停待续',paused_budget:'预算用尽 · 待续',budget_exhausted:'预算用尽 · 待续',completed:'本次范围完成',completed_with_gaps:'本次范围结束 · 有缺口',complete:'本次范围完成',succeeded:'本次范围完成',failed:'失败',dead_letter:'重试耗尽 · 待处理',retry_wait:'等待重试',cancelled:'已取消',canceled:'已取消',interrupted:'中断待续',partial:'部分完成',retrying:'等待重试',scheduled:'等待下次检查',needs_review:'待核验'};
const CONTENT = {metadata_only:'仅元数据',abstract_only:'仅摘要',fulltext_acquired:'全文已取得',document_acquired:'文档已取得',repository_partial:'仓库局部文档与代码',full_text:'正文已取得',fulltext:'全文已取得',partial:'部分正文',partial_text:'部分正文',parsed:'正文已解析',parse_incomplete:'解析不完整',access_restricted:'访问受限',failed:'获取失败',unavailable:'正文不可用',repository_docs:'仓库文档已取得'};
const ANALYSIS = {extractive:'原文摘录',extractive_only:'原文摘录',extractive_partial:'局部原文摘录 · 深度分析待处理',structured:'结构化提取',partial:'局部分析',pending:'深度分析待处理',not_analyzed:'尚未分析',not_started:'尚未分析',complete:'分析完成',completed:'分析完成'};
const KIND = {paper:'论文',repository:'代码仓库',official:'研究网页',official_page:'研究网页',webpage:'研究网页',web:'研究网页',model:'模型',dataset:'数据集',research_output:'研究成果 / 预览',model_or_dataset:'模型或数据集'};
const FINDING = {problem:'研究问题',research_problem:'研究问题',method:'核心方法',methods:'核心方法',experiment:'实验设计',experiments:'实验设计',experiment_design:'实验设计',result:'实验结果',results:'实验结果',result_table:'原文实验表格',limitation:'局限与条件',limitations:'局限与条件',implementation:'实现与工程',license:'许可证说明',background:'既有方案',conclusion:'结论',abstract:'摘要',source_excerpt:'原文摘录',finding:'技术发现'};

function el(tag, cls, text) { const node=document.createElement(tag); if(cls)node.className=cls; if(text!==undefined&&text!==null)node.textContent=String(text); return node; }
function clear(node) { node.replaceChildren(); return node; }
function label(value, map) { return map[value] || value || '未记录'; }
function textValue(value) { if(value===null||value===undefined||value==='')return '未记录'; return typeof value==='object'?JSON.stringify(value,null,2):String(value); }
function date(value) { if(!value)return '尚无记录'; const d=new Date(value); return Number.isNaN(d.valueOf())?String(value):d.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}); }
function badge(text,tone='') { return el('span','badge '+tone,text); }
function statusBadge(status) { return badge(label(status,STATUS),['completed','complete','succeeded'].includes(status)?'good':['failed','dead_letter','cancelled','canceled'].includes(status)?'bad':'pending'); }
function safeLink(url,text) { try { const p=new URL(url); if(!['https:','http:'].includes(p.protocol))return el('span','muted',text||url); const a=el('a','',text||url); a.href=p.href;a.target='_blank';a.rel='noopener noreferrer';return a; } catch {return el('span','muted',text||url||'无原文链接');} }
function pair(name,value) {const n=el('div','info-pair');n.append(el('span','',name),el('span','',textValue(value)));return n;}
function empty(node,title,description) {const n=el('div','empty-state');n.append(el('strong','',title),el('p','',description));node.append(n);}
function rawDetails(title,value) {const d=el('details','data-details');d.append(el('summary','',title),el('pre','raw-data',textValue(value)));return d;}
function gapsNode(gaps) {const ul=el('ul','gap-list'); const values=Array.isArray(gaps)?gaps:gaps?[gaps]:[];for(const gap of values)ul.append(el('li','',typeof gap==='string'?gap:gap.reason||gap.message||textValue(gap)));return ul;}
function showMessage(message,error=false) {const box=$('global-message');box.textContent=message;box.classList.remove('hidden');box.classList.toggle('error',error);}
function connection(ok,text) {$('connection-dot').className='status-dot '+(ok?'teal':'error');$('connection-text').textContent=text||(ok?(state.readOnly?'服务已连接 · 共享只读':'服务已连接'):'服务未连接');}
async function api(path,options={}) {
  if(state.readOnly&&options.method&&options.method!=='GET')throw new Error('此共享空间仅供浏览；管理操作请使用本机工作台。');
  const {timeoutMs=15000,signal:parentSignal,...request}=options,controller=new AbortController();let timedOut=false;
  const abort=()=>controller.abort();if(parentSignal?.aborted)abort();else parentSignal?.addEventListener('abort',abort,{once:true});
  const timer=(!request.method||request.method==='GET')&&timeoutMs>0?setTimeout(()=>{timedOut=true;abort();},timeoutMs):null;
  try{const response=await fetch(path,{...request,signal:controller.signal,headers:{'Content-Type':'application/json',...(request.headers||{})}});let data;try{data=await response.json();}catch(error){if(controller.signal.aborted)throw error;const failure=new Error('服务返回了无法读取的响应（HTTP '+response.status+'）');failure.httpStatus=response.status;throw failure;}if(!response.ok){const detail=data.detail||data.error||data.message;const failure=new Error(typeof detail==='string'?detail:detail?JSON.stringify(detail):'请求失败（HTTP '+response.status+'）');failure.httpStatus=response.status;throw failure;}return data;}catch(error){if(timedOut){const failure=new Error('本次读取超时，数据暂不可用；可重试或继续检索研究资料。');failure.requestTimedOut=true;throw failure;}if(error instanceof TypeError)error.networkFailure=true;throw error;}finally{if(timer!==null)clearTimeout(timer);parentSignal?.removeEventListener('abort',abort);}
}
function items(data) {return Array.isArray(data)?data:data.items||[];}

function renderOverview(data,summary={},pipeline={}) {
  const counts=data.counts||{}; const root=clear($('overview-stats'));
  const totals=summary.counts||summary;
  const stats=[['目标期AI范围索引',totals.indexed_papers,'L1 · 核心类别 / 元数据主题匹配','▤'],['已取得全文',totals.fulltext_papers,'L2 · 全文取得不等于分析完成','⌁'],['已完成技术分析',totals.technical_analysis_complete,'仅计真实完成技术分析的论文','✓'],['已建立代码关联',totals.code_linked_papers,'官方、第三方与待核实分开展示','↗'],['待处理',totals.pending_papers,'已索引，仍有后续处理事项','◷'],['受限或失败',totals.restricted_failed,'保留真实原因，不视为成功','!']];
  for(const [title,value,foot,icon] of stats){const card=el('div','stat'),head=el('div','stat-label',title);head.append(el('span','stat-icon',icon));card.append(head,el('div','stat-value',value??'—'),el('div','stat-foot',foot));root.append(card);}
  const summaryStatus=$('summary-status');
  if(summaryStatus){
    const saved=summary.counts_as_of?'统计截至 '+date(summary.counts_as_of):'';
    const interval=Math.round((summary.counts_refresh_interval_seconds||300)/60);
    const notes=[];
    if(saved)notes.push(saved);
    if(summary.counts_status==='warming_up')notes.push('正在后台计算全库统计，完成后自动显示；检索可正常使用。');
    else if(summary.counts_status==='error')notes.push('统计暂未取得，后台将自动重试；未将未知数量显示为 0。');
    else if(summary.counts_status==='stale')notes.push(summary.counts_last_error?'当前显示上次成功统计；更新失败，后台将自动重试。':summary.counts_refreshing?'当前显示上次成功统计；正在后台更新。':'当前显示上次成功统计；等待下一次后台更新。');
    else if(summary.counts_status==='ready')notes.push('后台约每 '+interval+' 分钟更新'+(summary.counts_refreshing?' · 正在刷新':''));
    else if(summary.pending)notes.push('正在读取统计…');
    else if(summary.unavailable)notes.push('统计暂不可用，可继续检索研究资料。');
    summaryStatus.textContent=notes.join(' · ');
    summaryStatus.className=['stale','error'].includes(summary.counts_status)?'small coverage-warning':'small muted';
  }
  renderHistory(summary.historical||{},counts,Boolean(summary.unavailable),totals);
  const worker=data.worker||{},roles=pipeline.roles||[],alive=roles.filter(r=>r.runtime_state==='recent_heartbeat').length;const heartbeatTime=worker.heartbeat?new Date(worker.heartbeat).valueOf():NaN;const recentHeartbeat=Number.isFinite(heartbeatTime)&&Math.abs(Date.now()-heartbeatTime)<35000; const w=clear($('worker-state'));const line=el('div','worker-status');line.append(el('span','status-dot '+((roles.length?alive===6:recentHeartbeat)?'teal':'')),el('span','',roles.length?'六类 worker：'+alive+'/6 近期心跳':recentHeartbeat?'近期有 worker 心跳':worker.heartbeat?'worker 心跳已过期':pipeline.pending?'正在读取运行状态…':pipeline.unavailable?'运行状态暂不可用':'暂无 worker 心跳'));w.append(line,pair('任务实际推进',date(pipeline.last_pipeline_progress_at||worker.last_progress_at)),pair('最近研究入库',date(worker.last_ingested_at)));for(const role of roles)w.append(pair(role.name,role.runtime_state==='recent_heartbeat'?'运行中 · 心跳不等于数据产出':'心跳待恢复'));
  const g=clear($('overview-gaps'));if(data.gaps?.length){g.append(el('h3','small muted','当前缺口'),gapsNode(data.gaps));}
  $('data-as-of').textContent='数据截至 '+date(data.data_as_of);
}

function renderHistory(h,counts,unavailable,totals={}) {
  const root=clear($('history-coverage')),heading=el('div','panel-heading'),title=el('div'),verified=h.verified_complete===true&&h.freshness?.fresh!==false;title.append(el('h2','','近两年历史覆盖'),el('p','small muted','目标首次提交：'+(h.target_start||'2024-11-03')+' — '+(h.target_end||'2026-11-02')));heading.append(title,badge(verified?'范围完整性已验证':'尚未验证完整覆盖',verified?'good':'pending'));root.append(heading);
  const body=el('div','coverage-body');const progress=typeof h.completed_partitions==='number'&&typeof h.total_partitions==='number'?h.completed_partitions+' / '+h.total_partitions:'等待分区台账';body.append(pair('源端分页完成分区',progress),el('p','small muted','OAI 记录更新时间与论文首次提交时间分别管理；日期未知记录单独待核对，本地索引条数不是源端应收总量。'));
  if(unavailable)body.append(el('p','coverage-warning','分层统计暂不可用，未用少量已取得资料推算论文索引总量。'));
  if(h.verification_note_zh)body.append(el('p','coverage-warning',h.verification_note_zh));
  if(h.evaluated_at||h.last_verified_at)body.append(pair('最近覆盖评估',date(h.evaluated_at||h.last_verified_at)));
  if(Number(totals.pending_relevance)>0)body.append(el('p','coverage-warning','目标期保留元数据 '+(totals.metadata_target_total??'—')+' 项，其中 AI 相关性待判定 '+totals.pending_relevance+' 项；待判定记录仍保留，不直接计为已纳入 AI 范围。'));
  if(Object.keys(h).length)body.append(rawDetails('查看覆盖台账、未完成区间与例外',h));
  const operations=el('div','coverage-operations');operations.append(el('span','','科研负责来源 '+(counts.owned_sources??'—')+' / 全部登记 '+(counts.sources??'—')),el('span','','原文证据片段 '+(counts.evidence??'—')+'（非研究项数）'),el('span','','待执行 / 执行中 '+(counts.queued??'—')+' / '+(counts.running??'—')));body.append(operations);root.append(body);
}

function renderJobs(jobs) {
  state.jobs=jobs;const root=clear($('jobs-list'));$('job-list-count').textContent=jobs.length+' 条任务';
  if(!jobs.length){empty(root,'尚未提交研究任务','从一个技术问题、仓库或官方研究页面开始。实际获取结果会出现在科研技术库。');return;}
  for(const job of jobs){const row=el('div','job-row'),summary=el('div','job-summary');const scope=job.scope||{};summary.append(el('strong','',scope.query||scope.url||job.title||'研究任务'),el('small','',label(scope.provider,{arxiv:'arXiv',github:'GitHub',official:'官方网页'})+' · '+label(job.mode,{on_demand:'按需研究',backfill:'历史回填',continuous:'持续检查'})+' · '+job.id));const view=el('button','text-button',state.activeJob===job.id?'正在查看':'查看任务 ↗');view.type='button';view.addEventListener('click',()=>openJob(job.id));row.append(summary,statusBadge(job.status),el('span','job-time',date(job.created_at||job.started_at)),view);root.append(row);}
}

async function openJob(id) {
  state.activeJob=id;try{renderJobDetail(await api('/api/jobs/'+encodeURIComponent(id)));}catch(error){showMessage(error.message,true);}
}

function renderJobDetail(job) {
  const root=clear($('job-detail'));root.classList.remove('hidden');const heading=el('div','detail-heading');const title=el('div');title.append(el('h3','','任务 '+job.id),el('p','small muted',label(job.status,STATUS)));const controls=el('div','job-controls');
  const terminal=['completed','completed_with_gaps','complete','succeeded','cancelled','canceled'].includes(job.status);
  const canResume=['paused','paused_budget','budget_exhausted','interrupted','failed','partial','dead_letter','retry_wait','scheduled'].includes(job.status);
  if(!terminal){const action=canResume?'resume':'pause';const b=el('button','button secondary',canResume?'继续执行':'暂停任务');b.type='button';b.addEventListener('click',()=>controlJob(job.id,action,b));controls.append(b);const cancel=el('button','button danger','取消任务');cancel.type='button';cancel.addEventListener('click',()=>controlJob(job.id,'cancel',cancel));controls.append(cancel);}
  const close=el('button','text-button','收起');close.type='button';close.addEventListener('click',()=>{state.activeJob=null;root.classList.add('hidden');});controls.append(close);heading.append(title,controls);root.append(heading);
  const info=el('div','job-data');info.append(pair('当前阶段',job.stage),pair('最近心跳',date(job.heartbeat)),pair('最近成功',date(job.last_success_at)),pair('下次执行',date(job.next_run_at)));root.append(info);
  if(job.error){const note=el('div','notice error',textValue(job.error));root.append(note);}
  if(job.counts)root.append(rawDetails('本任务实际处理数量',job.counts));
  root.append(rawDetails('范围、预算与续跑位置',{scope:job.scope,budget:job.budget,cursor:job.cursor,checkpoint:job.checkpoint}));
  const events=job.events||[];if(events.length){const log=el('div','event-list');for(const event of events){const n=el('div','event-item');n.append(el('p','',event.message||event.event||event.stage||textValue(event)),el('small','',date(event.created_at||event.at||event.timestamp)+(event.stage?' · '+event.stage:'')));log.append(n);}root.append(log);}else root.append(el('p','small muted','该任务尚无运行事件。'));
}

async function controlJob(id,action,button) {button.disabled=true;try{await api('/api/jobs/'+encodeURIComponent(id)+'/'+action,{method:'POST',body:'{}'});await refresh();showMessage({pause:'已请求暂停，已完成阶段与游标会保留。',resume:'已请求续跑，请查看任务实际推进。',cancel:'已请求取消该任务，已有研究记录保留。'}[action]);}catch(error){showMessage(error.message,true);}finally{button.disabled=false;}}

function syncForm() {const provider=$('job-provider').value,official=provider==='official';$('query-field').classList.toggle('hidden',official);$('url-field').classList.toggle('hidden',!official);$('job-query').required=!official;$('job-url').required=official;const mode=$('job-mode').value;$('interval-field').classList.toggle('hidden',mode!=='continuous');$('backfill-note').classList.toggle('hidden',mode!=='backfill');$('backfill-dates').classList.toggle('hidden',mode!=='backfill');$('job-start-date').required=mode==='backfill';$('job-end-date').required=mode==='backfill';$('query-help').textContent=provider==='github'?'按 GitHub 官方搜索语法检索；Stars 不作为技术质量判断。':'使用 arXiv 支持的主题、作者等检索式；机构与作者身份需要单独核验。';}
async function submitJob(event) {event.preventDefault();const button=$('submit-job');button.disabled=true;const provider=$('job-provider').value;const scope={provider};if(provider==='official')scope.url=$('job-url').value.trim();else scope.query=$('job-query').value.trim();const payload={mode:$('job-mode').value,scope,budget:{max_items:Number($('job-items').value),max_seconds:Number($('job-seconds').value)}};if(payload.mode==='continuous')payload.interval_seconds=Number($('job-interval').value)*3600;if(payload.mode==='backfill'){scope.start_date=$('job-start-date').value;scope.end_date=$('job-end-date').value;if(scope.start_date>scope.end_date){showMessage('历史起始日期应早于或等于结束日期。',true);button.disabled=false;return;}}try{const data=await api('/api/jobs',{method:'POST',body:JSON.stringify(payload)});const id=data.id||data.job_id||data.job?.id;showMessage('研究任务已提交'+(id?' · '+id:''));if(id)state.activeJob=id;await refresh();}catch(error){showMessage(error.message,true);}finally{button.disabled=false;}}

function artifactExcerpt(artifact) {const finding=(artifact.findings||[]).find(f=>['problem','research_problem','method'].includes(f.kind));return finding?.statement||artifact.summary||artifact.metadata?.abstract||artifact.metadata?.description||'打开研究详情，查看实际取得的章节、证据与当前缺口。';}
function renderArtifacts(artifacts) {
  const root=clear($('artifact-list'));$('library-count').textContent='当前显示 '+artifacts.length+' 项已取得资料';$('library-pagination').classList.add('hidden');clear($('library-context')).append(el('span','status-dot teal'),el('span','','L2 已取得资料 · 包括论文、仓库与研究网页，不是平台索引总量'));
  if(!artifacts.length){empty(root,'当前范围内没有研究记录','提交检索或修改搜索词。未检索覆盖的范围不作“没有研究成果”的判断。');return;}
  for(const a of artifacts){const card=el('article','artifact-card'),top=el('div','artifact-topline');top.append(el('span','artifact-kind',label(a.kind,KIND)),badge(label(a.content_status,CONTENT)));card.append(top,el('h2','artifact-title',a.title||a.source_url||a.id),el('p','artifact-excerpt',artifactExcerpt(a)));const link=safeLink(a.source_url,a.source_url);link.className='artifact-source';card.append(link);const foot=el('div','artifact-footer'),open=el('button','text-button','阅读研究与证据 ↗');open.type='button';open.addEventListener('click',()=>openArtifact(a.id));foot.append(el('span','small muted',label(a.analysis_status,ANALYSIS)),open);card.append(foot);root.append(card);}
}

function taxonomyLabels(a) {const value=a.taxonomy_labels||a.taxonomy?.labels||a.classification?.labels||a.metadata?.technology_labels||[];return Array.isArray(value)?value:value.labels||[];}
function candidateStatus(a) {return a.content_status||a.status||a.metadata?.content_status||'metadata_only';}
function candidateIndexDate(a) {return a.index_date||a.index_state?.index_date||a.normalized_first_submitted_at||a.metadata?.first_submitted_at||a.metadata?.first_submission_date||'';}
function candidateInTarget(a) {const exact=candidateIndexDate(a),lower=a.normalized_date_lower_bound||a.date_lower_bound||a.index_state?.date_lower_bound||exact,upper=a.normalized_date_upper_bound||a.date_upper_bound||a.index_state?.date_upper_bound||exact;return typeof lower==='string'&&typeof upper==='string'&&/^\d{4}-\d{2}-\d{2}/.test(lower)&&lower.slice(0,10)>='2024-11-03'&&upper.slice(0,10)<='2026-11-02';}
function relevanceBadge(a) {const relevance=a.taxonomy_relevance||a.metadata?.taxonomy_relevance;return relevance==='undetermined'?badge('AI 相关性待判定','pending'):!relevance||relevance==='pending'?badge('待范围分类','pending'):badge(relevance==='core_in_scope'?'核心分类范围':'主题规则匹配');}
const MATCH_CHANNEL = {current_title:'当前标题',normalized_title:'标题变体',metadata_terms:'元数据关键词',abstract_terms:'摘要关键词',author_name:'作者',exact_identifier:'准确标识',title_terms:'标题关键词',source_url:'原始链接',previous_title:'历史标题',organization_alias:'有证据的机构别名',source_entity_name:'来源报告机构',source_project_alias:'有证据的项目名称',author:'作者',identifier:'准确标识',topic_expansion:'主题词扩展'};
function highlightedTitle(value,query) {
  const node=el('h2','artifact-title'),text=String(value||'');
  const needle=query.length<=100?query:'',at=needle?text.toLocaleLowerCase().indexOf(needle.toLocaleLowerCase()):-1;
  if(at<0)node.textContent=text;else node.append(document.createTextNode(text.slice(0,at)),el('mark','',text.slice(at,at+needle.length)),document.createTextNode(text.slice(at+needle.length)));
  return node;
}
function libraryBounds() {const scope=$('library-scope').value;return scope==='target'?['2024-11-03','2026-11-02']:scope==='custom'?[$('library-start-date').value,$('library-end-date').value]:['',''];}
function withinLibraryBounds(a,request=libraryRequestState()) {
  if(request.includeUnknownDates)return true;
  const [start,end]=request.bounds;if(!start&&!end)return true;
  const exact=candidateIndexDate(a),lower=a.normalized_date_lower_bound||a.date_lower_bound||a.index_state?.date_lower_bound||exact,upper=a.normalized_date_upper_bound||a.date_upper_bound||a.index_state?.date_upper_bound||exact;
  return typeof lower==='string'&&typeof upper==='string'&&/^\d{4}-\d{2}-\d{2}/.test(lower)&&(!start||lower.slice(0,10)>=start)&&(!end||upper.slice(0,10)<=end);
}
function renderCandidates(data,request=libraryRequestState()) {
  const received=items(data),root=clear($('artifact-list')),inBounds=a=>withinLibraryBounds(a,request),scopeMismatch=received.some(a=>!inBounds(a)),candidates=scopeMismatch?received.filter(inBounds):received,total=!scopeMismatch&&typeof data.total==='number'?data.total:null;
  state.libraryTotal=total;
  $('library-count').textContent=(total===null?'当前索引':('已索引 '+total.toLocaleString('zh-CN')+' 项'))+' · 显示 '+(candidates.length?request.offset+1:0)+'–'+(request.offset+candidates.length);
  const [start,end]=request.bounds;
  clear($('library-context')).append(el('span','status-dot teal'),el('span','',(start||end?'研究日期 '+(start||'不限')+' — '+(end||'不限'):'全部历史与日期待核对记录')+' · arXiv 按首次提交，会议与发布页保留原始日期精度；搜索条数不等于覆盖验收'));
  if(data.search?.organization_alias_matches?.length)root.append(el('div','inline-note','按有证据的机构别名和官方研究关系匹配；机构关系不等于知识产权归属。'));
  if(data.date_filter?.matching_unknown_dates)root.append(el('div','inline-note','还有 '+data.date_filter.matching_unknown_dates+' 条匹配成果的日期范围待核对，可勾选“同时显示日期未知 / 待核对项”查看。'));
  if(scopeMismatch)root.append(el('div','inline-note index-scope-note','来源响应包含当前日期范围外记录，仅显示本页范围内项；总量暂不推算。'));
  if(!candidates.length){empty(root,'当前检索范围没有索引记录','可缩短关键词、切换检索字段、放宽日期或清空筛选。未命中不代表没有研究成果。');const reset=el('button','button secondary','重置搜索与筛选');reset.type='button';reset.addEventListener('click',resetLibrary);root.lastElementChild.append(reset);}
  for(const a of candidates){
    const metadata=a.metadata||{},card=el('article','artifact-card'),top=el('div','artifact-topline');
    top.append(el('span','artifact-kind','L1 · '+label(a.kind,KIND)),badge(label(candidateStatus(a),{...CONTENT,awaiting_fulltext:'待全文处理',excluded_robotics_boundary:'旧范围标记 · 待重分配'})));
    card.append(top,highlightedTitle(a.title||a.canonical_url||a.id,request.query));
    const authors=Array.isArray(metadata.authors)?metadata.authors.map(a=>typeof a==='string'?a:a.name||'').filter(Boolean):[],indexDate=candidateIndexDate(a);
    if(authors.length||indexDate)card.append(el('p','artifact-byline',[authors.slice(0,3).join('、')+(authors.length>3?' 等':''),typeof indexDate==='string'?indexDate.slice(0,10):''].filter(Boolean).join(' · ')));
    card.append(el('p','artifact-excerpt',metadata.abstract||metadata.description||'摘要尚未取得；保留索引及原始来源，等待后续补全。'));
    const source=safeLink(a.canonical_url||a.source_url,a.canonical_url||a.source_url);source.className='artifact-source';card.append(source);
    const tags=taxonomyLabels(a),labels=el('div','taxonomy-tags');labels.append(relevanceBadge(a));
    if(a.submission_date_status?.startsWith('verified_'))labels.append(badge('日期有原文依据','good'));else labels.append(badge('日期待版本历史校验','pending'));
    if(a.technical_analysis_complete===true)labels.append(badge('技术分析已完成','good'));if(a.code_link_statuses?.includes('official_implementation'))labels.append(badge('有证据的官方实现','good'));if(a.code_link_statuses?.includes('third_party_reproduction'))labels.append(badge('第三方复现关联'));
    for(const t of tags.slice(0,4))labels.append(badge(t.label||t.label_id||t.id));card.append(labels);
    if(a.search_match_channels?.length)card.append(el('p','search-match-note','匹配依据：'+[...new Set(a.search_match_channels)].map(c=>MATCH_CHANNEL[c]||c).join('、')));
    const foot=el('div','artifact-footer'),open=el('button','text-button','查看元数据与状态 ↗');open.type='button';open.addEventListener('click',()=>openCandidate(a.id));
    const authorLink=el('a','text-button','已核验作者与团队 ↗');authorLink.href='/authors?paper_id='+encodeURIComponent(a.id);foot.append(authorLink);
    foot.append(el('span','small muted',a.technical_analysis_complete===true?'技术分析已完成':a.artifact_id?'已关联资料，技术分析状态另行核对':'尚未取得全文或完成技术分析'),open);card.append(foot);root.append(card);
  }
  const pagination=$('library-pagination'),hasMore=typeof data.has_more==='boolean'?data.has_more:total!==null?request.offset+candidates.length<total:candidates.length===request.limit;
  pagination.classList.toggle('hidden',total===0||total!==null&&total<=request.limit&&request.offset===0);
  $('library-previous').disabled=request.offset===0;$('library-next').disabled=!hasMore;
  const page=Math.floor(request.offset/request.limit)+1,pages=total===null?null:Math.max(1,Math.ceil(total/request.limit));
  $('library-page-state').textContent='第 '+page+(pages?' / '+pages:'')+' 页'+(total===null?'':' · 共 '+total.toLocaleString('zh-CN')+' 项');
  $('library-page-number').value=page;if(pages)$('library-page-number').max=pages;else $('library-page-number').removeAttribute('max');
}

let researchDetailRun=null;
async function loadResearchDetail(path,loading,render) {
  researchDetailRun?.abort();const controller=new AbortController();researchDetailRun=controller;
  const root=clear($('artifact-detail'));root.append(el('p','muted',loading));if(!$('artifact-dialog').open)$('artifact-dialog').showModal();
  try{const data=await api(path,{signal:controller.signal,timeoutMs:35000});if(researchDetailRun===controller&&!controller.signal.aborted&&$('artifact-dialog').open)render(data);}
  catch(error){if(researchDetailRun===controller&&!controller.signal.aborted&&$('artifact-dialog').open)clear(root).append(el('p','notice error',error.message));}
}
function openCandidate(id) {return loadResearchDetail('/api/candidates/'+encodeURIComponent(id),'正在读取索引与来源记录，可随时关闭…',renderCandidateDetail);}

function renderCandidateDetail(a) {
  const root=clear($('artifact-detail')),metadata=a.metadata||{},heading=el('h2','detail-title',a.title||a.canonical_url||a.id);heading.id='artifact-dialog-title';root.append(heading);const meta=el('div','detail-meta');meta.append(badge('L1 · 已索引','good'),relevanceBadge(a),badge(label(candidateStatus(a),{...CONTENT,awaiting_fulltext:'待全文处理',excluded_robotics_boundary:'旧范围标记 · 待重分配'})),badge(a.technical_analysis_complete===true?'技术分析已完成':'尚未完成技术分析',a.technical_analysis_complete===true?'good':'pending'));root.append(meta,safeLink(a.canonical_url||a.source_url,'打开原始研究入口 ↗'));
  if(a.artifact_id){const button=el('button','button secondary detail-open-acquired','阅读已取得的研究资料与证据 ↗');button.type='button';button.addEventListener('click',()=>openArtifact(a.artifact_id));root.append(button);}
  const grid=el('div','detail-grid'),main=el('div'),aside=el('aside','detail-aside');const abstract=section('来源摘要（不是全文技术分析）');abstract.append(el('p','finding-statement',metadata.abstract||'摘要尚未取得。索引记录保留，后续继续补全。'));main.append(abstract);
  const authors=section('作者与发表时机构');const names=metadata.authors||[];if(Array.isArray(names)&&names.length){for(const author of names){const entry=typeof author==='string'?{name:author}:author;authors.append(pair(entry.name||'姓名待解析',entry.affiliation||'机构未核实'));}}else authors.append(el('p','small muted',metadata.author_display||metadata.authors_raw||'作者元数据尚待解析或核验。'));authors.append(el('p','small muted','作者姓名和来源报告机构不自动构成人物身份、企业原创或知识产权归属证明。'));main.append(authors);
  const topics=section('技术方向与分类依据'),labels=taxonomyLabels(a);if(labels.length){for(const label of labels){const n=el('div','finding');n.append(el('div','finding-label',(label.path_labels||[]).join(' / ')||label.label||label.label_id||label.id));const basis=label.basis||label.evidence||label.data?.basis;if(basis)n.append(evidenceDetails({quote:basis.quote,locator:{...basis,section:basis.field||basis.locator?.field},claim_type:'author_metadata'}));n.append(el('p','small muted','元数据规则标签；尚未等同于语义技术路线核验。'));topics.append(n);}}else topics.append(el('p','small muted','尚无可靠技术方向标签。没有命中预设关键词不代表研究不相关。'));main.append(topics);
  const identity=section('日期、版本与发表状态');identity.append(pair('研究索引 ID',a.id),pair('arXiv ID',metadata.arxiv_id||metadata.canonical_arxiv_id),pair('首次提交',a.index_state?.first_submitted_at||metadata.first_submitted_at||metadata.first_submission_date),pair('公开日期（保留来源精度）',metadata.publication_date),pair('索引日期',candidateIndexDate(a)),pair('日期依据',a.date_basis||a.index_state?.date_basis||metadata.publication_date_basis),pair('日期核验状态',a.index_state?.submission_date_status),pair('日期范围',a.index_state?.date_lower_bound&&a.index_state?.date_upper_bound?a.index_state.date_lower_bound+' 至 '+a.index_state.date_upper_bound:null),pair('源端 created 字段',metadata.source_created_at),pair('论文最新版本日期',metadata.version_at||metadata.latest_version_at||metadata.updated),pair('OAI 记录更新时间',metadata.oai_datestamp||metadata.datestamp),pair('最近源端同步',date(a.index_state?.last_source_check_at||metadata.last_synced_at||metadata.fetched_at)),pair('最近入库观察',date(a.last_seen_at)),pair('DOI',metadata.doi),pair('期刊 / 会议',metadata.journal_reference||metadata.journal_ref||metadata.venue),pair('发表状态',label(metadata.publication_status,{preprint_unverified:'预印本 · 发表状态待核验',journal_reference_reported_unverified:'来源报告期刊 / 会议 · 待官方核验'})));if(a.index_state?.submission_date_evidence)identity.append(rawDetails('首投日期原始证据与冲突',a.index_state.submission_date_evidence));aside.append(identity);
  const coverage=section('处理范围与缺口');coverage.append(el('p','small muted','元数据已索引不等于全文已读取；摘要不能支撑完整方法或实验分析，作者报告的数值不能写成平台独立复现。'));if(a.gaps?.length)coverage.append(gapsNode(a.gaps));coverage.append(rawDetails('原始元数据',metadata));if(a.versions?.length)coverage.append(rawDetails('元数据与论文版本记录（'+a.versions.length+'）',a.versions));if(a.observations?.length)coverage.append(rawDetails('来源、查询范围与同步证据（'+a.observations.length+'）',a.observations));if(a.entities?.length)coverage.append(rawDetails('主体关联与审核状态',a.entities));aside.append(coverage);grid.append(main,aside);root.append(grid);
}

function locatorText(locator) {if(!locator||typeof locator!=='object')return textValue(locator);const parts=[];if(locator.path)parts.push(locator.path);if(locator.section&&locator.section!==locator.path)parts.push(locator.section);const page=locator.page??locator.page_number;if(page!==undefined)parts.push('第 '+page+' 页');if(locator.table||locator.table_id)parts.push('表 '+(locator.table||locator.table_id));if(locator.figure||locator.figure_id)parts.push('图 '+(locator.figure||locator.figure_id));if(locator.line_start!==undefined)parts.push('第 '+locator.line_start+(locator.line_end&&locator.line_end!==locator.line_start?'–'+locator.line_end:'')+' 行');if(locator.row!==undefined)parts.push('第 '+locator.row+' 行'+(locator.column!==undefined?' / 第 '+locator.column+' 列':''));if(locator.commit_sha)parts.push('commit '+locator.commit_sha.slice(0,12));return parts.join(' · ')||'详见完整定位信息';}
function evidenceDetails(finding) {const d=el('details','evidence-details');d.append(el('summary','','展开原文证据'+(finding.evidence_id?' · '+finding.evidence_id:'')));if(finding.quote)d.append(el('blockquote','',finding.quote));d.append(el('p','evidence-locator','位置：'+locatorText(finding.locator)+' · '+label(finding.claim_type,{author_claim:'作者主张',author_reported:'作者报告',author_metadata:'来源元数据',source_claim:'来源主张',source_excerpt:'原文摘录',extractive:'原文摘录',platform_inference:'平台分析推断'})));if(finding.locator?.source_url)d.append(safeLink(finding.locator.source_url,'定位原文 ↗'));d.append(rawDetails('完整定位信息',finding.locator));return d;}
function section(title) {const n=el('section','detail-section');n.append(el('h3','',title));return n;}
function openArtifact(id) {return loadResearchDetail('/api/artifacts/'+encodeURIComponent(id),'正在读取研究正文与证据，可随时关闭…',renderArtifactDetail);}

function renderArtifactDetail(a) {
  const root=clear($('artifact-detail'));const heading=el('h2','detail-title',a.title||a.source_url||a.id);heading.id='artifact-dialog-title';root.append(heading);const meta=el('div','detail-meta');meta.append(badge(label(a.kind,KIND),'good'),badge(label(a.content_status,CONTENT)),badge(label(a.analysis_status,ANALYSIS)));root.append(meta,safeLink(a.source_url,'打开原始来源 ↗'));
  const grid=el('div','detail-grid'),main=el('div'),aside=el('aside','detail-aside');
  const findings=a.findings||[];const fs=section('问题 · 方法 · 结果 · 局限');if(findings.length){for(const f of findings){const n=el('div','finding');n.append(el('div','finding-label',label(f.kind,FINDING)),el('p','finding-statement',f.statement||f.quote||'未形成结论'),evidenceDetails(f));fs.append(n);}}else fs.append(el('p','small muted','尚未形成可展示的结构化发现。已取得的章节在下方保留。'));main.append(fs);
  const experiments=a.experiments||[];if(experiments.length){const e=section('实验结果与比较条件');for(const experiment of experiments){const data=experiment.data||experiment,n=el('article','experiment-card'),head=el('div','experiment-heading');head.append(el('strong','',textValue(data.metric)),el('span','experiment-value',data.value===null||data.value===undefined?'数值待核验':String(data.value)+(data.unit?' '+data.unit:'')));n.append(head);if(data.row_label)n.append(el('p','small muted','原表行：'+data.row_label));n.append(badge(label(data.result_origin,{author_reported:'作者报告 · 原表数值候选',third_party_reported:'第三方报告',platform_reproduced:'平台实际复现'}),'pending'),el('p','experiment-note',data.comparison_status==='temporarily_not_comparable'?'条件尚未核对，暂不可直接比较。':data.note||'比较前需核对数据集、基线、硬件与预算等条件。'));for(const [key,title] of [['dataset','数据集'],['split','数据划分'],['hardware','硬件'],['compute_budget','计算预算'],['baseline','比较基线']])if(data[key])n.append(pair(title,data[key]));n.append(evidenceDetails({quote:data.quote,locator:data.evidence_locator,evidence_id:experiment.evidence_id,claim_type:data.result_origin}),rawDetails('完整实验条件与提取状态',data));e.append(n);}main.append(e);}else{const e=section('实验结果与比较条件');e.append(el('p','small muted','尚无完成条件核对的结构化实验数值；原文结果不自动等于可直接比较的排名。'));main.append(e);}
  const sections=a.sections||[];if(sections.length){const original=section('已取得的原文章节');for(const s of sections){const d=el('details','data-details');d.append(el('summary','',s.heading||'正文'),el('p','evidence-locator',textValue(s.locator)),el('div','section-text',s.text));original.append(d);}main.append(original);}
  const identity=section('版本与采集范围');identity.append(pair('研究记录 ID',a.id),pair('当前版本',a.version||a.current_version),pair('数据截至',date(a.data_as_of||a.updated_at)),pair('最近成功检查',date(a.latest_successful_check_at||a.last_success_at||a.last_checked_at)));if(a.coverage)identity.append(rawDetails('查看正文与分析覆盖',a.coverage));if(a.metadata)identity.append(rawDetails('原始元数据',a.metadata));if(a.versions?.length)identity.append(rawDetails('版本历史（'+a.versions.length+'）',a.versions));aside.append(identity);
  const gaps=section('缺口与待核验');if(a.gaps?.length)gaps.append(gapsNode(a.gaps));else gaps.append(el('p','small muted','当前未记录额外缺口。此状态不代表完成独立事实核验。'));aside.append(gaps);
  const relation=section('实现与主体关联');if(a.relations?.length){for(const r of a.relations){const n=el('div','relation-item'),target=r.url||r.target_url||r.target;if(target)n.append(safeLink(target,r.title||r.target_name||target));else n.append(el('strong','',r.target_name||r.kind||r.relation_type||'关联记录'));n.append(el('p','small muted',label(r.status||r.verification_status,{pending_review:'关系待审核',unverified:'身份与归属待核验',confirmed:'已确认'})),rawDetails('关系依据',r));relation.append(n);}}else relation.append(el('p','small muted','当前未记录已确认的主体关联或官方实现。未找到与尚未检索分开处理。'));aside.append(relation);
  grid.append(main,aside);root.append(grid);
}

function renderSourceFilters(sources) {const select=$('source-category'),value=select.value;clear(select);const all=el('option','','全部类别');all.value='';select.append(all);for(const category of [...new Set(sources.map(s=>s.category).filter(Boolean))]){const option=el('option','',category);option.value=category;select.append(option);}select.value=value;}
function renderSources() {
  const query=$('source-search').value.trim().toLocaleLowerCase(),owned=$('source-owned').checked,category=$('source-category').value;const sources=state.sources.filter(s=>(!owned||s.owner_agent==='research-technology')&&(!category||s.category===category)&&(!query||(s.name+' '+s.original_url).toLocaleLowerCase().includes(query)));
  $('sources-count').textContent='当前 '+sources.length+' / 全部登记 '+state.sources.length;const root=clear($('sources-list'));if(!sources.length){empty(root,'没有符合筛选的来源','修改来源名称、类别或归属筛选。');return;}
  for(const s of sources){const row=el('article','source-row'),identity=el('div'),title=el('div','source-title');title.append(el('span','',s.name),badge(s.priority));identity.append(title,el('p','source-category',s.category));const link=safeLink(s.original_url,s.original_url);link.className='source-url';identity.append(link);const capability=el('div'),chips=el('div','state-chips');const states=s.states||{};for(const [key,name] of [['registered','已登记'],['entry_readable','入口可读'],['metadata_searchable','元数据'],['fulltext_available','全文'],['structured','结构化'],['continuous_updates','持续更新']])chips.append(badge((states[key]?'✓ ':'· ')+name,states[key]?'good':''));capability.append(chips,el('p','source-check','最近成功：'+date(s.last_success_at)+' · '+(s.connector==='not_connected'?'连接器未接通':s.connector||'连接状态未记录')));if(s.last_failure)capability.append(el('p','source-error',textValue(s.last_failure)));row.append(identity,capability);const scan=el('button','button subtle',s.owner_agent==='research-technology'?'检查入口':'其他 Agent');scan.type='button';scan.disabled=s.owner_agent!=='research-technology';scan.addEventListener('click',()=>scanSource(s,scan));row.append(scan);root.append(row);}
}
async function scanSource(source,button) {button.disabled=true;try{const data=await api('/api/jobs',{method:'POST',body:JSON.stringify({mode:'on_demand',scope:{provider:'official',url:source.original_url,source_id:source.source_id||source.id,entry_only:true},budget:{max_items:5,max_seconds:120}})});state.activeJob=data.id||data.job_id||data.job?.id;showMessage('已提交 '+source.name+' 的入口检查。登记状态不会代替实际检查结果。');await switchView('workbench');}catch(error){showMessage(error.message,true);}finally{button.disabled=false;}}

function libraryRequestState() {
  const request={query:$('library-query').value.trim(),layer:$('library-layer').value,bounds:libraryBounds(),
    includeUnknownDates:$('library-unknown-dates').checked,offset:state.libraryOffset,limit:state.libraryLimit,
    field:$('library-field').value,sort:$('library-sort').value,stage:$('library-stage').value,
    kind:$('library-kind').value||'all',category:$('library-category').value.trim()};
  window.TopicSearch?.enrichRequest(request);request.key=JSON.stringify(request);return request;
}
function libraryQueryLabel(request) {return request.query?'“'+request.query.slice(0,120)+(request.query.length>120?'…':'')+'”':'当前筛选范围';}
function libraryPending(request,text) {
  state.libraryTotal=null;$('library-count').textContent='正在检索…';$('library-pagination').classList.add('hidden');
  clear($('library-context')).append(el('span','status-dot'),el('span','',libraryQueryLabel(request)+' · 本次检索尚未完成'));
  empty(clear($('artifact-list')),'正在检索'+libraryQueryLabel(request),'本次结果和数量尚未取得，可以继续修改条件。');
  $('data-as-of').textContent='本次检索数据时间待取得';$('global-message').classList.add('hidden');libraryActivity(true,text);
}
function libraryFailure(request,error) {
  state.libraryTotal=null;$('library-count').textContent='本次结果不可用';$('library-pagination').classList.add('hidden');
  clear($('library-context')).append(el('span','status-dot error'),el('span','',libraryQueryLabel(request)+' · 搜索未完成，结果数量未知'));
  const root=clear($('artifact-list'));empty(root,libraryQueryLabel(request)+'的搜索未完成','本次未取得结果，不能据此判断没有相关研究。'+error.message);
  const retry=el('button','button secondary','重试本次搜索');retry.type='button';retry.id='library-retry';retry.addEventListener('click',()=>runLibrarySearch('replace',false));root.lastElementChild.append(retry);
  $('data-as-of').textContent='本次检索数据时间未取得';libraryActivity(false,'本次搜索未完成。请重试，或调整关键词和筛选条件。',true);
}
function currentRun(run) {return state.refreshRun===run&&state.view===run.view&&!run.controller.signal.aborted&&(!run.libraryRequest||run.libraryRequest.key===libraryRequestState().key);}
async function loadView(run) {
  const options={signal:run.controller.signal};
  if(run.view==='workbench'){
    const pending={unavailable:true,pending:true},data={overview:pending,summary:pending,pipeline:pending},errors=[];let successes=0;
    const draw=()=>{if(currentRun(run))renderOverview(data.overview,data.summary,data.pipeline);};draw();
    $('job-list-count').textContent='正在读取任务';
    if(!state.jobs.length)empty(clear($('jobs-list')),'正在读取研究任务','尚未取得任务数据，可以继续切换页面或检索研究资料。');
    const load=async(key,path,title,render)=>{try{const value=await api(path,options);if(currentRun(run)){successes++;data[key]=value;render?render(value):draw();}}catch(error){if(!currentRun(run))return;errors.push(title+'：'+error.message);data[key]={unavailable:true};if(key==='jobs'){$('job-list-count').textContent='任务数据暂不可用';if(!state.jobs.length)empty(clear($('jobs-list')),'任务数据暂不可用','本次读取失败，未将未知任务数量显示为0。可重试或继续检索研究资料。');}else draw();}};
    const loads=[load('overview','/api/overview','运行概况'),load('jobs','/api/jobs','研究任务',value=>renderJobs(items(value))),load('summary','/api/database-summary','分层统计'),load('pipeline','/api/pipeline/status','后台运行状态')];
    if(state.activeJob){const id=state.activeJob;loads.push(load('activeJob','/api/jobs/'+encodeURIComponent(id),'任务详情',value=>{if(state.activeJob===id)renderJobDetail(value);}));}
    await Promise.allSettled(loads);return {errors,successes};
  }
  if(run.view==='library'){
    syncLibraryFilters();
    const request=libraryRequestState();run.libraryRequest=request;
    const query=request.query,acquired=request.layer==='acquired',[start,end]=request.bounds,params=new URLSearchParams();
    if(!acquired&&start&&end&&start>end)throw new Error('起始日期应早于或等于结束日期。');
    if(!acquired&&$('library-scope').value==='custom'&&!start&&!end)throw new Error('请至少填写一个起始或结束日期，或选择全部历史。');
    if(query)params.set('q',query);
    if(!acquired){params.set('limit',request.limit);params.set('offset',request.offset);params.set('field',request.field);params.set('sort',request.sort);params.set('stage',request.stage);params.set('kind',request.kind);if(request.category)params.set('category',request.category);if(start)params.set('start_date',start);if(end)params.set('end_date',end);if(request.includeUnknownDates)params.set('include_unknown_dates','true');}
    libraryPending(request,'正在检索，可继续修改关键词或筛选…');
    if(window.TopicSearch?.active(request)){await window.TopicSearch.load(run,request,options);return {errors:[],successes:1};}
    const started=performance.now(),result=await api((acquired?'/api/artifacts':'/api/research-results')+'?'+params.toString(),options);
    if(currentRun(run)){if(acquired)renderArtifacts(items(result));else renderCandidates(result,request);$('data-as-of').textContent='数据截至 '+date(result.data_as_of);const ms=Math.round(performance.now()-started);libraryActivity(false,'已更新 · '+(ms<1000?ms+' 毫秒':(ms/1000).toFixed(1)+' 秒')+' · 数据截至 '+date(result.data_as_of));}
  }else{const result=await api('/api/sources',options);if(currentRun(run)){state.sources=items(result);renderSourceFilters(state.sources);renderSources();state.sourceLoaded=true;}}
  return {errors:[],successes:1};
}
async function refresh() {
  if(state.refreshing&&state.refreshRun?.view===state.view&&state.view==='workbench'){state.refreshRequested=true;return;}
  state.refreshRun?.controller.abort();state.refreshRequested=false;
  const run={view:state.view,controller:new AbortController()};state.refreshRun=run;state.refreshing=true;$('refresh-all').disabled=true;
  try{const result=await loadView(run);if(currentRun(run)){const connected=result?.successes>0;connection(connected,connected?(result?.errors?.length?'服务已连接 · 部分数据暂不可用':undefined):'服务暂不可用');if(result?.errors?.length)showMessage(result.errors.join('；'),true);else if($('global-message').classList.contains('error'))$('global-message').classList.add('hidden');}}catch(error){if(currentRun(run)){if(run.view==='library'){if(Number.isInteger(error.httpStatus))connection(true,'服务已连接 · 本次查询未完成');else if(error.networkFailure)connection(false);else if(error.requestTimedOut)connection(false,'服务响应待确认 · 本次读取超时');}else connection(false);showMessage(error.message,true);if(run.view==='library')libraryFailure(run.libraryRequest||libraryRequestState(),error);}}finally{if(state.refreshRun===run){state.refreshing=false;$('refresh-all').disabled=false;if(state.refreshRequested){state.refreshRequested=false;queueMicrotask(refresh);}}}
}
function syncLibraryFilters() {
  const acquired=$('library-layer').value==='acquired';
  document.querySelectorAll('[data-index-filter]').forEach(node=>{node.disabled=acquired;});
  $('library-custom-dates').classList.toggle('hidden',$('library-scope').value!=='custom');
  $('library-unknown-dates').disabled=acquired||$('library-scope').value==='all';
  $('library-search-help').textContent=acquired?'按已取得资料的标题检索；全库多字段、日期与处理状态筛选请选 L1。':'输入后自动检索；支持标题、作者、机构和标识符。部分常见中文主题支持关键词扩展，结果请结合原始来源核对。';
  const host=location.hostname,local=['127.0.0.1','localhost','::1','[::1]'].includes(host);
  $('library-share-note').textContent=local?'当前是本机地址；异机查看需要可访问的共享服务地址。':'链接保留检索条件；每次打开读取后台当前数据。';
  window.TopicSearch?.sync();
}
function libraryActivity(busy,text,error=false) {$('artifact-list').setAttribute('aria-busy',String(busy));$('library-status').textContent=text;$('library-status').classList.toggle('error',error);if(busy){$('library-previous').disabled=true;$('library-next').disabled=true;} }
const LIBRARY_DEFAULTS={'library-query':'','library-layer':'indexed','library-field':'all','library-kind':'research','library-stage':'all','library-sort':'relevance','library-category':'','library-scope':'all','library-start-date':'','library-end-date':'','library-page-size':'50'};
const LIBRARY_URL_KEYS={'library-query':'q','library-layer':'layer','library-field':'field','library-kind':'kind','library-stage':'stage','library-sort':'sort','library-category':'category','library-scope':'scope','library-start-date':'from','library-end-date':'to','library-page-size':'size'};
function restoreLibraryURL() {
  const params=new URLSearchParams(location.search);
  for(const [id,fallback] of Object.entries(LIBRARY_DEFAULTS)){if(id==='library-subtopic')window.TopicSearch?.sync();const node=$(id),value=params.get(LIBRARY_URL_KEYS[id]);node.value=value===null?fallback:value;if(node.tagName==='SELECT'&&node.selectedIndex<0)node.value=fallback;if(node.type==='date'&&node.value==='')node.value='';}
  $('library-query').value=$('library-query').value.slice(0,500);$('library-category').value=$('library-category').value.slice(0,32);$('library-unknown-dates').checked=params.get('unknown')==='1';
  state.libraryLimit=Number($('library-page-size').value);const offset=Number(params.get('offset')||0);state.libraryOffset=Number.isSafeInteger(offset)&&offset>=0&&offset<=1000000?offset:0;syncLibraryFilters();
}
function updateURL(mode='replace') {
  const url=new URL(location.href);url.hash=state.view;
  if(state.view==='library'){
    for(const [id,key] of Object.entries(LIBRARY_URL_KEYS)){const value=$(id).value;if(value===LIBRARY_DEFAULTS[id])url.searchParams.delete(key);else url.searchParams.set(key,value);}
    if($('library-unknown-dates').checked)url.searchParams.set('unknown','1');else url.searchParams.delete('unknown');
    if(state.libraryOffset)url.searchParams.set('offset',state.libraryOffset);else url.searchParams.delete('offset');
  }
  if(location.href!==url.href)history[mode==='push'?'pushState':'replaceState'](null,'',url);state.lastRouteURL=location.href;
}
function cancelLibraryTimer() {if(state.libraryTimer!==null)clearTimeout(state.libraryTimer);state.libraryTimer=null;}
function runLibrarySearch(mode='push',resetPage=true) {state.lastLibraryEditAt=Date.now();cancelLibraryTimer();if(resetPage)state.libraryOffset=0;state.libraryLimit=Number($('library-page-size').value);syncLibraryFilters();updateURL(mode);return refresh();}
function scheduleLibrarySearch() {
  state.lastLibraryEditAt=Date.now();cancelLibraryTimer();if(state.view!=='library')return;
  if(state.refreshRun?.view==='library')state.refreshRun.controller.abort();
  libraryPending(libraryRequestState(),state.libraryComposing?'等待中文输入完成…':'正在输入，稍后自动检索…');
  if(!state.libraryComposing)state.libraryTimer=setTimeout(()=>runLibrarySearch('replace'),400);
}
function resetLibrary() {for(const [id,value] of Object.entries(LIBRARY_DEFAULTS))$(id).value=value;$('library-unknown-dates').checked=false;return runLibrarySearch('push');}
async function copyLibraryLink() {
  updateURL('replace');const link=location.href;
  try{if(!navigator.clipboard?.writeText)throw new Error('Clipboard unavailable');await navigator.clipboard.writeText(link);$('library-share-note').textContent=['127.0.0.1','localhost','::1','[::1]'].includes(location.hostname)?'已复制。此地址仅本机可用，分享给别人需先配置共享访问。':'已复制检索链接，对方需具备该服务的访问权限。';}
  catch{const input=el('input','copy-link-fallback');input.type='text';input.readOnly=true;input.value=link;input.setAttribute('aria-label','当前检索链接，选中后复制');$('library-share-note').replaceChildren(el('span','','请复制：'),input);input.focus();input.select();}
}
async function switchView(view,{historyMode='push',restore=false}={}) {
  cancelLibraryTimer();if(state.readOnly)view='library';if(!['workbench','library'].includes(view))view='workbench';if(restore)restoreLibraryURL();state.view=view;
  for(const id of ['workbench','library'])$('view-'+id).classList.toggle('hidden',id!==view);
  document.querySelectorAll('[data-view]').forEach(button=>{const active=button.dataset.view===view;button.classList.toggle('active',active);if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');});
  const title={workbench:'研究工作台',library:'科研技术库'}[view];$('breadcrumb-current').textContent=title;document.title='科研技术 Agent · '+title;if(historyMode!=='none'||state.readOnly)updateURL(historyMode==='none'?'replace':historyMode);state.lastRouteURL=location.href;await refresh();
}

document.querySelectorAll('[data-view]').forEach(button=>button.addEventListener('click',()=>switchView(button.dataset.view)));
document.querySelector('.brand').addEventListener('click',event=>{event.preventDefault();switchView('workbench');});
$('refresh-all').addEventListener('click',()=>{cancelLibraryTimer();if(state.view==='library')updateURL('replace');refresh();});
$('job-provider').addEventListener('change',syncForm);$('job-mode').addEventListener('change',syncForm);$('job-form').addEventListener('submit',submitJob);
$('library-search').addEventListener('submit',event=>{event.preventDefault();if(!state.libraryComposing)runLibrarySearch('push');});
$('library-query').addEventListener('compositionstart',()=>{state.libraryComposing=true;cancelLibraryTimer();if(state.refreshRun?.view==='library')state.refreshRun.controller.abort();libraryPending(libraryRequestState(),'等待中文输入完成…');});
$('library-query').addEventListener('compositionend',()=>{state.libraryComposing=false;scheduleLibrarySearch();});
$('library-query').addEventListener('input',scheduleLibrarySearch);
$('library-layer').addEventListener('change',()=>runLibrarySearch('push'));
document.querySelectorAll('[data-index-filter]').forEach(node=>node.addEventListener(node.id==='library-category'?'input':'change',()=>node.id==='library-category'?scheduleLibrarySearch():runLibrarySearch('push')));
$('library-reset').addEventListener('click',resetLibrary);$('library-copy-link').addEventListener('click',copyLibraryLink);
document.querySelectorAll('[data-query]').forEach(button=>button.addEventListener('click',()=>{$('library-query').value=button.dataset.query;$('library-field').value='all';runLibrarySearch('push');}));
$('library-previous').addEventListener('click',()=>{state.libraryOffset=Math.max(0,state.libraryOffset-state.libraryLimit);runLibrarySearch('push',false);});
$('library-next').addEventListener('click',()=>{state.libraryOffset+=state.libraryLimit;runLibrarySearch('push',false);});
$('library-jump').addEventListener('submit',event=>{event.preventDefault();const page=Number($('library-page-number').value);if(!Number.isSafeInteger(page)||page<1)return;state.libraryOffset=(page-1)*state.libraryLimit;runLibrarySearch('push',false);});
$('source-search')?.addEventListener('input',renderSources);$('source-owned')?.addEventListener('change',renderSources);$('source-category')?.addEventListener('change',renderSources);
$('close-artifact').addEventListener('click',()=>$('artifact-dialog').close());
$('artifact-dialog').addEventListener('close',()=>{researchDetailRun?.abort();researchDetailRun=null;});
$('artifact-dialog').addEventListener('click',event=>{if(event.target===$('artifact-dialog')){const rect=$('artifact-dialog').getBoundingClientRect();if(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)$('artifact-dialog').close();}});
function routeFromLocation() {if(state.lastRouteURL===location.href)return;switchView(location.hash.slice(1)||'workbench',{historyMode:'none',restore:true});}
window.addEventListener('hashchange',routeFromLocation);window.addEventListener('popstate',routeFromLocation);
async function bootstrapResearchUI() {
  try {
    await window.TopicSearch?.ready;
    const access=await api('/api/access',{timeoutMs:10000});if(!['local','shared'].includes(access.mode))throw new Error('无法确认当前访问模式，请刷新重试。');
    state.readOnly=access.mode==='shared'||access.read_only===true;
    if(state.readOnly){document.body.classList.add('shared-mode');$('shared-logout').classList.remove('hidden');document.querySelectorAll('[data-view="workbench"],[data-view="sources"]').forEach(node=>{node.hidden=true;});document.querySelectorAll('#job-form input,#job-form select,#job-form button').forEach(node=>{node.disabled=true;});document.querySelector('.sidebar-note .local-address').textContent='共享浏览 · 后台数据每 30 秒检查更新';}
    else document.querySelector('.sidebar-note .local-address').textContent='本机 · '+location.host+' · 工作台每 30 秒检查更新';
    restoreLibraryURL();syncForm();document.body.classList.remove('access-pending');await switchView(state.readOnly?'library':location.hash.slice(1)||'workbench',{historyMode:'replace'});
  }catch(error){connection(false,'访问模式未确认');showMessage(error.message,true);}
}
document.addEventListener('DOMContentLoaded',bootstrapResearchUI,{once:true});
setInterval(()=>{if(!document.hidden&&!state.readOnly&&state.view==='workbench')refresh();},30000);
setInterval(()=>{if(!document.hidden&&state.readOnly&&state.view==='library'&&!state.refreshing&&!state.libraryTimer&&!state.libraryComposing&&Date.now()-state.lastLibraryEditAt>3000)refresh();},30000);

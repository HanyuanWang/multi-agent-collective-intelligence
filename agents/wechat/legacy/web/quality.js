'use strict';
function dqTime(value) {
  if(!value) return '尚无记录';
  const date=new Date(value);
  return Number.isNaN(date.getTime())?String(value):new Intl.DateTimeFormat('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false,timeZone:'Asia/Shanghai'}).format(date);
}

function dqLabel(value) {
  if(String(value || '').startsWith('SUPERSEDED'))return '已由后续修订替代 · 历史保留';
  if(String(value || '').startsWith('RETRACTED'))return '已撤回 · 历史保留';
  const labels = {QUARANTINED:'质量隔离待复核',REMOVED:'已从正式证据剔除',VERIFIED:'证据核验通过',PARTIALLY_VERIFIED:'部分字段有证据',UNVERIFIED:'待联网核验',
    NOT_REVIEWED:'尚未复核',PENDING:'待处理',RUNNING:'正在核验',COMPLETED:'本批处理结束',PARTIAL:'部分处理',
    INSUFFICIENT_EVIDENCE:'证据不足',NO_EVIDENCE:'未找到足够证据',CONFLICT:'证据冲突',CONFLICTED:'证据冲突',
    INVALID_CANDIDATE:'不是有效企业候选',REJECTED:'候选识别不成立',NAME_ERROR:'名称识别异常',
    NEEDS_REVIEW:'待人工复核',AGENT_VERIFIED:'Agent证据核验',OPEN:'待处理',RESOLVED:'已处理',AUTO_RESOLVED:'经后续证据自动解决',
    PROPOSED:'建议修订 · 未应用',APPLIED:'可信层已修订',APPLIED_TO_TRUSTED_LAYER:'可信层已修订',CORRECTED:'已按证据修订',SUPPORTED:'来源支持',
    LOCALLY_REVIEWED:'已作本地候选评估',ROLE_MISMATCH:'事件角色不匹配',CANDIDATE:'待联网核实候选',CORROBORATED:'部分相关证据',REVIEW_REQUIRED:'本批需继续复核',ENRICHED_TRUSTED_FIELD:'可信字段已补充',NORMALIZATION_ONLY:'仅格式归一化 · 非实质纠错',
    REFUTED:'来源反驳',SUPPORTS:'支持',REFUTES:'反驳',CONTEXT_ONLY:'仅背景',UNKNOWN:'未知',
    Company:'企业',Investor:'投资方',Person:'人物',Product:'产品',ResearchLab:'研究机构',Media:'媒体',University:'高校',Other:'其他/待分类',
    AUTH_REQUIRED:'等待合法授权',QUOTA_EXHAUSTED:'本地额度暂停',RATE_LIMITED:'服务端限流',FAILED:'核验失败',
    READY:'可执行',DEGRADED:'需检查',UNKNOWN_ENTITY:'身份未确认',ACTIVE:'当前有效',UNREVIEWED:'尚待规则复验'};
  return labels[value] || label(value) || String(value || '待核实');
}
function dqBadge(value) {
  const tone=['VERIFIED','SUPPORTED','SUPPORTS','APPLIED','APPLIED_TO_TRUSTED_LAYER','ENRICHED_TRUSTED_FIELD','CORRECTED'].includes(value)?'green':
    ['CONFLICT','CONFLICTED','REFUTES','REFUTED','INVALID_CANDIDATE','REJECTED','NAME_ERROR','ROLE_MISMATCH','FAILED','AUTH_REQUIRED'].includes(value)?'red':'amber';
  return `<span class="badge ${tone}">${esc(dqLabel(value))}</span>`;
}
function dqValue(value) {
  if(value==null || value==='') return '未披露 / 待核实';
  if(typeof value==='object') return JSON.stringify(value,null,2);
  return String(value);
}
function dqCount(value) {return value==null?'尚未形成':Number(value).toLocaleString('zh-CN');}
function dqMetric(metric) {
  if(!metric || metric.denominator==null) return '<strong>总量未知</strong>';
  const ratio=metric.ratio==null?'未形成可验分母':`${(Number(metric.ratio)*100).toFixed(1)}%`;
  return `<strong>${dqCount(metric.numerator)} / ${dqCount(metric.denominator)}</strong><span class="cell-secondary">${esc(ratio)}</span>`;
}
function dqNav(tab) {
  return `<div class="tabs delivery-tabs dq-tabs">${[['overview','质量总览'],['entities','企业身份'],['funding','融资核验'],['accounts','账号身份与检查'],['months','月份覆盖'],['corrections','版本化修订'],['reviews','人工复核'],['runs','核验批次']].map(([key,name])=>`<a class="${tab===key?'active':''}" href="#quality/${key}">${name}</a>`).join('')}</div>`;
}
function dqPager(data,tab) {
  if(!data || (!data.offset && !data.has_more)) return '';
  return `<div class="dq-pagination"><span>共 ${dqCount(data.total)} 条 · 本页 ${list(data).length} 条</span><div class="actions"><button class="button small" data-quality-offset="${Math.max(0,Number(data.offset)-Number(data.limit))}" ${!data.offset?'disabled':''}>上一页</button><button class="button small" data-quality-offset="${Number(data.offset)+Number(data.limit)}" ${!data.has_more?'disabled':''}>下一页</button></div></div>`;
}
function dqFilters(tab,choices=[]) {
  return `<form class="filters dq-filters" id="quality-filter"><input name="q" aria-label="搜索核验记录" placeholder="搜索原始名称、规范名、账号或月份" value="${esc(state.filters.qualityQ || '')}">${choices.length?`<select name="status" aria-label="核验状态">${choices.map(([value,name])=>`<option value="${value}" ${state.filters.qualityStatus===value?'selected':''}>${name}</option>`).join('')}</select>`:''}<button class="button">筛选</button></form>`;
}
function dqRunNote(data) {
  const run=data.run || data.review_window;
  return `<div class="notice"><p>${run?`本轮核验窗口：${esc(dqTime(run.window_start))} 至 ${esc(dqTime(run.latest_window_end || run.window_end))}。原全量批次与 ${run.campaign_run_ids?.length || 1} 个关联批次共同展示；原冻结范围单独保留。`:'尚未创建核验批次；未处理与未找到证据均不等于事实错误。'}<span class="cell-secondary">快照时间 ${esc(dqTime(data.cutoff_at))} · 数字来自真实数据库，主体、月份、文章与事实使用不同分母。</span></p></div>`;
}
function dqEvidence(claim) {
  const supplied=list(claim.evidence),current=supplied.filter(e=>e.validity_status==='ACTIVE' && claim.evidence_policy_version && e.validated_by===claim.evidence_policy_version);
  const historical=[...list(claim.historical_evidence),...supplied.filter(e=>!current.includes(e))];
  const decision=claim.current_decision,version=decision?`<div class="small-note">当前判定 v${Number(decision.version)} · ${esc(decision.agent_version || '')} · ${esc(dqTime(decision.created_at))}</div>`:'<div class="small-note">尚无可对应的当前判定版本</div>';
  const render=(e,history)=>`<div class="dq-evidence">${dqBadge(e.validity_status || 'UNREVIEWED')} ${history?`<span class="small-note">历史断言：${esc(dqLabel(e.relation))}，不参与当前判定</span>`:dqBadge(e.relation)} ${external(e.source?.url || e.source?.canonical_url,e.source?.publisher || e.source?.title || '实际访问来源')}<blockquote>${esc(e.quote || '')}</blockquote><div class="small-note">${e.independent_external?'独立外部证据':'同源披露 / 背景证据'} · 发布 ${esc(e.source?.published_at || '未知')} · 访问 ${esc(dqTime(e.source?.accessed_at))}<br>复验规则 ${esc(e.validated_by || '尚无记录')} · 复验时间 ${esc(dqTime(e.validated_at))}${e.invalid_reason?`<br>撤回原因：${esc(e.invalid_reason)}`:''}</div><details><summary>查询与来源组</summary><p class="small-note">查询：${esc(e.query || '')}<br>来源组：${esc(e.independence_group || '未分组')}<br>段落：${esc(e.paragraph_id || '')}</p></details></div>`;
  return version+(current.length?current.map(e=>render(e,false)).join(''):'<span class="small-note">无当前判定规则有效证据，不能据历史断言标记已核实。</span>')+(historical.length?`<details><summary>${historical.length} 条历史证据 · 不参与当前判定</summary>${historical.map(e=>render(e,true)).join('')}</details>`:'');
}
function dqClaimTable(claims) {
  if(!claims?.length)return empty('尚无字段级核验记录','原始披露保留；没有真实外部证据的字段不会进入可信层。');
  return table(['字段 / 原始值','候选或可信值','判定与理由','真实来源证据'],claims.map(c=>`<tr><td><strong>${esc(labels[c.field] || c.field)}</strong><pre class="dq-value">${esc(dqValue(c.raw_value))}</pre></td><td><pre class="dq-value">${esc(dqValue(c.proposed_value))}</pre>${c.status!=='VERIFIED'?'<span class="small-note">此列不代表已核实字段</span>':''}</td><td>${dqBadge(c.status)}<p class="small-note">${esc(c.reason || '')}</p>${c.verified_at?`<time>${esc(dqTime(c.verified_at))}</time>`:''}${c.decisions?.length?`<details><summary>${c.decisions.length} 个判定版本</summary>${c.decisions.map(d=>`<p class="small-note">v${Number(d.version)} · ${esc(dqLabel(d.status))} · ${esc(dqTime(d.created_at))}<br>${esc(d.reason || '')}</p>`).join('')}</details>`:''}</td><td>${dqEvidence(c)}</td></tr>`));
}
function dqCorrectionTable(rows) {
  return rows.length?table(['记录 / 字段','旧值','新值','原因 / 证据','修订状态'],rows.map(r=>`<tr><td>${esc(r.record_type)}<span class="cell-secondary">${esc(r.raw_record_id)}</span><strong>${esc(labels[r.field] || r.field)}</strong></td><td><pre class="dq-value">${esc(dqValue(r.old_value))}</pre></td><td><pre class="dq-value">${esc(dqValue(r.new_value))}</pre></td><td>${esc(r.reason)}<span class="cell-secondary">证据ID：${esc(list(r.evidence_ids).join('、') || '未形成')}</span><span class="cell-secondary">${esc(r.agent_version || '')} · ${esc(dqTime(r.corrected_at))}</span></td><td>${dqBadge(r.status)}<span class="cell-secondary">${r.manual_confirmed?'已人工确认':'未作人工确认声明'}</span></td></tr>`)):empty('暂无版本化修订','未核验的值保留候选；无证据时不会强行纠错。');
}
function dqEntitySummary(row) {
  if(!row)return '<span class="small-note">核验记录尚未读取</span>';
  return `${dqBadge(row.identity_status)}${['INVALID_CANDIDATE','ROLE_MISMATCH'].includes(row.local_assessment_status)?dqBadge(row.local_assessment_status):''}<span class="cell-secondary">${esc(dqLabel(row.entity_type))} · ${row.normalized_name?`候选标准名 ${esc(row.normalized_name)}`:'标准名待核实'}</span><span class="cell-secondary">${row.last_attempted_at?`最近尝试 ${esc(dqTime(row.last_attempted_at))} · `:''}${row.last_verified_at?`核验成功 ${esc(dqTime(row.last_verified_at))}`:'尚无核验通过记录'} · ${dqCount(row.independent_source_count)} 个独立来源组</span>`;
}
function dqCompanyListNote() {
  return state.qualityLoadError?`<div class="notice warn"><p>${esc(state.qualityLoadError)}</p><p>候选资料仍保留；核验状态尚未读取，不能视为已核实。</p></div>`:'<div class="notice"><p>候选名称可能仍有识别错误。已核验实体、字段证据、冲突和修订在核验中心单独展示。</p></div>';
}
function dqCompanyQuality(company) {
  const row=company._quality;
  if(!row)return panel('实体与字段核验',`<div class="panel-body"><p>${esc(company._quality_error || '尚未读取核验记录')}</p><p class="small-note">此档案保留原始提及，不代表可信实体。</p></div>`);
  return panel('实体与字段核验',`<div class="panel-body">${dqEntitySummary(row)}<p class="small-note">${row.conflicts?.length || 0} 个已登记冲突 · ${row.corrections?.length || 0} 条修订。${row.canonical_name?`可信名 ${esc(row.canonical_name)}`:'尚无进入可信层的规范实体。'}</p><a href="#quality/entity/${encodeURIComponent(company.id)}">查看字段级核验、原文与外部证据、修订历史 →</a></div>`);
}
function dqEntityDetail(row) {
  return heading(row.canonical_name || row.normalized_name || row.raw_name,'原始提及、实体角色、联网证据与可信字段分开展示。','<a class="button" href="#quality/entities">← 企业核验清单</a>')+dqNav('entities')+
    panel('实体身份',`<div class="panel-body"><div class="detail-grid"><div><div class="detail-label">原始提及</div><strong>${esc(row.raw_name)}</strong></div><div><div class="detail-label">候选规范名</div>${esc(row.normalized_name || '待核实')}</div><div><div class="detail-label">可信实体</div>${esc(row.canonical_name || '未进入可信层')}</div><div><div class="detail-label">类型 / 状态</div>${dqEntitySummary(row)}</div><div><div class="detail-label">企业官网</div>${external(row.website) || '尚无核实官网'}</div><div><div class="detail-label">AI业务相关性</div>${esc(dqLabel(row.ai_relevance))}</div><div><div class="detail-label">可信中文名 / 英文名</div>${esc(row.trusted_entity?.chinese_name || "尚未核实")} / ${esc(row.trusted_entity?.english_name || "尚未核实")}</div><div><div class="detail-label">已核实别名</div>${esc(dqValue(row.trusted_entity?.aliases))}</div><div><div class="detail-label">实体匹配置信度</div>${row.trusted_entity?.confidence!=null?Number(row.trusted_entity.confidence).toFixed(2):"尚未形成可信匹配"}</div><div><div class="detail-label">人工审核状态</div>${esc(dqLabel(row.review_status))}</div></div><p class="small-note">${row.assessment?esc(dqValue(row.assessment.assessment)):'尚未执行候选评估。'}<br>来源数量不投票决定事实；转载同一公告不作为多个独立证据。</p><a href="#company/${encodeURIComponent(row.raw_company_id)}">查看原始候选档案 →</a></div>`)+
    panel('字段级核验',dqClaimTable(row.claims || []))+panel('修正历史',dqCorrectionTable(row.corrections || []))+
    panel('冲突与待人工复核',row.reviews?.length?table(['原因','状态','冲突值'],row.reviews.map(r=>`<tr><td>${esc(r.reason)}</td><td>${dqBadge(r.status)}</td><td><pre class="dq-value">${esc(dqValue(r.conflict_values))}</pre></td></tr>`)):empty('当前没有已登记复核任务','这不表示未核实字段自动通过。'));
}
function dqOverview(data) {
  const c=data.counts || {},m=data.metrics || {};
  const cards=[['账号身份确认',m.account_identity],['月份完整覆盖',m.historical_coverage],['已存记录文字完整',m.text_reading],['已知媒体完整',m.complete_media_reading],['候选企业身份核验',m.entity_identity],['融资完整字段核验',m.funding_all_fields]];
  return dqRunNote(data)+`<div class="stat-grid">${cards.map(([name,metric])=>`<div class="stat"><div class="stat-label">${name}</div><div class="dq-metric">${dqMetric(metric)}</div><p class="small-note">${esc(metric?.basis || '')}</p></div>`).join('')}</div>`+
    panel('已发现异常与复核进度',`<div class="panel-body"><div class="detail-grid">${[['规则识别疑似错误 / 角色错位',c.company_name_errors],['字段冲突',c.conflict_claims],['可信层已应用实质修订',c.corrections_applied],['格式归一化 · 不计实质纠错',c.normalizations],['待核修订建议',c.corrections_proposed],['已被后续版本替代的修订',c.corrections_superseded],['已按规则撤回的历史修订',c.corrections_retracted],['人工复核任务',c.human_review_open],['实际执行过账号检索',c.actual_account_checks]].map(([name,n])=>`<div><div class="detail-label">${name}</div><strong>${dqCount(n)}</strong></div>`).join('')}</div><p class="small-note">${esc(data.denominator_note || '')} 已作本地候选评估 ${dqCount(c.entities_reviewed)} / ${dqCount(c.candidate_companies_raw)}；规则提示是待审线索，不计为外部确认的纠正；尚未核验的记录不作正确或错误判定。</p></div>`)+
    panel('重新计算的统计口径',table(['口径','真实记录数','解释'],[
      ['冻结主体成员',c.frozen_members,`${dqCount(c.distinct_subjects)} 个去重主体；不是已验证账号数`],
      ['历史稳定标识',c.stable_mapped,`${dqCount(c.unmapped)} 个成员尚无标识；历史标识不等于本轮确认`],
      ['原账号月份台账',c.months,`${dqCount(c.known_total_months)} 个月份有已知发布总数`],
      ['唯一文章记录',c.articles_unique,`原表 ${dqCount(c.articles_raw)} 条；全文、部分与标题分别保留`],
      ['候选企业原记录',c.candidate_companies_raw,`原全量基线 ${dqCount(c.campaign_company_baseline)}，增量目标 ${dqCount(c.additional_company_targets)}；含误识别与未审候选`],
      ['当前版本活跃事实',c.active_current_facts,`全版本原事实 ${dqCount(c.facts_all_versions)} 条；不是独立核实数量`],
      ['原始融资事件',c.funding_events_raw,`原全量基线 ${dqCount(c.campaign_funding_baseline)}，增量目标 ${dqCount(c.additional_funding_targets)}；与字段主张、纠错行和来源数不同分母`],
    ].map(([name,n,note])=>`<tr><td>${name}</td><td>${dqCount(n)}</td><td>${esc(note)}</td></tr>`)))+
    panel('采集限制原因',table(['真实状态','记录数'],Object.entries(data.collection_restrictions || {}).map(([key,n])=>`<tr><td>${dqBadge(key)}</td><td>${dqCount(n)}</td></tr>`)))+
    panel('可追溯审计交付',`<div class="panel-body actions">${[['diagnosis','诊断与统计'],['accounts','账号与限制清单'],['months','新请求月份窗口'],['frozen_months','原冻结月份台账'],['entities','逐条企业复核'],['funding','融资字段复核'],['corrections','修订对照'],['reviews','人工复核清单']].map(([key,name])=>`<a class="button" href="/api/quality/export/${key}.json" download>${name} ↓</a>`).join('')}</div><div class="panel-body small-note">未形成可验发布总量，不显示账号全量历史文章召回率。全文读取比例只针对已知入库子集。</div>`);
}
function dqEntities(data) {
  const rows=list(data);
  return dqRunNote(data)+`<section class="panel"><div class="toolbar">${dqFilters('entities',[['','全部候选'],['VERIFIED','身份有证据'],['PENDING','待处理'],['INVALID_CANDIDATE','识别异常'],['INSUFFICIENT_EVIDENCE','证据不足']])}<span class="count">${dqCount(data.total)} 条原始候选</span></div>${rows.length?table(['原始提及 / 候选规范名','实体类型与身份','联网与来源','冲突 / 修订','证据详情'],rows.map(r=>`<tr><td><strong>${esc(r.raw_name)}</strong><span class="cell-secondary">${esc(r.normalized_name || '规范名待核实')}</span>${r.canonical_name?`<span class="cell-secondary">可信名：${esc(r.canonical_name)}</span>`:''}</td><td>${dqBadge(r.identity_status)}<span class="cell-secondary">${esc(dqLabel(r.entity_type))} · ${esc(dqLabel(r.review_status))}</span></td><td>最近联网 ${esc(dqTime(r.last_attempted_at))}<span class="cell-secondary">最近核实 ${esc(dqTime(r.last_verified_at))}</span><span class="cell-secondary">${dqCount(r.source_count)} 来源 / ${dqCount(r.independent_source_count)} 独立组</span>${external(r.website,'核实官网')}</td><td>${r.conflicts?.length || 0} 个冲突<span class="cell-secondary">${r.corrections?.length || 0} 条修订</span></td><td><a href="#quality/entity/${encodeURIComponent(r.id)}">字段、原文与修订 →</a></td></tr>`)):empty('当前筛选下没有候选记录','空列表不代表所有企业均已核实。')}${dqPager(data,'entities')}</section>`;
}
function dqFunding(data) {
  const rows=list(data),mode=state.filters.qualityStatus || 'VERIFIED';
  return dqRunNote(data)+`<div class="notice ${mode==='VERIFIED'?'':'warn'}"><p>${mode==='VERIFIED'?'默认只展示全部所需字段通过证据核验的融资事件。':'此分区显示原始候选或部分核验记录，不是已核实融资事件。'} 金额、估值、累计融资和基金规模分别判断；无证据不强行选值。</p></div>`+
    `<section class="panel"><div class="toolbar">${dqFilters('funding',[['VERIFIED','仅已核实融资'],['RAW','原始候选 / 部分核验'],['CONFLICT','存在字段冲突']])}<span class="count">${dqCount(data.total)} 条</span></div>${rows.length?table(['企业 / 事件身份','原始披露','规范字段与判定','证据与原文对照'],rows.map(r=>`<tr><td><strong>${esc(r.entity?.canonical_name || r.raw_company_name)}</strong>${dqBadge(r.status)}<span class="cell-secondary">原始名称：${esc(r.raw_company_name)}</span>${r.entity?external(r.entity.website,'企业官网'):''}</td><td>${r.raw_description_deferred?`<p>原始披露保留，按需读取完整上下文。</p><a href="#quality/funding-event/${encodeURIComponent(r.id)}">查看本条原始披露与核验证据 →</a>`:`<pre class="dq-value">${esc(dqValue(r.raw_description))}</pre>`}<span class="small-note">${esc(dqValue(r.raw_fields))}</span></td><td><pre class="dq-value">${esc(dqValue(r.fields))}</pre><details><summary>各字段状态</summary><pre class="dq-value">${esc(dqValue(r.field_statuses))}</pre></details></td><td><span class="small-note">${dqCount(r.source_count)} 来源 / ${dqCount(r.independent_source_count)} 独立组 · ${esc(dqTime(r.last_verified_at))}</span><details><summary>展开字段级原文、查询与外部证据</summary>${dqClaimTable(r.claims || [])}</details>${r.corrections?.length?`<details><summary>修订历史</summary>${dqCorrectionTable(r.corrections)}</details>`:''}</td></tr>`)):empty(mode==='VERIFIED'?'暂无全部字段核验通过的融资事件':'此筛选下暂无候选事件','未将未核验融资混入已核实列表。')}${dqPager(data,'funding')}</section>`;
}
function dqAccounts(data) {
  return dqRunNote(data)+`<section class="panel"><div class="toolbar">${dqFilters('accounts')}<span class="count">${dqCount(data.total)} 个冻结成员</span></div>${table(['主体 / 账号 / 标识','身份依据','监控与真实检查','目录与正文','限制与后续'],list(data).map(r=>`<tr><td><strong>${esc(r.subject)}</strong><span class="cell-secondary">${esc(r.account_name || '未确认账号')}</span><span class="cell-secondary">${esc(r.stable_id || '没有稳定标识')}</span>${external(r.official_url,'登记官网')}</td><td>${r.identity_corroborated?dqBadge('VERIFIED'):dqBadge('UNVERIFIED')}<span class="cell-secondary">${esc(label(r.identity_status))}</span><details><summary>身份记录与观察</summary><pre class="dq-value">${esc(dqValue(r.identity_evidence))}</pre><pre class="dq-value">${esc(dqValue(r.identity_observations))}</pre></details></td><td>${r.monitor_configured?'监控已配置':'未配置账号监控'}<span class="cell-secondary">${r.actual_account_check_executed?'已实际发出账号检索请求':'没有实际账号检索请求'}</span><span class="cell-secondary">最近实际检索 ${esc(dqTime(r.last_actual_check_at))}</span>${r.last_actual_check_status?dqBadge(r.last_actual_check_status):''}</td><td>${dqCount(r.known_directory_entries)} 条已知账号目录<span class="cell-secondary">文字完整 ${dqCount(r.text_complete_known_entries)} · 媒体完整 ${dqCount(r.full_verified_known_entries)}</span><span class="cell-secondary">官网补充 ${dqCount(r.official_supplement_entries)}，不算微信原文</span></td><td>${dqBadge(r.history_capability)}<p class="small-note">${esc(r.blocking_reason)}</p></td></tr>`))}${dqPager(data,'accounts')}</section>`;
}
function dqMonths(data) {
  return dqRunNote(data)+`<div class="notice"><p>${esc(data.note || '')}<span class="cell-secondary">原冻结 ${dqCount(data.frozen_total)} 个月份行保持不变；按新请求窗口重算 ${dqCount(data.requested_total)} 个账号月份，包含今日增量区间。</span></p></div><section class="panel"><div class="toolbar">${dqFilters('months')}<span class="count">${dqCount(data.total)} 个账号月份</span></div>${table(['主体 / 月份','台账状态 / 实际请求','发现与完整文字','覆盖范围','下一次补采'],list(data).map(r=>`<tr><td><strong>${esc(r.subject)}</strong><span class="cell-secondary">${esc(r.account_name || '')} ${esc(r.month)}</span></td><td>${dqBadge(r.status)}<span class="cell-secondary">月份任务真实网络次数 ${dqCount(r.actual_month_network_attempts)}</span><span class="cell-secondary">本地任务${r.local_month_task_claimed?'已执行':'未执行'}，不等于已检索</span></td><td>${dqCount(r.known_entries)} 已知资料 / ${dqCount(r.text_complete_known)} 完整文字<span class="cell-secondary">其中官网补充 ${dqCount(r.official_supplement_known)}，不算微信原文</span><span class="cell-secondary">标题/部分 ${dqCount(r.summary_or_title_known)} · 受限 ${dqCount(r.unreadable_known)}</span></td><td>${esc(dqTime(r.range_start))} — ${esc(dqTime(r.range_end))}<span class="cell-secondary">${r.window_extended_beyond_frozen?"含原冻结范围未覆盖的增量区间；尚待实际检索":"原冻结范围内"}</span><span class="cell-secondary">发布总量 ${r.published_total==null?'未知':dqCount(r.published_total)}</span></td><td>${esc(r.next_strategy)}<p class="small-note">${esc(r.blocking_reason)}</p></td></tr>`))}${dqPager(data,'months')}</section>`;
}
function dqLedger(data,tab) {
  const rows=list(data);
  if(tab==='corrections')return dqRunNote(data)+panel('版本化字段修订',dqCorrectionTable(rows))+dqPager(data,tab);
  if(tab==='reviews')return dqRunNote(data)+panel('人工复核任务',rows.length?table(['原始记录','原因 / 冲突','状态','登记时间'],rows.map(r=>`<tr><td>${esc(r.record_type)}<span class="cell-secondary">${esc(r.raw_record_id)}</span>${r.record_type==='company'?`<a href="#quality/entity/${encodeURIComponent(r.raw_record_id)}">企业证据 →</a>`:''}</td><td>${esc(r.reason)}<pre class="dq-value">${esc(dqValue(r.conflict_values))}</pre></td><td>${dqBadge(r.status)}</td><td>${esc(dqTime(r.created_at))}</td></tr>`)):empty('尚无人工复核任务','尚未核验不等于无需审核。'))+dqPager(data,tab);
  return panel('真实核验批次',rows.length?table(['批次 / Agent版本','状态','核验窗口','实际统计','时间'],rows.map(r=>`<tr><td><strong>${esc(r.id)}</strong><span class="cell-secondary">${esc(r.agent_version)}</span></td><td>${dqBadge(r.status)}</td><td>${esc(dqTime(r.window_start))} 至 ${esc(dqTime(r.window_end))}</td><td><pre class="dq-value">${esc(dqValue(r.counts))}</pre></td><td>开始 ${esc(dqTime(r.started_at))}<span class="cell-secondary">结束 ${esc(dqTime(r.finished_at))}</span></td></tr>`)):empty('尚未创建核验批次','批次任务必须真实执行后才出现结果。'))+dqPager(data,tab);
}
function dqFundingDetail(row) {
  return heading(row.entity?.canonical_name || row.raw_company_name || '融资事件原始记录','原始披露、当前有效核验与历史审计分别展示。','<a class="button" href="#quality/funding">← 融资核验清单</a>')+dqNav('funding')+
    panel('当前状态与证据可用性',`<div class="panel-body">${dqBadge(row.status)}<p>${esc(row.status_reason || '尚未完成全部字段核验。')}</p><p>历史判定：${dqBadge(row.historical_status || 'NOT_REVIEWED')}；历史判定不能替代当前有效证据。</p><p>${esc(row.corpus_quality?.reason || '')}</p><p>本页展示单条原始事件，不表示本事件已经核实；字段结论与来源见下方。</p></div>`)+
    panel('保存的原始披露',`<div class="panel-body"><pre class="dq-value">${esc(dqValue(row.raw_description))}</pre><p>${esc(dqValue(row.raw_fields))}</p></div>`)+
    panel('规范字段与当前判定',`<div class="panel-body"><pre class="dq-value">${esc(dqValue(row.fields))}</pre><pre class="dq-value">${esc(dqValue(row.field_statuses))}</pre></div>`)+
    panel('字段级原文与核验证据',dqClaimTable(row.claims || []))+
    panel('保留的修订历史',dqCorrectionTable(row.corrections || []));
}
async function loadQuality(route,pageApi=api) {
  const tab=route[1] || 'overview';state.filters.qualityTab=tab;
  if(tab==='funding-event') {
    const data=await pageApi(`/api/quality/funding/${encodeURIComponent(decodeURIComponent(route[2] || ''))}`);
    return {data,html:dqFundingDetail(data)};
  }
  if(tab==='entity') {
    const data=await pageApi(`/api/quality/entities/${encodeURIComponent(decodeURIComponent(route[2] || ''))}`);
    return {data,html:dqEntityDetail(data)};
  }
  const allowed=['overview','entities','funding','accounts','months','corrections','reviews','runs'];
  if(!allowed.includes(tab))throw new Error('未知数据质量页面');
  if(state.filters.qualityLastTab!==tab){state.filters.qualityOffset=0;state.filters.qualityStatus=tab==='funding'?'VERIFIED':'';state.filters.qualityLastTab=tab;}
  const params=new URLSearchParams({limit:'50',offset:String(state.filters.qualityOffset || 0)});
  if(state.filters.qualityQ)params.set('q',state.filters.qualityQ);
  if(state.filters.qualityStatus)params.set('status',state.filters.qualityStatus);
  const data=await pageApi(`/api/quality/${tab}${tab==='overview'?'':'?'+params}`);
  const render={overview:dqOverview,entities:dqEntities,funding:dqFunding,accounts:dqAccounts,months:dqMonths};
  const html=heading('数据质量与核验中心','先核实身份和融资字段，再进入可信事实层；原始数据与修订证据完整保留。')+dqNav(tab)+(render[tab]?render[tab](data):dqLedger(data,tab));
  return {data,html};
}

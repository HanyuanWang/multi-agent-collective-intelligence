'use strict';

const $ = (selector, root = document) => root.querySelector(selector);
const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const state = {page: 'sources', data: null, alphapai: null, alphaAuth: null, alphaPollTimer: null, loadId: 0, loading: false, pendingLoads: 0, filters: {}, toastTimer: null};
const labels = {
  research: 'AI行业研究资料库', overview: '情报总览', delivery: '近两年数据交付', companies: '历史企业候选', quality:'数据质量与核验', industry: '行业深度研究', sources: '公众号与来源库', articles: '全文文章库', operations: '采集与运行中心',
  COMPLETED:'已完成', PARTIAL:'部分完成', BLOCKED:'阻塞待解决', PAUSED_BUDGET:'预算暂停', FAILED:'失败', RUNNING:'运行中', PAUSED:'已暂停', PENDING:'待判定', RELATED:'相关', UNRELATED:'不相关', UNPROCESSED:'尚未处理', TOTAL_UNKNOWN:'总量未知', RESTRICTED:'访问受限', VERIFIABLE_COMPLETE:'完整性有依据', FROZEN_SCOPE:'冻结范围', UNMATCHED_SUPPLEMENT:'范围待映射补充', HISTORICAL:'历史窗口', INCREMENTAL:'增量窗口', OUTSIDE_WINDOW:'窗口外补充', DATE_UNKNOWN:'发布时间未知', UNTESTED:'待验证',
  FULL_VERIFIED: '全文结构核验通过', TEXT_COMPLETE_ASSETS_PARTIAL: '正文完整 · 附件待核', PARTIAL_CONTENT: '部分正文', TITLE_ONLY: '仅标题线索', ACCESS_RESTRICTED: '访问受限', PARSE_FAILED: '解析失败',
  wechat: '微信公众号', official: '官方网站', rss: '订阅源', authorized_api: '授权数据接口', manual: '人工导入', html: 'HTML 文件', markdown: 'Markdown 文件', pdf: 'PDF 文件',
  company: '企业', funding: '融资事件', team: '团队', product: '产品', business: '业务', technology: '技术路线', market: '市场数据', policy: '政策', viewpoint: '机构观点', cooperation: '商业合作', patent: '专利', paper: '科研成果', event: '重要事件',
  pending: '等待处理', queued: '等待处理', running: '处理中', completed: '已完成', succeeded: '已完成', success: '成功', failed: '失败', retry: '等待重试', retrying: '等待重试', retry_wait: '等待重试', restricted: '访问受限', cancelled: '已取消', interrupted: '已中断', dead: '重试耗尽', needs_authorization: '需要授权',
  enabled: '已启用', disabled: '未启用', available: '可用', configured: '已配置', unconfigured: '未配置', not_configured: '未配置', unavailable: '暂不可用', unknown: '待核实', unverified: '待核实', verified: '已核验', historical_evidence: '历史身份依据 · 待复验', source_reported: '原文披露 · 待独立核验', candidate: '候选企业',
  fact: '事实披露', opinion: '观点', startup: '企业投资', industry_research: '行业研究', deterministic: '规则提取', model: '模型提取',
  company_name: '公司名称', registered_name: '注册主体', aliases: '公司别名', founded_at: '成立时间', industry_name: '所属行业', sector: '细分赛道', technical_direction: '技术方向', main_business: '主要业务', product_name: '核心产品', founder: '创始人', cofounder: '联合创始人', executive: '核心高管', education: '教育经历', experience: '任职经历', team_size: '团队规模', round: '融资轮次', amount: '融资金额', amount_raw: '融资金额', currency: '币种', investors: '投资机构', lead_investors: '领投机构', follow_investors: '跟投机构', pre_money_valuation: '投前估值', post_money_valuation: '投后估值', customer: '客户', revenue: '收入', market_size: '市场规模', growth_rate: '增长率', production: '产能', shipment: '出货量', sales: '销量', price: '价格', cost: '成本', supply_demand: '供需数据', competition: '竞争格局', technical_route: '技术路线', bottleneck: '技术瓶颈', maturity: '技术成熟度', definition: '行业定义', supply_chain: '产业链', commercialization: '商业化进展', metric: '指标', value: '数值', unit: '单位', period: '时间', time: '时间', scope: '统计范围', basis: '统计口径', speaker: '观点提出者', name: '名称', role: '角色', announcement_date: '披露时间', event_date: '事件时间', quote: '原文证据', missing_fields: '待补充字段', amount_type: '金额类型', total_funding: '累计融资', financing: '融资事件', description: '内容', statement: '原文表述', institution: '机构', raw: '原始表述', title: '标题', industry_data: '行业数据', policy_event: '政策事件',
  can_search: '历史检索', can_read: '全文读取', can_subscribe: '订阅', can_incremental: '增量更新', full_text: '全文读取', search: '文章检索', subscription: '订阅', incremental: '增量更新', requires_auth: '需要授权', paid: '付费来源',
  history: '历史检索', authorization: '访问权限', authorization_required: '需要授权', rules_only: '本地规则提取', identity_verified: '身份已核验', payment_verified: '支付关系已核验', author_identity_verified: '作者身份已核验', paper_author_link: '论文作者关联', reported_name: '原文名称', standard_name: '标准名称', amount_original: '原始金额', reported_value: '原文披露', reported_statement: '原文表述', funding_event: '单轮融资', team_member: '团队成员', team_background: '团队经历', legal_name: '注册主体', revenue_disclosure: '收入披露', commercial_relationship: '商业合作', research_disclosure: '科研披露', research: '科研成果', industry_definition: '行业定义', industry_chain: '产业链', technology_route: '技术路线', technology_principle: '技术原理', technology_maturity: '技术成熟度', technology_bottleneck: '技术瓶颈', research_result: '科研成果', price_cost: '价格与成本', capacity_shipment: '产能与出货量', attributed_viewpoint: '署名观点', attribution: '观点提出者', missing_context: '待补充口径', context_complete: '统计口径完整', event_kind: '事件类型', reported_single_round: '单轮融资披露', historical_basis: '历史验证依据', account_alias: '账号别名', book_id: '历史订阅标识', current_reverification: '本次已复验',
  needs_login: '等待微信读书登录', weread: '微信读书授权采集', weread_web_session: '微信读书网页会话',
  identity:'企业身份',AUTH_REQUIRED:'等待合法授权',QUOTA_EXHAUSTED:'本地额度暂停',RATE_LIMITED:'服务端限流',
  CORROBORATED_EXISTING_IDENTITY:'既有身份获得官网佐证', CANDIDATE_LINKS:'发现候选链接 · 待核实', QR_ONLY_UNRESOLVED:'仅观察到二维码 · 身份未确认', NO_ACCOUNT_LINK_OBSERVED:'本页未观察到账号链接', NO_OFFICIAL_URL:'尚缺官网入口', FETCH_FAILED:'官网观察失败',
};
const icons = {
  research: '<path d="M4 3h16v18H4zM8 7h8M8 11h8M8 15h5"/>',
  quality:'<path d="M12 3l8 4v6c0 4-4 7-8 9-4-2-8-5-8-9V7zM8 12l3 3 5-6"/>',
  delivery: '<path d="M4 4h16v17H4zM8 2v4m8-4v4M4 9h16M8 13h3m3 0h2m-8 4h3"/>',
  overview: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  companies: '<path d="M4 21V5l8-2v18M12 9h8v12M2 21h20M7 7v2m0 3v2m0 3v1m9-6v2m0 3v1"/>',
  industry: '<path d="M4 3v18h17M8 16l4-5 4 2 5-7"/><circle cx="12" cy="11" r="1"/>',
  sources: '<path d="M5 18a1 1 0 1 0 0 .1M4 10a10 10 0 0 1 10 10M4 4a16 16 0 0 1 16 16"/>',
  articles: '<path d="M6 3h9l4 4v14H6zM14 3v5h5M9 12h7m-7 4h7"/>',
  operations: '<path d="M3 7h18M3 17h18M7 4v6m10 4v6"/><circle cx="7" cy="7" r="2"/><circle cx="17" cy="17" r="2"/>',
};
const label = value => labels[value] || (value && !/^[a-z_]+$/i.test(String(value)) ? String(value) : '待核实');
const list = value => Array.isArray(value) ? value : (value?.items || value?.data || []);
const stamp = value => {
  if (!value) return '尚未采集';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? String(value).slice(0, 19) : new Intl.DateTimeFormat('zh-CN', {month:'2-digit', day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false,timeZone:'Asia/Shanghai'}).format(d);
};
function safeUrl(value) {
  try {const u = new URL(value); return ['http:', 'https:'].includes(u.protocol) && !u.username && !u.password ? u.href : ''; } catch {return '';}
}
function external(url, text = '原始链接') {
  const href = safeUrl(url);
  return href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">${esc(text)} ↗</a>` : '';
}
function badge(value, fallback) {
  const tone = ['FULL_VERIFIED','completed','COMPLETED','VERIFIABLE_COMPLETE','succeeded','success','available','verified','enabled'].includes(value) ? 'green' : ['TEXT_COMPLETE_ASSETS_PARTIAL','PARTIAL_CONTENT','TITLE_ONLY','PARTIAL','PAUSED_BUDGET','PENDING','TOTAL_UNKNOWN','UNPROCESSED','pending','queued','retry','retrying','retry_wait','unknown','unverified','candidate','source_reported','needs_authorization','unconfigured','not_configured'].includes(value) ? 'amber' : ['ACCESS_RESTRICTED','PARSE_FAILED','BLOCKED','FAILED','RESTRICTED','failed','restricted','unavailable','dead','interrupted'].includes(value) ? 'red' : 'blue';
  return `<span class="badge ${tone}">${esc(fallback || label(value))}</span>`;
}
const articleLink = (id, text = '阅读原文') => id ? `<a href="#article/${encodeURIComponent(id)}">${esc(text)}</a>` : '';
const empty = (title, note = '', action = '') => `<div class="empty"><strong>${esc(title)}</strong>${note ? `<p>${esc(note)}</p>` : ''}${action}</div>`;
const panel = (title, content, extra = '', hint = '') => `<section class="panel"><div class="panel-head"><div><h2><span class="section-kicker"></span>${esc(title)}</h2>${hint ? `<div class="hint">${esc(hint)}</div>` : ''}</div>${extra}</div>${content}</section>`;
function heading(title, note, extra = '') {
  return `<div class="page-heading"><div><div class="eyebrow">WECHAT INVESTMENT INTELLIGENCE</div><h1>${esc(title)}</h1><p class="subtitle">${esc(note)}</p></div>${extra || `<div class="date">${new Intl.DateTimeFormat('zh-CN', {dateStyle:'long',timeZone:'Asia/Shanghai'}).format(new Date())}</div>`}</div>`;
}
const table = (headers, rows) => `<div class="table-wrap"><table><thead><tr>${headers.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`;
function valueText(value) {
  if (value == null || value === '') return '';
  if (Array.isArray(value)) return value.map(valueText).filter(Boolean).join('、');
  if (typeof value === 'boolean') return value ? '是' : '否';
  if (typeof value === 'object') return Object.entries(value).filter(([k,v]) => v != null && v !== '' && !['missing_fields','identity_status','event_kind','paper_author_link'].includes(k)).map(([k,v]) => `${labels[k] || '披露内容'}：${valueText(v)}`).join('；');
  return labels[value] && /^[a-z_]+$/.test(String(value)) ? labels[value] : String(value);
}
function factValue(fact) {return valueText(fact.value ?? fact.data ?? fact.description);}
function factQuote(fact) {return fact.quote || fact.evidence || '';}
function factArticle(fact) {return fact.article_id || fact.source_article_id;}
function factCategory(fact) {return labels[fact.category] || labels[fact.field] || '原文披露';}
function textSnippet(value, length = 140) {const s = String(value || ''); return s.length > length ? s.slice(0,length) + '…' : s;}
function toast(message, isError = false) {
  const el = $('#toast');
  el.textContent = message; el.className = `toast${isError ? ' error' : ''}`; el.hidden = false;
  clearTimeout(state.toastTimer); state.toastTimer = setTimeout(() => {el.hidden = true;}, 6500);
}
async function api(path, options = {}) {
  const {timeoutMs = 25000, ...requestOptions} = options;
  const opts = {credentials: 'same-origin', ...requestOptions, headers: {'X-Local-Request':'1',...requestOptions.headers}};
  if (opts.body && !(opts.body instanceof FormData)) {opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(opts.body);}
  const readOnly = !opts.method || opts.method.toUpperCase() === 'GET';
  const controller = new AbortController(), parent = opts.signal || (readOnly ? state.pageAbort?.signal : null);
  let timedOut = false;
  const cancel = () => controller.abort();
  if (parent?.aborted) cancel(); else parent?.addEventListener('abort',cancel,{once:true});
  const timer = readOnly ? setTimeout(() => {timedOut=true;cancel();},timeoutMs) : null;
  if (readOnly) opts.signal=controller.signal;
  try {
    const response = await fetch(path, opts);
    const raw = await response.text();
    let data;
    try {data = raw ? JSON.parse(raw) : null;} catch {throw new Error('服务返回了无法识别的响应，请检查后台运行日志。');}
    if (!response.ok) {
      const detail = data?.detail || data?.error || data?.message;
      throw new Error(typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map(d => d.msg || JSON.stringify(d)).join('；') : `请求未完成（${response.status}）`);
    }
    return data;
  } catch(error) {
    if (timedOut) throw new Error('读取数据库超时，已有资料仍保留。请稍后点击刷新；无需重新登录公众号。');
    throw error;
  } finally {clearTimeout(timer);parent?.removeEventListener('abort',cancel);}
}


function renderNav(page) {
  window.YanxuNavigation?.render();
  $('#breadcrumb').textContent = labels[page] || '公众号与来源库';
}

function factsList(facts, emptyTitle = '等待新的研究事实') {
  if (!facts.length) return empty(emptyTitle, '完整正文采集并完成提取后，事实和证据会出现在这里。');
  return `<ul class="fact-list">${facts.map(f => `<li><div class="fact-title"><strong>${esc(f.entity_name || f.title || labels[f.field] || '研究事实')}</strong>${badge(f.category, factCategory(f))}</div><div class="fact-description">${esc(textSnippet(factValue(f) || factQuote(f), 180))}</div><div class="fact-meta">${window.ResearchUI.sourceBlock(f,true)}${f.published_at ? `<time>${esc(stamp(f.published_at))}</time>` : ''}${articleLink(factArticle(f), '查看证据 →')}</div></li>`).join('')}</ul>`;
}
function overview(data) {
  const s = data.stats || {};
  const funding = list(data.funding), industry = list(data.industry), alerts = list(data.alerts);
  const trusted=list(data.verified_funding);
  const fundingRows=trusted.map(f=>`<tr><td><strong>${esc(f.entity?.canonical_name || f.fields?.company_name || f.raw_company_name)}</strong></td><td>${esc(textSnippet(dqValue(f.fields),160))}</td><td>${dqBadge(f.status)}<span class="cell-secondary"><a href="#quality/funding">字段与外部证据 →</a></span></td></tr>`);
  const verifiedContent=data.verified_funding_error?`<div class="notice warn"><p>${esc(data.verified_funding_error)}</p><p>核验层未读取，不以原始融资候选代替可信结果。</p></div>`:trusted.length?table(['企业','已核实字段','证据'],fundingRows):empty('暂无全部字段核验通过的融资事件','原文披露与待核验候选在下方单独保留。');
  return heading(labels.overview,'按真实文章、原文链接与可用正文统计，分开展示公众号原文、合法转载及官网报道。') + articleGrowthOverview(data.acquisition,data.acquisition_error) +
    `<div class="split">${panel('已核实融资事件',verifiedContent,'<a href="#quality/funding">融资核验 →</a>')}${panel('最新行业原文披露',factsList(industry.slice(0,6)), '<a href="#industry">全部行业披露 →</a>')}</div>` +
    panel('原始融资候选 · 待独立核验',`<div class="panel-body"><details><summary>展开 ${funding.length} 条原始披露；不属于已核实融资</summary>${factsList(funding,'暂无融资候选')}</details></div>`,'<a href="#quality/funding">查看字段核验 →</a>')+
    panel('采集异常与待办', alerts.length ? `<ul class="alert-list">${alerts.slice(0,10).map(a => `<li>${badge(a.status || a.level || 'restricted')}<span>${esc(a.message || a.error || a.last_error || a.name || valueText(a))}</span>${(a.created_at || a.updated_at) ? `<time>${esc(stamp(a.created_at || a.updated_at))}</time>` : ''}</li>`).join('')}</ul>` : empty('当前没有采集异常','在运行中心查看数据源能力与最近采集日志。'), '<a href="#operations">运行中心 →</a>');
}
function articleGrowthOverview(data,error) {
  if (!data?.ready) return panel('真实文章采集结果',`<div class="notice warn"><p>${esc(error || '文章采集统计接口尚未返回；当前不显示预填增长数字。')}</p></div>`);
  const m=data.metrics || {}, levels=data.levels || {}, count=n=>Number(n || 0).toLocaleString('zh-CN');
  const stats=[
    ['全部已知文章 / 链接',count(m.discovered_articles),'单篇形态/文章证据去重；资料页另列，含未知日期与仅标题线索'],
    ['已获取完整文字',count(m.full_text_available),'包括官网、合法转载和归档；不等于公众号整篇'],
    ['正文获取成功率',m.full_text_rate==null?'分母待形成':`${(100*Number(m.full_text_rate)).toFixed(1)}%`,`${count(m.full_text_available)} / ${count(m.discovered_articles)} · 仅已知线索子集`],
    ['已保存微信原文链接',count(m.original_wechat_links_saved),'合法语法的 mp 链接；标题未知仍保留，不代表已读取'],
    ['正文涉及公众号',count(m.live_wechat_accounts_with_text),`按正文公开标识；其中归属核实 ${count(m.text_account_attribution_verified)}，归档另列`],
    ['公众号整篇核验 L1',count(levels.L1),'原始公众号结构与已知媒体完整；不等于事实核实'],
    ['已核实 AI 企业',count(m.verified_ai_companies),`企业身份及AI业务均核实；身份通过 ${count(m.identity_verified_companies)} 家`],
    ['已核实融资事件',count(m.fully_verified_funding_events),'必需字段及稳定企业关联均通过，事件指纹去重'],
    ['待补正文线索',count(m.body_gaps),'已发现单篇线索减可合法使用完整文字'],
    ['失败 / 阻塞任务',count(m.failed_or_blocked_tasks),'任务分母与文章分母不同；具体原因见运行中心']
  ];
  const monthly=year=>table(['月份','已发现','完整文字','微信原始链接','L1 / L2'],list(data.months).filter(r=>String(r.month).startsWith(year)).map(r=>`<tr><td>${esc(r.month)}</td><td>${count(r.discovered)}</td><td>${count(r.text_complete)}</td><td>${count(r.original_wechat_links)}</td><td>${count(r.level1)} / ${count(r.level2)}</td></tr>`));
  return `<div class="stat-grid">${stats.map(([name,value,note])=>`<div class="stat"><div class="stat-label">${name}</div><div class="stat-value">${value}</div><span class="small-note">${note}</span></div>`).join('')}</div>`+
    panel('内容分级与分母',`<div class="panel-body"><p>L1 已验证公众号整篇 ${count(levels.L1)} · L2 完整公开转载 ${count(levels.L2)} · L3 部分、摘要或独立报道 ${count(levels.L3)} · L4 仅标题日期链接 ${count(levels.L4)}</p><p class="small-note">官网原创不作公众号转载。文字完整与图片等媒体完整分开；归档来源不算本轮原站实时采集。证据确认的非文章资料 ${count(m.excluded_non_article_materials)} 条（其中完整文字 ${count(m.excluded_materials_with_complete_text)} 条）保留在库内，排除出文章与正文成果。目录、文档入口及未分类页面资料线索 ${count(m.discovery_material_leads)} 条，其中未分类 ${count(m.unclassified_page_leads)} 条、完整研究文档 ${count(m.research_documents_with_complete_text)} 条，均另列。</p><p class="small-note">新窗口内已知日期 ${count(m.known_date_in_window)} 条 / 完整文字 ${count(m.in_window_full_text_available)} 条；发布时间未知或冲突 ${count(m.publication_date_unknown_or_conflicting)} · 窗口外 ${count(m.outside_window)} · 库内唯一记录 ${count(m.unique_library_articles)}。顶部主卡为全部已知资料，不能把窗外或未知日期算作新窗口覆盖。月表只按真实发布时间归月；只有转载时按转载发布时间统计，不证明原微信公众号发布月。检索任务数不作文章增长。</p><p class="small-note">月份窗口 ${esc(stamp(data.window_start))} 至 ${esc(stamp(data.window_end))}；实际快照 ${esc(stamp(data.observed_at))}。</p></div>`)+
    `<div class="split">${panel('2025 年逐月采集结果',monthly('2025'))}${panel('2026 年逐月采集结果',monthly('2026'))}</div>`;
}
function deliveryMetric(value) {
  if (!value || value.denominator == null) return '<strong>总量未知</strong><span class="cell-secondary">不计算全量发现率</span>';
  if (!value.denominator) return '<strong>待形成可验分母</strong><span class="cell-secondary">当前分母为零</span>';
  return `<strong>${Number(value.numerator).toLocaleString('zh-CN')} / ${Number(value.denominator).toLocaleString('zh-CN')}</strong><span class="cell-secondary">${(100 * Number(value.value || 0)).toFixed(1)}% · 仅已知子集</span>`;
}
function deliveryPage(data) {
  const o = data.overview || {}, s = o.stats || {}, tab = state.filters.deliveryTab || 'accounts', q = (state.filters.deliveryQ || '').trim().toLowerCase();
  const raw = tab === 'accounts' ? list(o.accounts) : list(data.entries);
  const filtered = raw.filter(r => !q || JSON.stringify(r).toLowerCase().includes(q));
  const rows = filtered.slice(0,100);
  const actions = '<div class="actions"><button type="button" class="button primary" data-export-delivery>导出当前交付快照</button><button type="button" class="button" data-refresh>刷新进度</button></div>';
  const stats = [['冻结主体',s.subjects],['稳定账号已映射',s.mapped_accounts],['主体身份待解决',s.unresolved_subjects],['账号月份待验',Number(s.account_months || 0) - Number(s.verified_account_months || 0)],['历史已发现',s.historical_articles],['增量已发现',s.incremental_articles],['相关性待判定',s.pending_relevance],['未解决台账',s.exceptions]];
  const metricNames = [['directory_discovery_rate','历史目录全量发现率'],['wechat_original_fulltext','公众号原文整篇核验'],['wechat_text_complete_assets_pending','公众号正文可读 · 附件单列'],['content_available_with_verified_official_complements','含已核对官网同步的内容可用'],['authorized_subset_text_processing','本地使用授权子集处理'],['all_known_related_structured','全部已知相关内容结构化'],['evidence_coverage','当前事实可定位证据']];
  const ledger = o.ledger || {};
  let headers, body;
  if (tab === 'accounts') {
    headers = ['主体 / 稳定账号','覆盖时间','目录可信程度','相关 / 不相关 / 待判定','正文可读 / 整篇核验','结构化 / 缺口'];
    body = rows.map(r => `<tr><td><strong>${esc(r.subject)}</strong><span class="cell-secondary">${esc(r.stable_id || '账号身份待确认')}</span></td><td class="nowrap">${esc(String(r.window_start || '').slice(0,10))}<span class="cell-secondary">至 ${esc(String(r.window_end_exclusive || '').slice(0,10))}（不含）</span></td><td>${badge(r.directory_confidence)}<span class="cell-secondary">${Number(r.verified_months || 0)} / ${Number(r.months || 0)} 个自然月区间有依据</span></td><td>${Number(r.related || 0)} / ${Number(r.unrelated || 0)} / ${Number(r.pending || 0)}</td><td>${Number(r.text_complete || 0)} / ${Number(r.full_verified || 0)}</td><td>${Number(r.structured || 0)} / ${Number(r.gaps || 0)}</td></tr>`);
  } else if (tab === 'scope') {
    headers = ['主体 / 公众号','稳定标识与身份依据','优先级 / 范围','采集能力与权限','官网最新观察 / 未解决项'];
    body = rows.map(r => `<tr><td><strong>${esc(r.subject)}</strong><span class="cell-secondary">${esc(r.name || r.account_name || '')}</span></td><td>${esc(r.stable_id || '身份待确认')}<span class="cell-secondary">${esc(label(r.identity_status))}</span>${r.identity_evidence ? `<details class="source-details"><summary>查看依据</summary><pre>${esc(JSON.stringify(r.identity_evidence,null,2))}</pre></details>` : ''}</td><td>${esc(r.priority || '')}<span class="cell-secondary">${esc(r.scope_version || '')}</span></td><td>目录：${esc(label(r.history_capability))}<span class="cell-secondary">全文：${esc(label(r.fulltext_capability))}</span><details class="source-details"><summary>采集与权限</summary><pre>${esc(JSON.stringify({channel:r.channel || r.collection_channel,permissions:r.permissions},null,2))}</pre></details></td><td>${badge(r.latest_observation_state || 'UNPROCESSED')}${r.latest_observation_at ? `<span class="cell-secondary">观察 ${esc(stamp(r.latest_observation_at))}</span>` : ''}<span class="cell-secondary">${esc(r.blocker || r.blocking_reason || '')}</span><span class="cell-secondary">候选链接不改写冻结身份，不计为公众号全文覆盖。</span></td></tr>`);
  } else if (tab === 'coverage') {
    const names = new Map(list(o.accounts).map(r => [r.account_id,r.subject]));
    headers = ['主体 / 月份','月内目标区间','目录状态','已发现 / 实际发布总量','依据与剩余缺口'];
    body = rows.map(r => `<tr><td><strong>${esc(r.subject || names.get(r.account_id) || r.account_id)}</strong><span class="cell-secondary">${esc(r.month)}</span></td><td class="nowrap">${esc(String(r.range_start || '').slice(0,10))}<span class="cell-secondary">至 ${esc(String(r.range_end || '').slice(0,10))}（不含）</span></td><td>${badge(r.status)}</td><td>${Number(r.discovered_count || 0)} / ${r.published_total == null ? '未知' : Number(r.published_total)}</td><td>${esc(r.blocking_reason || r.blocked_reason || '')}${r.proof && Object.keys(r.proof).length ? `<details class="source-details"><summary>查询及完整性依据</summary><pre>${esc(JSON.stringify(r.proof,null,2))}</pre></details>` : '<span class="text-muted">尚无完整性依据</span>'}</td></tr>`);
  } else if (tab === 'directory') {
    headers = ['文章 / 来源','原始发布时间与窗口','相关性与依据','正文 / 处理','首次发现 / 入库'];
    body = rows.map(r => `<tr><td><strong>${r.article_id ? articleLink(r.article_id,r.title || '文章正文') : esc(r.title || '目录记录')}</strong><span class="cell-secondary">${esc(r.subject || r.publisher || '')}</span>${external(r.url,'实际来源')}</td><td>${r.published_at ? esc(stamp(r.published_at)) : '原始时间待核'}<span class="cell-secondary">${esc(label(r.window || r.temporal_class))}</span></td><td>${badge(r.relevance)}<span class="cell-secondary">${esc(r.relevance_reason || '')}</span></td><td>${badge(r.integrity_status || r.content_status)}<span class="cell-secondary">${esc(label(r.processing_status || (r.structured ? 'COMPLETED' : 'PENDING')))}</span></td><td class="nowrap">发现 ${esc(stamp(r.first_discovered_at))}<span class="cell-secondary">入库 ${esc(stamp(r.collected_at || r.ingested_at))}</span></td></tr>`);
  } else {
    headers = ['主体 / 月份','缺口类型','状态','具体原因','原文'];
    const kinds = {ACCOUNT_IDENTITY:'账号身份',SOURCE_ACCESS:'来源访问',CHANNEL_ACCESS:'通道验证',HISTORY_COVERAGE:'历史目录',PUBLICATION_DATE:'发布时间',STORAGE_PERMISSION:'保存与交付权限',RELEVANCE:'相关性待判定',FULLTEXT_OR_ASSETS:'正文或图表',EXTRACTION:'结构化处理',EVIDENCE:'证据定位'};
    body = rows.map(r => `<tr><td><strong>${esc(r.subject || '')}</strong><span class="cell-secondary">${esc(r.month || '')}</span></td><td>${esc(kinds[r.kind] || '待解决项')}</td><td>${badge(r.status)}</td><td>${esc(r.reason || '')}</td><td>${r.article_id ? articleLink(r.article_id,'查看记录') : external(r.url)}</td></tr>`);
  }
  const tabs = [['accounts','账号交付进度'],['scope','冻结来源清单'],['coverage','逐月目录覆盖'],['directory','完整文章目录'],['exceptions','缺口台账']];
  return heading(labels.delivery,'按冻结账号与时间窗口交付真实数据。样本成功、任务结束和测试通过均不等于全范围完成。',actions) +
    `<div class="notice warn delivery-summary"><div>${badge('PARTIAL','部分交付')}<strong>历史目录完整性、独立人工抽检及连续 7 日观察尚未通过。</strong><p>历史：${esc(String(o.history_start || '').slice(0,10))}（含）— ${esc(String(o.history_end_exclusive || '').slice(0,10))}（不含）；增量从 ${esc(String(o.incremental_start || '').slice(0,10))} 起，均按北京时间。</p><p>范围版本 ${esc(o.scope_version || '尚未冻结')} · 实际快照截止 ${esc(o.cutoff_at ? new Date(o.cutoff_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}) : '待取得')}</p></div></div>` +
    `<div class="notice"><p>当前公众号采集使用讯兔 Alpha派。<a href="/static/collection.html">打开白名单与关键词采集</a></p></div>` +
    `<div class="stat-grid delivery-grid">${stats.map(([name,n]) => `<div class="stat"><div class="stat-label">${name}</div><div class="stat-value">${Number(n || 0).toLocaleString('zh-CN')}</div></div>`).join('')}</div>` +
    panel('分开报告的覆盖口径',`<div class="delivery-metrics">${metricNames.map(([key,name]) => `<div><span>${esc(name)}</span>${deliveryMetric(o.metrics?.[key])}</div>`).join('')}</div><div class="delivery-ledger">目录账目：已发现 ${Number(ledger.discovered || 0)} = 相关 ${Number(ledger.related || 0)} + 不相关 ${Number(ledger.unrelated || 0)} + 待判定 ${Number(ledger.pending || 0)}。<strong>${ledger.balanced ? '账目平衡' : '待核对'}</strong><p>账目平衡只说明已记录目录项没有漏项；实际发布总量未知时，不能宣称发现率 100%。正文可读与关键图表已核验分别统计。</p></div>`) +
    `<div class="split">${panel('独立抽检',`<div class="panel-body"><strong>待验证 · 独立人工真值样本 ${Number(o.quality?.sample_size || 0)} 篇</strong><p class="small-note">目标：关键字段准确率 ≥98%，事实召回率和相关文章筛选召回率 ≥95%。当前无足够独立人工标注及置信区间，不能用模型自评分或规则测试代替。</p></div>`)}${panel('连续更新观察',`<div class="panel-body"><strong>待观察 · ${Number(o.continuous_operation?.verified_consecutive_days || 0)} / 7 个自然日</strong><p class="small-note">逐账号每日增量检查、上游可见后 24 小时内处理与迟到收录需真实记录；心跳、回放和临时会话进程不能证明持续运行。</p></div>`)}</div>` +
    `<div class="tabs delivery-tabs">${tabs.map(([key,name]) => `<button type="button" data-delivery-tab="${key}" class="${tab===key ? 'active' : ''}">${esc(name)}</button>`).join('')}</div>` +
    `<section class="panel"><div class="toolbar"><form class="filters" id="delivery-filter"><input name="q" aria-label="筛选交付台账" placeholder="搜索主体、账号、月份或缺口" value="${esc(state.filters.deliveryQ || '')}"><button class="button">筛选</button></form><span class="count">${filtered.length.toLocaleString('zh-CN')} 条${filtered.length>100 ? ' · 显示前 100 条，请筛选查看其余' : ''}</span></div>${rows.length ? table(headers,body) : empty('当前筛选下没有记录','空目录不表示该账号没有发布文章；请查看目录覆盖状态与阻塞原因。')}</section>`;
}
function companyData(c) {return typeof c.data === 'object' && c.data ? c.data : {};}
function companyField(c, keys) {
  const d = companyData(c);
  for (const key of keys) if (c[key] || d[key]) return valueText(c[key] || d[key]);
  if (keys.includes('investors')) return list(c.facts).filter(f => f.category === 'funding').map(f => list(f.value?.investors).map(i => i.standard_name || i.reported_name).join('、')).filter(Boolean).join('；');
  if (keys.includes('founder')) return list(c.facts).filter(f => f.field === 'team_member').map(f => `${f.value?.name || ''} ${f.value?.role || ''}`).join('；');
  const facts = list(c.facts).filter(f => keys.includes(f.field) || keys.includes(f.category));
  return facts.length ? facts.map(factValue).join('；') : '';
}
function companies(data) {
  const q = state.filters.companyQ || '';
  const rows = list(data).filter(c => `${c.name} ${JSON.stringify(c.data || {})}`.toLowerCase().includes(q.toLowerCase()));
  return heading(labels.companies,'原始候选与可信实体分开管理；融资线索来自原文披露，只有字段核验通过才进入可信层。') + dqCompanyListNote() + `<section class="panel"><div class="toolbar"><form class="filters" id="company-filter"><input name="q" aria-label="搜索企业" placeholder="搜索公司、行业或产品" value="${esc(q)}"><button class="button" type="submit">搜索</button></form><span class="count">本页 ${rows.length} 家候选企业</span></div>${rows.length ? table(['公司','实体身份与联网核验','行业 / 产品','创始人与团队','原文融资线索','原文投资机构','操作'], rows.map(c => `<tr><td><a href="#company/${encodeURIComponent(c.id)}"><strong>${esc(c.name)}</strong></a>${c.updated_at ? `<span class="cell-secondary">更新于 ${esc(stamp(c.updated_at))}</span>` : ''}</td><td>${dqEntitySummary(c._quality)}<span class="cell-secondary"><a href="#quality/entity/${encodeURIComponent(c.id)}">字段、冲突与修订 →</a></span></td><td>${esc(companyField(c,['industry','industry_name','sector']))}${companyField(c,['product','product_name','main_business']) ? `<span class="cell-secondary">${esc(textSnippet(companyField(c,['product','product_name','main_business']),85))}</span>` : ''}</td><td>${esc(textSnippet(companyField(c,['founder','cofounder','team']),100))}</td><td>${esc(textSnippet(companyField(c,['funding','financing','amount_raw','round']),130))}</td><td>${esc(textSnippet(companyField(c,['investors','lead_investors']),85))}</td><td class="nowrap"><a href="#company/${encodeURIComponent(c.id)}">查看详情 →</a></td></tr>`)) : empty(q ? '没有匹配的企业' : '企业情报库等待第一条披露',q ? '调整关键词后重新搜索。' : '提交融资、团队或产品文章，系统将在采集与提取后创建候选企业。','<button class="button" data-open="submit">提交文章</button>')}${companyPager()}</section>`;
}
function companyPager() {
  const offset=Number(state.filters.companyOffset || 0);
  return `<div class="dq-pagination"><span>第 ${Math.floor(offset/100)+1} 页 · 每页最多 100 家</span><div class="actions"><button class="button small" data-company-offset="${Math.max(0,offset-100)}" ${offset===0?'disabled':''}>上一页</button><button class="button small" data-company-offset="${offset+100}" ${state.companyHasMore?'':'disabled'}>下一页</button></div></div>`;
}

function companyDetail(c) {
  const facts = list(c.facts), grouped = new Map();
  for (const f of facts) {const key = factCategory(f); if (!grouped.has(key)) grouped.set(key,[]); grouped.get(key).push(f);}
  return heading(c.name || '企业详情','候选企业按原文披露归集；人物与论文作者身份关联需单独核验。','<a class="button" href="#companies">← 返回企业库</a>') +
    dqCompanyQuality(c) + panel('原始候选档案', `<div class="panel-body"><div class="company-header"><div class="company-avatar">${esc((c.name || '企').slice(0,1))}</div><div><h2>${esc(c.name)}</h2><div class="small-note">${badge(c.status || 'candidate')} ${c.updated_at ? `最近更新 ${esc(stamp(c.updated_at))}` : ''}</div></div></div>${Object.entries(companyData(c)).length ? `<div class="detail-grid company-fields">${Object.entries(companyData(c)).filter(([k,v]) => v != null && v !== '').map(([k,v]) => `<div><div class="detail-label">${esc(labels[k] || '企业披露')}</div><div class="detail-value">${esc(valueText(v))}</div></div>`).join('')}</div>` : ''}</div>`) +
    (grouped.size ? [...grouped].map(([key,fs]) => panel(key, factsTable(fs))).join('') : panel('原文披露',empty('暂无已提取的企业事实')));
}
function factsTable(facts) {
  return table(['研究对象','信息类型','披露内容','原文证据','来源公众号 / 实际采集来源'],facts.map(f => `<tr><td><strong>${esc(f.entity_name || '')}</strong>${f.fact_type === 'opinion' ? `<span class="cell-secondary">观点提出者：${esc(f.speaker || '原文未明确')}</span>` : ''}</td><td>${badge(f.category, factCategory(f))}<span class="cell-secondary">${esc(labels[f.field] || '')}</span></td><td>${esc(factValue(f))}${f.verification_status ? `<span class="cell-secondary">${esc(label(f.verification_status))}</span>` : ''}</td><td>${esc(textSnippet(factQuote(f),180))}</td><td>${window.ResearchUI.sourceBlock(f,true)}${window.ResearchUI.recordQuality(f)}${articleLink(factArticle(f),'定位原文 →')}${f.published_at ? `<span class="cell-secondary">${esc(stamp(f.published_at))}</span>` : ''}</td></tr>`));
}
function industry(data) {
  const q = state.filters.industryQ || '', cat = state.filters.industryCat || '';
  const rows = list(data);
  const offset=Number(state.filters.industryOffset||0);
  const pager=`<div class="toolbar"><span>本页 ${rows.length} 条，第 ${offset+1} 条起</span><button class="button" data-industry-offset="${Math.max(0,offset-100)}" ${offset===0?'disabled':''}>上一页</button><button class="button" data-industry-offset="${offset+100}" ${state.industryHasMore?'':'disabled'}>下一页</button></div>`;
  return heading(labels.industry,'逐条归集行业技术、市场数据、政策及观点，区分来源公众号与实际采集页面；未确认的归属明确保留待核。','<a class="button" href="#quality">数据质量与核验</a>') + `<section class="panel"><div class="toolbar"><form class="filters" id="industry-filter"><input name="q" aria-label="搜索行业事实" placeholder="搜索行业、赛道或研究关键词" value="${esc(q)}"><select name="category" aria-label="事实类型"><option value="">全部研究类型</option>${['technology','market','policy','viewpoint','product','paper','business','event'].map(c => `<option value="${c}" ${cat === c ? 'selected' : ''}>${esc(labels[c])}</option>`).join('')}</select><button class="button">筛选</button></form><span class="count">本页 ${rows.length} 条研究事实</span></div>${rows.length ? factsTable(rows) : empty('暂无匹配的行业研究事实','完整文章中的技术、市场与政策信息将在提取后逐条显示。')}${pager}</section>`;
}
function capabilities(value) {
  if (!value) return '<span class="text-muted">等待来源验证</span>';
  const pairs = Array.isArray(value) ? value.map(v => [v,true]) : Object.entries(value);
  const known = pairs.filter(([key]) => labels[key]);
  return `<div class="capabilities">${known.map(([k,v]) => `<span class="badge ${v === true || v === 'available' ? 'green' : ''}">${esc(labels[k])}${v === true || v === 'available' ? ' · 可用' : ['requires_provider','requires_authorization'].includes(v) ? ' · 需授权' : ' · 待验证'}</span>`).join('') || '<span class="text-muted">等待来源验证</span>'}</div>`;
}
function alphaPanel(status) {
  const accounts = (status?.accounts || []).filter(a => a.identity_status === 'MATCHED' && a.enabled);
  const latest = status?.runs?.[0];
  const blocked = latest && ['AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED','FAILED'].includes(latest.status);
  const connection = !status ? badge('restricted','状态暂不可用') : status.worker_alive ? badge('available','采集器在线') : badge('restricted','采集器离线');
  const auth = state.alphaAuth, phase = auth?.phase || '';
  const connected = phase === 'CONNECTED' || phase === 'CONNECTED_STALE';
  const waiting = phase === 'WAITING';
  const authBadge = !auth ? '' : connected ? badge('available', phase === 'CONNECTED' ? '讯兔已授权' : '讯兔凭据待刷新') : waiting ? badge('needs_authorization','等待授权') : phase === 'FAILED' ? badge('FAILED','授权失败') : badge('restricted','未授权');
  const explanation = !status ? '暂未取得 Alpha派采集状态，请刷新重试。' : connected ? `使用讯兔 Alpha派授权 MCP 获取白名单公众号文章，当前已启用 ${accounts.length} 个匹配账号。仅保存实际返回正文的文章，已有文章按链接去重。` : waiting ? '授权窗口已打开，请在浏览器用你自己的讯兔账号登录并点同意，完成后这里会自动变为已授权。' : `本机尚未连接讯兔。点击「连接讯兔」，用你自己的 Alpha派 账号登录并同意，凭据只保存在这台电脑。当前已启用 ${accounts.length} 个匹配账号。`;
  return `<section class="panel alphapai-panel"><div class="panel-body weread-connection"><div class="weread-symbol" aria-hidden="true">α</div><div class="weread-summary"><div class="weread-title"><h2>讯兔 Alpha派 · 公众号文章接入</h2>${connection}${authBadge}</div><p>${esc(explanation)}</p>${blocked ? `<p class="inline-error">最近任务：${esc(latest.status)} · ${esc(latest.error || '请在采集页面检查任务详情')}</p>` : ''}<div class="small-note">采集器在线不等于授权已验证，授权及额度以实际接口调用结果为准。服务商正文与微信原文整篇核验分开记录；不代表全量历史覆盖。</div></div><div class="weread-actions">${waiting ? `<button class="button primary" type="button" disabled>等待浏览器授权…</button>` : `<button class="button ${connected ? '' : 'primary'}" type="button" data-alpha-login>${connected ? '重新授权' : '连接讯兔'}</button>`}<a class="button" href="/static/collection.html">进入 Alpha派采集</a><a class="button" href="https://alphapai-web.rabyte.cn/" target="_blank" rel="noopener noreferrer">打开讯兔 Alpha派 ↗</a><button class="button" type="button" data-refresh-alpha>刷新采集状态</button></div></div></section>`;
}

function pollAlphaAuth(){clearTimeout(state.alphaPollTimer);let left=90;const tick=async()=>{let next=null;try{next=await api('/api/split/alpha-auth',{timeoutMs:6000});}catch{next=null;}if(next)state.alphaAuth=next;const done=next&&['CONNECTED','CONNECTED_STALE','DISCONNECTED','FAILED'].includes(next.phase);if(done||--left<=0){if(done)await loadPage({silent:true});return;}state.alphaPollTimer=setTimeout(tick,2000);};state.alphaPollTimer=setTimeout(tick,2000);}

function splitSources(data) {
  const q=state.filters.sourceQ||'';
  const rows=(data.accounts||[]).filter(a=>(a.account_name+' '+(a.matched_name||'')).toLowerCase().includes(q.toLowerCase()));
  return heading('本Agent公众号白名单','启用设置仅影响当前Agent；共享账号身份及停用状态保持不变。','')+alphaPanel(data)+
    `<section class="panel"><form id="source-filter" class="toolbar"><input name="q" aria-label="搜索来源" value="${esc(q)}" placeholder="公众号名称"><button class="button">搜索</button><span>${rows.length} 个白名单主体</span></form>${table(['白名单主体','公众号名称','身份状态','优先级','当前Agent采集','关联文章'],rows.map(a=>`<tr><td>${esc(a.account_name)}</td><td>${esc(a.matched_name||'待匹配')}</td><td>${esc(a.identity_status)}</td><td>${esc(a.priority)}</td><td><button class="button small" data-split-enable="${esc(a.whitelist_id)}" data-enabled="${a.enabled?'1':'0'}" ${!a.enabled&&(a.identity_status!=='MATCHED'||!a.source_enabled)?'disabled':''}>${a.enabled?'停用':'启用'}</button>${!a.source_enabled?'<span class="cell-secondary">共享来源已停用</span>':''}</td><td>${Number(a.article_count||0)}</td></tr>`))}</section>`;
}
function splitArticlePager(){const offset=Number(state.filters.articleOffset||0);return `<div class="toolbar"><button class="button" data-article-offset="${Math.max(0,offset-100)}" ${offset===0?'disabled':''}>上一页</button><span>第 ${Math.floor(offset/100)+1} 页，每页最多100篇</span><button class="button" data-article-offset="${offset+100}" ${state.articleHasMore?'':'disabled'}>下一页</button></div>`;}

function sources(data) {
  const q = state.filters.sourceQ || '';
  const rows = list(data).filter(s => `${s.name} ${s.account_name || ''} ${s.url || ''}`.toLowerCase().includes(q.toLowerCase()));
  return heading(labels.sources,'分别管理网站品牌、公众号身份与采集渠道，记录真实访问能力。','<button class="button primary" data-open="source">＋ 登记来源</button>') + alphaPanel(state.alphapai) +
    `<section class="panel"><div class="toolbar"><form class="filters" id="source-filter"><input name="q" aria-label="搜索来源" placeholder="搜索机构、公众号或网站" value="${esc(q)}"><button class="button">搜索</button></form><span class="count">${rows.length} 个来源</span></div>${rows.length ? table(['来源 / 主体','公众号身份','采集能力','持续监控','后台记录时间','访问情况'], rows.map(s => `<tr><td><strong>${esc(s.name)}</strong><span class="cell-secondary">${esc(label(s.kind))}</span>${s.url ? `<span class="cell-secondary">${external(s.url,'访问来源')}</span>` : ''}</td><td>${esc(s.account_name || '')}<span class="cell-secondary">${esc(label(s.identity_status || 'unverified'))}</span>${s.identity_evidence && Object.keys(s.identity_evidence).length ? `<details class="source-details"><summary>身份依据</summary><pre>${esc(valueText(s.identity_evidence))}</pre></details>` : ''}</td><td>${capabilities(s.capabilities)}</td><td><button class="toggle ${s.enabled ? 'on' : ''}" type="button" data-toggle-source="${esc(s.id)}" data-enabled="${s.enabled ? '1' : '0'}" aria-label="${esc(s.enabled ? '暂停监控' : '启用监控')} ${esc(s.name)}">${s.enabled ? '监控已配置' : '未启用'}</button>${s.interval_minutes ? `<span class="cell-secondary">每 ${esc(s.interval_minutes)} 分钟</span>` : ''}<span class="cell-secondary"><button class="button-link" type="button" data-check-source="${esc(s.id)}">立即检查</button></span>${s.kind === 'wechat' && s.account_name ? `<span class="cell-secondary"><a class="button small" href="/static/collection.html">Alpha派采集</a></span>` : ''}</td><td class="nowrap">${esc(stamp(s.last_success_at))}${s.last_checked_at ? `<span class="cell-secondary">状态记录 ${esc(stamp(s.last_checked_at))}</span>` : ''}</td><td>${s.last_error ? `<span class="inline-error">${esc(s.last_error)}</span>` : s.last_success_at ? badge('source_reported','已有后台记录 · 全文另核') : '<span class="text-muted">尚无成功后台记录</span>'}${s.priority ? `<span class="cell-secondary">优先级 ${esc(s.priority)}</span>` : ''}</td></tr>`)) : empty(q ? '没有匹配的来源' : '尚未登记信息源','登记来源后可启用定时监控。公众号名称相同不会自动认定为同一账号。')}</section>`;
}
function articles(data) {
  const q = state.filters.articleQ || '', status = state.filters.articleStatus || '';
  const rows = state.page==='articles' ? list(data) : list(data).filter(a => (!status || a.integrity_status === status) && `${a.title} ${a.publisher} ${a.url}`.toLowerCase().includes(q.toLowerCase()));
  return heading(labels.articles,'按入库时间从新到旧排列；正文完整性与独立核验分别记录。','<div class="actions"><button class="button" data-open="import">导入文件</button><a class="button primary" href="/static/collection.html">关键词与公众号采集</a></div>') + `<section class="panel"><div class="toolbar"><form class="filters" id="article-filter"><label>发布开始日期<input type="date" name="start_date" value="${esc(state.filters.articleStart||'')}"></label><label>发布截止日期<input type="date" name="end_date" value="${esc(state.filters.articleEnd||'')}"></label><input name="q" aria-label="搜索文章" placeholder="搜索标题、来源或链接" value="${esc(q)}"><select name="status" aria-label="正文完整性"><option value="">全部完整性状态</option>${['FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL','PARTIAL_CONTENT','TITLE_ONLY','ACCESS_RESTRICTED','PARSE_FAILED'].map(s => `<option value="${s}" ${status === s ? 'selected' : ''}>${esc(labels[s])}</option>`).join('')}</select><button class="button">筛选</button></form><span class="count">当前页 ${rows.length} 篇文章</span></div>${rows.length ? table(['文章标题','发布来源','完整性','发布时间 / 采集时间','版本','融资处理','操作'], rows.map(a => `<tr><td class="article-table-title"><a href="#article/${encodeURIComponent(a.id)}"><strong>${esc(a.title || '待解析文章')}</strong></a>${a.integrity_checks?.issues?.length ? `<span class="cell-secondary">${esc(textSnippet(a.integrity_checks.issues.join('；'),95))}</span>` : ''}</td><td>${esc(a.publisher || '')}<span class="cell-secondary">${esc(label(a.source_kind))}</span></td><td>${badge(a.integrity_status)}</td><td class="nowrap">${a.published_at ? esc(stamp(a.published_at)) : ''}<span class="cell-secondary">采集 ${esc(stamp(a.collected_at))}</span></td><td>${Number(a.version || 1)}</td><td>${esc(({MANUAL_EXTRACT_QUEUED:'等待融资抽取',QUEUED:'等待融资抽取',MANUAL_EXTRACT_RUNNING:'正在抽取',RUNNING:'正在抽取',COMPLETED:'已完成抽取',REVIEW_REQUIRED:'抽取失败待复核',MANUAL_EXTRACT_FAILED:'抽取失败待重试'})[a.financing_processing_status]||'未排入抽取')}${a.financing_processing_status==='COMPLETED'&&!a.financing_companies?.length?'<span class="cell-secondary">未生成融资企业记录</span>':''}${(a.financing_companies||[]).map(c=>`<span class="cell-secondary"><a href="/static/financing-projects.html?q=${encodeURIComponent(c.name)}">${esc(c.name)} → 融资库</a></span>`).join('')}</td><td class="nowrap"><a href="#article/${encodeURIComponent(a.id)}">正文与证据 →</a></td></tr>`)) : empty('还没有匹配的文章','提交原文链接、导入合法导出的文件，或搜索公众号文章。','<button class="button" data-open="submit">采集文章</button>')}</section>`;
}
function articleDetail(a) {
  const facts = list(a.facts), paragraphs = list(a.paragraphs);
  const complete = ['FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'].includes(a.integrity_status);
  const checks = a.integrity_checks || {}, issues = Array.isArray(checks.issues) ? checks.issues : (a.issues || []);
  const body = paragraphs.length ? paragraphs.map((p,i) => {const tag = p.kind === 'heading' || /^h[1-6]$/.test(p.kind) ? 'h2' : 'p'; return `<${tag} id="p-${esc(p.id ?? i)}" data-paragraph="${esc(p.id ?? i)}">${esc(p.text || '')}</${tag}>`;}).join('') : a.markdown ? `<p>${esc(a.markdown)}</p>` : '<div class="empty"><strong>未取得可读取的正文</strong><p>此记录保留为线索，没有进入完整文章分析。</p></div>';
  const evidence = facts.length ? facts.map(f => `<div class="evidence-item"><div class="evidence-title">${badge(f.category,factCategory(f))}<strong>${esc(f.entity_name || '')}</strong></div><div class="fact-description">${esc(factValue(f))}</div>${f.fact_type === 'opinion' ? `<p class="small-note">观点提出者：${esc(f.speaker || '原文未明确')}</p>` : ''}<blockquote>${esc(factQuote(f))}</blockquote><div class="small-note">${esc(label(f.verification_status || 'source_reported'))}</div><button type="button" class="button small" data-locate="${esc(f.paragraph_id ?? '')}">定位原文段落</button></div>`).join('') : empty(complete ? '暂无提取事实' : '全文分析尚未开放',complete ? '提取完成后可点击事实定位原文。' : '只有通过正文完整性检查的文章才能进入完整分析。');
  const assets = list(a.assets), tables = list(a.tables);
  const assetContent = assets.length ? `<h3>图表与媒体附件</h3><ul class="asset-list">${assets.map((item,i) => `<li>${external(item.url || item.src,`${item.caption || ({img:'正文图片',image:'正文图片',video:'视频',audio:'音频',iframe:'嵌入媒体'}[item.type || item.kind] || '附件')} ${i+1}`)} ${item.verified ? badge('verified','已核验') : badge('unknown','附件待核')}</li>`).join('')}</ul>` : '';
  const tableContent = tables.length ? `<h3>正文表格</h3>${tables.map(t => `<div class="small-note">${esc(typeof t === 'string' ? new DOMParser().parseFromString(t,'text/html').body.textContent : valueText(t.rows || t))}</div>`).join('')}` : '';
  return `<div class="reader-header"><a href="#articles" class="small-note">← 返回文章库</a><h1 class="article-title">${esc(a.title || '待解析文章')}</h1><div class="reader-meta">${badge(a.integrity_status)}<span>${esc(a.publisher || label(a.source_kind))}</span>${a.author ? `<span>作者 ${esc(a.author)}</span>` : ''}${a.published_at ? `<time>发布 ${esc(stamp(a.published_at))}</time>` : ''}<span>采集 ${esc(stamp(a.collected_at))}</span><span>版本 ${Number(a.version || 1)}</span>${external(a.url)}</div><div class="reader-actions"><a class="button small" href="/api/articles/${encodeURIComponent(a.id)}/export" download>导出 Markdown</a><button class="button small" type="button" data-versions="${esc(a.id)}">历史版本</button>${complete ? `<button class="button small" type="button" data-extract="${esc(a.id)}">重新提取事实</button>` : ''}</div></div>` +
    (!complete || issues.length ? `<div class="notice ${complete ? '' : 'warn'}"><p>${esc(issues.length ? issues.join('；') : '文章尚未通过完整性检查，仅作为研究线索保存。')}</p></div>` : '') +
    `<div class="reader"><article class="article-body">${body}${assetContent || tableContent ? `<hr class="article-divider">${assetContent}${tableContent}` : ''}${a.original_url && a.original_url !== a.url ? `<p class="small-note">转载原始披露：${external(a.original_url)}</p>` : ''}</article><aside class="panel evidence-panel" aria-label="原文提取证据"><div class="panel-head"><h2>结构化事实与证据</h2><span class="badge">${facts.length} 条</span></div>${evidence}</aside></div>`;
}
function operations({jobs, providers, logs, weread}) {
  const rows = list(jobs), ps = list(providers), ls = list(logs);
  const pending = rows.filter(j => ['pending','queued','retry','retrying','retry_wait','quota_exhausted','rate_limited'].includes(j.status)).length;
  const running = rows.filter(j => j.status === 'running').length;
  const offset=Number(state.filters.operationsOffset||0);
  const pager=`<div class="toolbar"><span>任务第 ${Math.floor(offset/100)+1} 页 · 本页 ${rows.length} 条</span><button class="button" data-operations-offset="${Math.max(0,offset-100)}" ${offset===0?'disabled':''}>上一页</button><button class="button" data-operations-offset="${offset+100}" ${state.operationsHasMore?'':'disabled'}>下一页</button></div>`;
  return heading(labels.operations,'任务每页100条，可翻页查看历史；日志显示最近100条。采集是否运行以服务状态为准。') + alphaPanel(weread) +
    panel('采集渠道',`<div class="panel-body"><div class="provider-grid">${ps.map(p => `<div class="provider"><h3>${esc(p.name || label(p.kind))}</h3>${badge(p.status || 'unknown')}${p.message || p.reason || p.description ? `<p>${esc(p.message || p.reason || p.description)}</p>` : ''}${p.last_checked_at ? `<p>检查时间 ${esc(stamp(p.last_checked_at))}</p>` : ''}</div>`).join('') || empty('暂无渠道状态','检查后台服务配置。')}</div></div>`) +
    panel('持久采集队列',rows.length ? table(['任务','类型','状态','尝试次数','最近运行','结果 / 原因','操作'], rows.map(j => `<tr><td><strong>${esc(j.display_title || j.title || j.name || j.query || j.payload?.subject || j.payload?.query || j.payload?.url || j.url || '采集任务')}</strong><span class="cell-secondary">${esc(String(j.id).slice(0,12))}</span></td><td>${esc(({history_page:'历史目录分页',history_month:'账号月份回填',history_incremental:'增量重叠回查',history_backfill:'两年目录回填',weread_read:'读书正文采集',fetch:'文章采集',collect:'文章采集',weread_list:'读书最新文章',weread_body:'读书正文采集',discover:'文章发现',search:'公开搜索',source:'来源监控',extract:'事实提取',import:'文件导入'}[j.kind || j.type]) || '采集任务')}</td><td>${badge(j.business_state || j.status)}</td><td>${Number(j.attempts || 0)}${j.max_attempts ? ` / ${Number(j.max_attempts)}` : ''}</td><td class="nowrap">${esc(stamp(j.updated_at || j.created_at))}${(j.next_run_at || j.available_at) ? `<span class="cell-secondary">下次 ${esc(stamp(j.next_run_at || j.available_at))}</span>` : ''}</td><td>${esc(textSnippet(j.last_error || j.error || j.message || valueText(j.result),180))}${j.article_id ? `<span class="cell-secondary">${articleLink(j.article_id,'查看文章')}</span>` : ''}</td><td>${['failed','restricted','completed'].includes(j.status) ? `<button type="button" class="button small" data-retry="${esc(j.id)}">重新运行</button>` : ''}</td></tr>`)) : empty('队列中暂无任务','采集链接、搜索公众号或启用来源监控后，任务会持久保存在数据库。'),`<div class="run-summary"><span><strong>${pending}</strong>本页待处理</span><span><strong>${running}</strong>本页记录为运行中</span></div>`) + pager +
    panel('真实运行日志',ls.length ? table(['时间','级别','事件'],ls.slice(0,100).map(l => `<tr><td class="nowrap">${esc(stamp(l.created_at || l.time))}</td><td>${badge(l.level || l.status || 'info', ({info:'记录',warning:'提醒',error:'错误',debug:'调试'}[l.level]) || undefined)}</td><td class="log-message">${esc(l.message || l.event || valueText(l.details))}</td></tr>`)) : empty('等待后台运行记录'));
}

async function loadPage({silent = false} = {}) {
  const id = ++state.loadId;
  state.pageAbort?.abort();
  const pageController = new AbortController();
  state.pageAbort = pageController;
  const pageApi = (path, options = {}) => api(path, {...options, signal: pageController.signal});
  const publish = (data, html) => {if (id !== state.loadId) return; state.data=data; $('#main').innerHTML=html;};
  state.pendingLoads += 1;
  state.loading = true;
  if (!location.hash || location.hash === '#overview') {location.replace('/static/financing-projects.html');return;}
  const route = location.hash.slice(1).split('/'), kind = route[0];
  const page = ({article:'articles',company:'companies'}[kind]) || kind;
  state.page = page;
  renderNav(page);
  if (!silent) $('#main').innerHTML = '<div class="loading"><span class="spinner"></span>正在读取数据库…</div>';
  try {
    let data, html;
    if(['companies','company'].includes(kind)){location.replace('/static/business.html');return;}
    if(['industry','delivery','quality','operations','research','legacy-articles','legacy-sources'].includes(kind)){location.replace('/static/financing-projects.html');return;}
    switch (kind) {
      case 'quality': {const loaded=await loadQuality(route,pageApi);data=loaded.data;html=loaded.html;break;}
      case 'delivery': {
        const tab = state.filters.deliveryTab || 'accounts';
        const endpoint = {scope:'/api/scope',coverage:'/api/history-coverage',directory:'/api/directory',exceptions:'/api/exceptions'}[tab];
        const results = await Promise.allSettled([pageApi('/api/delivery/overview'),endpoint ? pageApi(endpoint) : Promise.resolve([])]);
        const failed = results.find(r => r.status === 'rejected'); if (failed) throw failed.reason;
        data = {overview:results[0].value,entries:results[1].value}; html = deliveryPage(data); break;
      }
      case 'companies': {
        const offset=Number(state.filters.companyOffset || 0);
        data=await pageApi(`/api/companies?limit=101&offset=${offset}&q=${encodeURIComponent(state.filters.companyQ || '')}`);
        if (id !== state.loadId) return;
        state.companyHasMore=data.length>100; data=data.slice(0,100);
        state.qualityLoadError='企业资料已读取，核验状态正在单独加载。';
        state.data=data; $('#main').innerHTML=companies(data);
        try {
          const ids=data.map(c=>c.id).join(',');
          const quality=ids ? await pageApi(`/api/quality/entities?limit=100&company_ids=${encodeURIComponent(ids)}`) : [];
          if(id!==state.loadId)return;
          const byId=new Map(list(quality).map(r=>[r.raw_company_id,r]));
          data.forEach(c=>c._quality=byId.get(c.id)); state.qualityLoadError=null;
        } catch(error){if(id!==state.loadId)return;state.qualityLoadError=error.message;}
        html=companies(data);break;
      }
      case 'company': {
        const cid=encodeURIComponent(decodeURIComponent(route[1] || ''));
        data=await pageApi(`/api/companies/${cid}`);
        if (id !== state.loadId) return;
        data._quality_error='核验状态正在单独加载，以下内容为原文披露。';
        state.data=data; $('#main').innerHTML=companyDetail(data);
        try {data._quality=await pageApi(`/api/quality/entities/${cid}`); delete data._quality_error;}
        catch(error){data._quality_error=error.message;}
        html=companyDetail(data);break;
      }
      case 'research': {location.replace('/static/financing-projects.html');return;}
      case 'industry': {
        const offset=Number(state.filters.industryOffset||0);
        const params=new URLSearchParams({track:'industry',limit:'101',offset:String(offset),q:state.filters.industryQ||'',category:state.filters.industryCat||''});
        data=await pageApi('/api/facts?'+params);
        if(id!==state.loadId)return;
        state.industryHasMore=data.length>100;data=data.slice(0,100);html=industry(data);break;
      }
      case 'sources': {
        const authReq=api('/api/split/alpha-auth',{timeoutMs:6000}).then(value=>value,()=>null);
        data=await pageApi('/api/split/state');
        if(id!==state.loadId)return;
        state.alphapai=data;state.alphaAuth=await authReq;
        if(id!==state.loadId)return;
        html=splitSources(data);break;
      }
      case 'legacy-sources': {
        const status=pageApi('/api/collection-ui/state',{timeoutMs:3000}).then(value=>value,()=>null);
        data=await pageApi('/api/sources');
        if(id!==state.loadId)return;
        state.alphapai=await status;
        if(id!==state.loadId)return;
        html=sources(data);
        break;
      }
      case 'articles': {
        const params=new URLSearchParams({limit:'101',offset:String(state.filters.articleOffset||0),q:state.filters.articleQ||'',status:state.filters.articleStatus||'',start_date:state.filters.articleStart||'',end_date:state.filters.articleEnd||''});
        data=await pageApi('/api/split/articles?'+params);state.articleHasMore=data.length>100;data=data.slice(0,100);html=articles(data)+splitArticlePager();break;
      }
      case 'legacy-articles': data = await pageApi('/api/articles'); html = '<div class="notice">历史共享原始资料（含非公众号来源），不计为本Agent业务成果。</div>'+articles(data); break;
      case 'article': data = await pageApi(`/api/articles/${encodeURIComponent(decodeURIComponent(route[1] || ''))}`); html = articleDetail(data); break;
      case 'operations': {
        const status=pageApi('/api/collection-ui/state',{timeoutMs:3000}).then(value=>value,()=>null);
        const offset=Number(state.filters.operationsOffset||0);
        const results = await Promise.allSettled([pageApi(`/api/jobs?limit=101&summary=true&offset=${offset}`),pageApi('/api/providers'),pageApi('/api/logs?limit=100&summary=true')]);
        const failed = results.find(r => r.status === 'rejected');
        if (failed) throw failed.reason;
        if(id!==state.loadId)return;
        state.operationsHasMore=list(results[0].value).length>100;
        data = {jobs:list(results[0].value).slice(0,100),providers:results[1].value,logs:results[2].value,weread:await status};
        if(id!==state.loadId)return;
        state.alphapai=data.weread;html=operations(data);
        break;
      }
      default: location.replace('/static/financing-projects.html'); return;
    }
    if (id !== state.loadId) return;
    if(['research','companies','company','industry','delivery','quality','operations','legacy-sources'].includes(kind))html='<div class="notice">历史共享工作台：保留既有资料与核验记录，不计为当前Agent的新业务成果。<a href="/static/business.html">返回本Agent业务资料</a></div>'+html;
    state.data = data; $('#main').innerHTML = html;
  } catch (error) {
    if (id !== state.loadId) return;
    if (silent) {toast(error.message, true); return;}
    $('#main').innerHTML = heading(labels[page] || '情报工作台','数据库连接与采集服务以实际状态为准。') + `<div class="notice error"><p>${esc(error.message)}</p></div><button class="button" data-refresh>重新连接</button>`;
  } finally {
    state.pendingLoads = Math.max(0,state.pendingLoads - 1);
    state.loading = state.pendingLoads > 0;
  }
}

const rightsField = '<label class="checkbox"><input type="checkbox" name="store_content" checked><span>我拥有保存这些正文的权限。取消勾选时仅保留元数据与来源链接。</span></label>';
const formFooter = (text) => `<div class="form-error" role="alert" hidden></div><div class="form-actions"><button type="button" class="button" data-close>取消</button><button class="button primary" type="submit">${esc(text)}</button></div>`;
const field = (id,title,content,help='') => `<div class="field"><label for="${id}">${title}</label>${content}${help ? `<p class="field-help">${help}</p>` : ''}</div>`;
function openDialog(type) {
  const dialog = $('#dialog');
  const definitions = {
    submit: ['采集文章', `<form class="form" data-form="submit">${field('urls','文章链接','<textarea name="urls" id="urls" required placeholder="每行一个公众号原文或官网文章链接" spellcheck="false"></textarea>','多个链接会分别加入持久队列；不会把搜索结果页当作完整文章。')}${field('source-kind','文章来源','<select id="source-kind" name="source_kind"><option value="wechat">微信公众号原文</option><option value="official">官网同步内容</option></select>')}${rightsField}${formFooter('加入采集队列')}</form>`],
    search: ['搜索公众号文章', `<form class="form" data-form="search">${field('search-query','研究关键词','<input id="search-query" name="query" required maxlength="300" placeholder="例如：具身智能 融资" autocomplete="off">')}${field('search-account','公众号名称（可选）','<input id="search-account" name="account" maxlength="200" placeholder="例如：机器之心" autocomplete="off">','公开索引不保证覆盖所有文章。空结果不能说明该账号没有发布内容。')}<div class="notice"><p>发现的文章会加入正文获取队列。遇验证码或访问限制时保留失败原因。</p></div>${formFooter('搜索并采集')}</form>`],
    source: ['登记持续监控来源', `<form class="form" data-form="source">${field('source-name','机构或来源名称','<input id="source-name" name="name" required maxlength="200" placeholder="填写实际来源名称">')}${field('source-type','采集方式','<select id="source-type" name="kind"><option value="official">官方网站栏目</option><option value="wechat">微信公众号（公开检索）</option><option value="rss">RSS / Atom 订阅</option><option value="authorized_api">授权数据接口</option></select>')}${field('source-url','官方入口或订阅地址','<input id="source-url" name="url" type="url" required placeholder="https://…">')}${field('source-account','公众号名称（可选）','<input id="source-account" name="account_name" maxlength="200">','账号名称仅为待核实信息，需保留身份验证依据。')}${field('source-interval','检查间隔（分钟）','<input id="source-interval" name="interval_minutes" type="number" value="360" min="5" max="10080" required>')}<label class="checkbox"><input name="enabled" type="checkbox" checked><span>登记后启用后台定时监控</span></label>${rightsField}${formFooter('保存来源')}</form>`],
    import: ['导入合法导出的文章', `<form class="form" data-form="import">${field('import-file','HTML、Markdown 或 PDF 文件','<input id="import-file" name="file" type="file" accept=".html,.htm,.md,.markdown,.pdf" required>','文件在本地解析，不自动发送给外部模型。')}${field('import-url','对应原始链接（建议填写）','<input id="import-url" name="url" type="url" placeholder="https://mp.weixin.qq.com/s/…">','原始链接用于追溯来源及转载关系。')}${rightsField}${formFooter('导入并检查完整性')}</form>`],
  };
  if (!definitions[type]) return;
  $('#dialog-title').textContent = definitions[type][0]; $('#dialog-body').innerHTML = definitions[type][1];
  dialog.showModal();
  requestAnimationFrame(() => $('input:not([type=checkbox]),textarea,select',dialog)?.focus());
}
function openWeReadDialog(account) {
  $('#dialog-title').textContent = '通过微信读书采集最新文章';
  $('#dialog-body').innerHTML = `<form class="form" data-form="weread">${field('weread-account','公众号账号',`<input id="weread-account" name="account" value="${esc(account)}" readonly required>`)}<div class="notice"><p>获取此账号最新可读文章及正文。历史列表尚未验证，不会将本次采集标为全量历史完成。</p></div><label class="checkbox"><input type="checkbox" name="monitor"><span>同时启用每 6 小时一次的后续增量检查</span></label>${formFooter('加入读书采集队列')}</form>`;
  $('#dialog').showModal();
}
function openVerificationDialog() {
  $('#dialog-title').textContent = '完成官方验证后恢复通道';
  $('#dialog-body').innerHTML = `<form class="form" data-form="verification"><div class="notice warn"><p>先在微信读书官方页面或手机端按提示完成本人验证。重新扫码不一定解除独立的访问验证；本平台不会代替你操作或绕过验证。</p></div><label class="checkbox"><input type="checkbox" name="user_completed_verification" required><span>我已在官方页面或手机端完成本次验证，现在请求一次正常通道复查。</span></label>${formFooter('复查通道并恢复未完成队列')}</form>`;
  $('#dialog').showModal();
}
function resultMessage(result, fallback) {
  if (result?.message) return result.message;
  const jobs = list(result?.jobs), n = result?.queued ?? result?.count ?? jobs.length;
  return n ? `已加入 ${n} 项任务，可在运行中心查看处理进度。` : fallback;
}
async function submitForm(form) {
  const submit = $('[type=submit]',form), error = $('.form-error',form), type = form.dataset.form;
  const fd = new FormData(form), rights = fd.get('store_content') === 'on';
  error.hidden = true; submit.disabled = true;
  const original = submit.textContent; submit.textContent = '正在提交…';
  try {
    let result;
    if (type === 'submit') {
      const urls = String(fd.get('urls')).split(/[\r\n]+/).map(u => u.trim()).filter(Boolean);
      if (!urls.length || urls.some(u => !safeUrl(u))) throw new Error('请填写有效的 HTTP 或 HTTPS 文章链接，每行一个。');
      result = await api('/api/submit',{method:'POST',body:{urls,source_kind:fd.get('source_kind'),store_content:rights}});
      const failed = list(result.jobs).filter(job => job.error);
      if (failed.length) {
        if (result.queued) toast(`已有 ${result.queued} 项任务入队，下面的链接需要修正。`);
        $('[name=urls]',form).value = failed.map(job => job.url).join('\n');
        throw new Error(failed.map(job => `${job.url}：${job.error}`).join('\n'));
      }
    } else if (type === 'search') {
      result = await api('/api/search',{method:'POST',body:{query:String(fd.get('query')).trim(),account:String(fd.get('account')).trim()}});
    } else if (type === 'weread') {
      result = await api('/api/weread/collect',{method:'POST',body:{account:String(fd.get('account')).trim(),latest:true,manual_probe:true,monitor:fd.get('monitor') === 'on'}});
    } else if (type === 'verification') {
      if (fd.get('user_completed_verification') !== 'on') throw new Error('请先完成官方本人验证。');
      result = await api('/api/delivery/resume',{method:'POST',body:{user_completed_verification:true}});
    } else if (type === 'source') {
      if (!safeUrl(fd.get('url'))) throw new Error('请填写有效的 HTTP 或 HTTPS 来源地址。');
      result = await api('/api/sources',{method:'POST',body:{name:String(fd.get('name')).trim(),kind:fd.get('kind'),url:fd.get('url'),account_name:String(fd.get('account_name')).trim(),interval_minutes:Number(fd.get('interval_minutes')),enabled:fd.get('enabled') === 'on',store_content:rights}});
    } else if (type === 'import') {
      const file = fd.get('file');
      if (!file?.size) throw new Error('请选择需要导入的文章文件。');
      if (file.size > 20_000_000) throw new Error('文件超过 20 MB，请拆分后导入。');
      const body = new FormData(); body.set('file',file); body.set('url',String(fd.get('url') || '')); body.set('store_content',String(rights));
      result = await api('/api/import',{method:'POST',body});
    }
    $('#dialog').close();
    toast(resultMessage(result,type === 'source' ? '来源已登记，后台将按配置检查新增文章。' : type === 'import' ? '文件已加入导入队列，进度可在运行中心查看。' : '任务已提交，可在运行中心查看处理进度。'));
    await loadPage({silent:true});
  } catch (err) {error.textContent = err.message; error.hidden = false;}
  finally {submit.disabled = false; submit.textContent = original;}
}

document.addEventListener('click',async event => {
  const target = event.target.closest('button,[data-open]');
  if (!target) return;
  if(target.hasAttribute('data-article-offset')){state.filters.articleOffset=Number(target.dataset.articleOffset);await loadPage();return;}
  if(target.hasAttribute('data-split-enable')){target.disabled=true;try{await api('/api/split/accounts/enabled',{method:'POST',body:{account_ids:[target.dataset.splitEnable],enabled:target.dataset.enabled!=='1'}});await loadPage();}catch(e){toast(e.message,true);target.disabled=false;}return;}
  if (target.dataset.open) {openDialog(target.dataset.open); return;}
  if (target.hasAttribute('data-confirm-verification')) {openVerificationDialog(); return;}
  if (target.hasAttribute('data-operations-offset')) {state.filters.operationsOffset=Number(target.dataset.operationsOffset);await loadPage();return;}
  if (target.hasAttribute('data-industry-offset')) {state.filters.industryOffset=Number(target.dataset.industryOffset);await loadPage();return;}
  if (target.hasAttribute('data-company-offset')) {state.filters.companyOffset=Number(target.dataset.companyOffset);await loadPage();return;}
  if (target.hasAttribute('data-quality-offset')) {state.filters.qualityOffset=Number(target.dataset.qualityOffset);await loadPage({silent:true});return;}
  if (target.hasAttribute('data-weread-account')) {openWeReadDialog(target.dataset.wereadAccount); return;}
  if (target.hasAttribute('data-close') || target.id === 'dialog-close') {$('#dialog').close(); return;}
  if (target.id === 'refresh' || target.hasAttribute('data-refresh')) {target.disabled = true; await loadPage({silent:true}); target.disabled = false; return;}
  if (target.hasAttribute('data-refresh-alpha')) {target.disabled = true; await loadPage({silent:true}); target.disabled = false; return;}
  if (target.hasAttribute('data-alpha-login')) {
    const holder = window.open('about:blank', '_blank');
    if (holder && !holder.closed) {try {holder.document.write('<p style="font:14px/1.7 system-ui;padding:28px">正在唤起讯兔授权…</p>');} catch {}}
    const original = target.textContent; target.disabled = true; target.textContent = '正在唤起讯兔…';
    try {
      const opened = await api('/api/split/alpha-auth', {method:'POST'});
      const href = safeUrl(opened?.authorize_url || '');
      if (href) {if (holder && !holder.closed) holder.location.replace(href); else window.open(href, '_blank', 'noopener'); toast('已打开讯兔授权页，登录并同意后会自动回来');}
      else {if (holder && !holder.closed) holder.close(); toast(opened?.message || '授权链接尚未生成，请稍后再点一次', true);}
    } catch (error) {if (holder && !holder.closed) holder.close(); toast(error.message, true);}
    finally {if (target.isConnected) {target.textContent = original || '连接讯兔'; target.disabled = false;}}
    await loadPage({silent:true});
    pollAlphaAuth();
    return;
  }
  if (target.hasAttribute('data-check-source') || target.hasAttribute('data-extract')) {
    target.disabled = true;
    try {
      const path = target.dataset.checkSource ? `/api/sources/${encodeURIComponent(target.dataset.checkSource)}/check` : `/api/articles/${encodeURIComponent(target.dataset.extract)}/extract`;
      await api(path,{method:'POST'}); toast('任务已加入后台队列，可在运行中心查看。');
    } catch (err) {toast(err.message,true);} finally {target.disabled = false;}
    return;
  }
  if (target.hasAttribute('data-versions')) {
    target.disabled = true;
    try {
      const rows = list(await api(`/api/articles/${encodeURIComponent(target.dataset.versions)}/versions`));
      $('#dialog-title').textContent = '文章历史版本';
      $('#dialog-body').innerHTML = `<div class="version-list"><p class="small-note">历次正文与采集结果独立保存；访问失败记录不会覆盖已取得的完整正文。</p>${rows.map(v => `<details class="version-item"><summary><strong>版本 ${Number(v.version)}</strong> ${badge(v.document?.integrity_status)}<time>${esc(stamp(v.created_at))}</time></summary><div class="version-body"><h3>${esc(v.document?.title || '')}</h3>${list(v.document?.paragraphs).length ? list(v.document.paragraphs).map(p => `<p>${esc(p.text)}</p>`).join('') : `<p>${esc(v.document?.markdown || '此版本未取得正文')}</p>`}</div></details>`).join('') || empty('暂无历史版本')}</div>`;
      $('#dialog').showModal();
    } catch (err) {toast(err.message,true);} finally {target.disabled = false;}
    return;
  }
  if (target.hasAttribute('data-locate')) {
    const paragraph = [...document.querySelectorAll('[data-paragraph]')].find(el => el.dataset.paragraph === target.dataset.locate);
    if (!paragraph) {toast('该条证据的原文段落尚未定位，请核对文章内容。',true); return;}
    document.querySelectorAll('.highlight').forEach(el => el.classList.remove('highlight'));
    paragraph.classList.add('highlight'); paragraph.scrollIntoView({behavior:'smooth',block:'center'}); setTimeout(() => paragraph.classList.remove('highlight'),5000); return;
  }
  if (target.hasAttribute('data-toggle-source')) {
    target.disabled = true;
    try {await api(`/api/sources/${encodeURIComponent(target.dataset.toggleSource)}`,{method:'PATCH',body:{enabled:target.dataset.enabled !== '1'}}); toast(target.dataset.enabled === '1' ? '已暂停此来源监控。' : '已启用此来源监控。'); await loadPage({silent:true});} catch (err) {toast(err.message,true); target.disabled = false;}
    return;
  }
  if (target.hasAttribute('data-delivery-tab')) {
    state.filters.deliveryTab = target.dataset.deliveryTab;
    await loadPage({silent:true}); return;
  }
  if (target.hasAttribute('data-export-delivery')) {
    target.disabled = true;
    try {
      const result = await api('/api/delivery/export',{method:'POST'});
      if (!/^\/api\/delivery\/package\/[0-9TZ]+$/.test(result.url || '')) throw new Error('交付包下载地址无效。');
      const link = document.createElement('a'); link.href = result.url; link.download = ''; document.body.appendChild(link); link.click(); link.remove();
      toast('已导出同一数据库快照。交付状态仍为部分交付，缺口与待验项目随包保留。');
    } catch (err) {toast(err.message,true);} finally {target.disabled = false;}
    return;
  }
  if (target.hasAttribute('data-retry')) {
    target.disabled = true;
    try {await api(`/api/jobs/${encodeURIComponent(target.dataset.retry)}/retry`,{method:'POST'}); toast('任务已重新加入队列。'); await loadPage({silent:true});} catch (err) {toast(err.message,true); target.disabled = false;}
  }
});
document.addEventListener('submit',event => {
  const form = event.target;
  event.preventDefault();
  if (form.dataset.form) {submitForm(form); return;}
  const fd = new FormData(form);
  if (form.id === 'company-filter') {state.filters.companyQ=String(fd.get('q') || '');state.filters.companyOffset=0;loadPage();}
  if (form.id === 'quality-filter') {state.filters.qualityQ=String(fd.get('q') || '');state.filters.qualityStatus=String(fd.get('status') || '');state.filters.qualityOffset=0;loadPage({silent:true});}
  if (form.id === 'source-filter') {state.filters.sourceQ = String(fd.get('q')); $('#main').innerHTML = state.page==='sources' ? splitSources(state.data) : sources(state.data);}
  if (form.id === 'industry-filter') {state.filters.industryQ = String(fd.get('q')); state.filters.industryCat = String(fd.get('category')); state.filters.industryOffset=0;loadPage();}
  if (form.id === 'article-filter') {state.filters.articleStart=String(fd.get('start_date')||'');state.filters.articleEnd=String(fd.get('end_date')||'');state.filters.articleQ=String(fd.get('q'));state.filters.articleStatus=String(fd.get('status'));state.filters.articleOffset=0;if(state.page==='articles')loadPage();else $('#main').innerHTML=articles(state.data);}
  if (form.id === 'delivery-filter') {state.filters.deliveryQ = String(fd.get('q')); $('#main').innerHTML = deliveryPage(state.data);}
});
$('#dialog').addEventListener('click',event => {if (event.target === $('#dialog')) {const rect = event.target.getBoundingClientRect(); if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) $('#dialog').close();}});
window.addEventListener('hashchange',() => {window.scrollTo(0,0);loadPage();});
setInterval(() => {if (!state.loading && ['operations','quality'].includes(state.page) && !$('#dialog').open && !document.hidden && !['INPUT','SELECT','TEXTAREA','BUTTON'].includes(document.activeElement?.tagName)) loadPage({silent:true});},20000);
loadPage();

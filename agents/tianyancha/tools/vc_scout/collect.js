// 每周定向采集：白名单创投机构 -> 公开投资事件 -> AI 初创企业 -> 工商档案补全
// 用法：node collect.js --days 30 --out data/2026-11-26 [--limit 30] [--max-pages 6] [--no-people]
// 特性：按机构/按企业落盘缓存，配额耗尽或中断后可原样续跑（默认 --resume）
// 进度：标准输出逐行打印 @@{json}
const fs = require('fs');
const path = require('path');
const mcp = require('./mcp');
const agencies = require('./agencies');
const { rowsOf, totalOf, kv, people } = require('./parse');
const { classify, tagsOf, productOf, stageOk, stageOf, clean } = require('./classify');

const PAGE_MAX = 20;          // 天眼查单页硬上限（传 50 也只返回 20）
const sleep = ms => new Promise(r => setTimeout(r, ms));
const emit = o => process.stdout.write('@@' + JSON.stringify(o) + '\n');

function parseArgs(argv) {
  const out = {};
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (!a.startsWith('--')) continue;
    const k = a.slice(2);
    const v = argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[++i] : 'true';
    out[k] = v;
  }
  return out;
}
const A = parseArgs(process.argv);
const pad = n => String(n).padStart(2, '0');
function ymd(d) { return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()); }
function shift(dateStr, days) {
  const d = new Date(dateStr + 'T00:00:00');
  d.setDate(d.getDate() + days);
  return ymd(d);
}

const END = A.end || ymd(new Date());
const DAYS = Number(A.days || 30);
const START = A.start || shift(END, -(DAYS - 1));
const MAX_PAGES = Number(A['max-pages'] || 6);
const LIMIT = Number(A.limit || agencies.length);
const ONLY = A.only ? String(A.only).split(',').map(Number).filter(n => Number.isFinite(n)) : null;
const WITH_PEOPLE = A['no-people'] !== 'true';
const OUT = path.resolve(A.out || path.join(__dirname, 'data', 'run-' + Date.now()));
const CACHE_AG = path.join(OUT, 'agencies');
const CACHE_CO = path.join(OUT, 'companies');
fs.mkdirSync(CACHE_AG, { recursive: true });
fs.mkdirSync(CACHE_CO, { recursive: true });
const startedAt = new Date().toISOString();
let quotaHit = 0;

function log(phase, msg, extra) {
  emit(Object.assign({ ev: 'progress', phase, msg }, extra || {}));
}

function isQuota(e) { return /quota_exhausted|HTTP 402/i.test(String(e && e.message || e)); }

// 单次调用：配额错误等待重试（默认 1 次 45 秒），其余错误立即抛出
async function guarded(fn, label, quotaRetries = Number(A['quota-retries'] ?? 1)) {
  let attempt = 0;
  for (;;) {
    try { return await fn(); }
    catch (e) {
      if (isQuota(e)) {
        quotaHit++;
        if (attempt >= quotaRetries) {
          const err = new Error('QUOTA_EXHAUSTED: 天眼查返回 402 quota_exhausted（无数据源可覆盖本次调用），标签=' + label);
          err.quota = true;
          throw err;
        }
        attempt++;
        const wait = 45000 * attempt;
        log('quota', `天眼查配额不足，${Math.round(wait / 1000)} 秒后重试（${label}）`);
        await sleep(wait);
        continue;
      }
      if (/TIMEOUT|ECONNRESET|socket hang up|EPIPE/i.test(String(e.message || ''))) {
        if (attempt >= 2) throw e;
        attempt++;
        await sleep(2000 * attempt);
        continue;
      }
      throw e;
    }
  }
}

/* ---------------- 1. 抓取机构公开投资事件 ---------------- */
async function fetchAgency(ag) {
  const cacheFile = path.join(CACHE_AG, String(ag.idx).padStart(2, '0') + '.json');
  if (A.resume !== 'false' && fs.existsSync(cacheFile)) {
    const cached = JSON.parse(fs.readFileSync(cacheFile, 'utf8'));
    if (cached.start === START && cached.end === END) return cached;
  }
  const rec = {
    idx: ag.idx, name: ag.name, group: ag.group, resolved: null, total: null,
    status: 'OK', error: null, pages: 0, records_fetched: 0,
    date_min: null, date_max: null, in_window: 0, tried: [], events: []
  };
  let resolved = null, pageText = null;
  for (const alt of ag.alts) {
    try {
      const r = await guarded(() => mcp.callTool('call_tool', {
        company_name: alt,
        tool_name: 'get_invest_agency_public_investments',
        arguments: { page: 1, page_size: PAGE_MAX }
      }), 'agency:' + alt);
      const t = r.text || '';
      const rows = rowsOf(t).rows;
      rec.tried.push({ name: alt, rows: rows.length });
      if (rows.length) { resolved = alt; pageText = t; break; }
    } catch (e) {
      if (e.quota) throw e;
      rec.tried.push({ name: alt, error: String(e.message || e).slice(0, 160) });
    }
    await sleep(120);
  }
  if (!resolved) {
    rec.status = 'NAME_UNRESOLVED';
    rec.error = '天眼查机构库未命中该机构任一名称变体';
    // 未命中的机构也要落缓存：否则每次续跑都从它开始重试，
    // 配额耗尽时第 1 家就把整轮打断，29 家已缓存机构的数据永远用不上。
    rec.start = START; rec.end = END;
    fs.writeFileSync(cacheFile, JSON.stringify(rec, null, 1));
    return rec;
  }
  rec.resolved = resolved;
  rec.total = totalOf(pageText);
  const all = [];
  let page = 1, text = pageText;
  while (page <= MAX_PAGES) {
    const parsed = rowsOf(text);
    if (!parsed.rows.length) break;
    rec.pages = page;
    all.push(...parsed.rows.map(r => ({ ...r, page })));
    const dates = parsed.rows.map(r => r.invest_date).filter(d => /^\d{4}-\d{2}-\d{2}$/.test(d));
    if (!dates.length) break;
    const oldest = dates.sort()[0];
    if (oldest < START) break;
    if (parsed.rows.length < PAGE_MAX) break;
    page++;
    if (page > MAX_PAGES) break;
    await sleep(120);
    try {
      const r = await guarded(() => mcp.callTool('call_tool', {
        company_name: resolved,
        tool_name: 'get_invest_agency_public_investments',
        arguments: { page, page_size: PAGE_MAX }
      }), 'agency:' + resolved + ':p' + page);
      text = r.text || '';
    } catch (e) {
      if (e.quota) throw e;
      rec.error = 'PAGE_' + page + ': ' + String(e.message || e).slice(0, 120);
      break;
    }
  }
  if (rec.pages >= MAX_PAGES) rec.status = 'PAGED_LIMIT';
  const dates = all.map(r => r.invest_date).filter(d => /^\d{4}-\d{2}-\d{2}$/.test(d)).sort();
  rec.records_fetched = all.length;
  rec.date_min = dates[0] || null;
  rec.date_max = dates[dates.length - 1] || null;
  rec.events = all.filter(r => r.invest_date >= START && r.invest_date <= END)
    .map(r => ({ ...r, agency: ag.name, agency_resolved: resolved, agency_idx: ag.idx }));
  rec.in_window = rec.events.length;
  if (!all.length) rec.status = 'EMPTY';
  rec.start = START; rec.end = END;
  fs.writeFileSync(cacheFile, JSON.stringify(rec, null, 1));
  return rec;
}

/* ---------------- 2. 合并 + AI 判定 + 初创口径 ---------------- */
function buildCandidates(fetched) {
  const groups = new Map();
  for (const ag of fetched) {
    for (const ev of ag.events || []) {
      const key = ev.graph_id || clean(ev.legal_name) || clean(ev.brand);
      if (!key) continue;
      if (!groups.has(key)) groups.set(key, { key, records: [] });
      groups.get(key).records.push(ev);
    }
  }
  const candidates = [], excluded = [];
  for (const g of groups.values()) {
    const best = g.records.slice().sort((a, b) => clean(b.description).length - clean(a.description).length)[0];
    const text = [best.description, best.tags, best.legal_name, best.brand].filter(Boolean).join(' ');
    const name = clean(best.brand) || clean(best.legal_name) || g.key;
    const product = productOf(name, best.legal_name, best.description, best.brand);
    const s = classify({ name, legal_name: best.legal_name, description: best.description, tags: best.tags, product });
    const item = {
      key: g.key,
      name,
      legal_name: clean(best.legal_name) || null,
      graph_id: clean(best.graph_id) || null,
      sector: s.sector,
      sector_name: s.sector_name,
      parent_sector: s.parent,
      parent_name: s.parent_name,
      sector_status: s.status,
      sector_basis: s.basis,
      sector_scores: s.scores,
      taxonomy_version: s.taxonomy_version,
      ai_relevance: s.relevance,
      ai_terms: s.ai_terms && s.ai_terms.length ? s.ai_terms : s.terms,
      description: clean(best.description),
      tags: tagsOf(best.tags, s.terms),
      product,
      rounds: [...new Set(g.records.map(r => r.round).filter(Boolean))],
      events: g.records.map(r => ({
        agency: r.agency, agency_resolved: r.agency_resolved, agency_idx: r.agency_idx,
        company_name: r.company_name, legal_name: r.legal_name, brand: r.brand,
        round: r.round, amount: r.amount_raw, date: r.invest_date,
        tags: r.tags, description: r.description, graph_id: r.graph_id, page: r.page
      }))
    };
    item.events.sort((a, b) => (b.date || '').localeCompare(a.date || ''));
    item.agencies = [...new Set(item.events.map(e => e.agency))];
    item.invest_date = item.events[0]?.date || null;
    item.round = item.events[0]?.round || null;
    item.amount = item.events[0]?.amount || null;
    if (!s.isAI) {
      excluded.push({ kind: 'not_ai', name, legal_name: item.legal_name, reason: '描述与标签未出现 AI / 算法 / 模型等实质表述', terms: s.weak, date: item.invest_date, agency: item.agencies.join('、') });
      continue;
    }
    const st = stageOk(item.round, item.amount);
    if (!st.ok) {
      excluded.push({ kind: 'mature', name, legal_name: item.legal_name, reason: st.reason, terms: s.terms, date: item.invest_date, agency: item.agencies.join('、'), round: item.round, amount: item.amount, sector: s.sector });
      continue;
    }
    candidates.push(item);
  }
  candidates.sort((a, b) => (b.invest_date || '').localeCompare(a.invest_date || ''));
  return { candidates, excluded };
}

/* ---------------- 3. 工商档案补全 ---------------- */
async function enrichOne(c) {
  const cacheKey = (c.credit_code || c.graph_id || c.legal_name || c.name).replace(/[\\\/:*?"<>|]/g, '_');
  const cacheFile = path.join(CACHE_CO, cacheKey + '.json');
  if (A.resume !== 'false' && fs.existsSync(cacheFile)) {
    const cached = JSON.parse(fs.readFileSync(cacheFile, 'utf8'));
    // 成功的档案永久复用；失败结果只缓存 12 小时，避免一次接口抖动导致该企业永远缺信用代码
    const fresh = cached.cached_at && (Date.now() - Date.parse(cached.cached_at) < 12 * 3600 * 1000);
    if (cached.credit_code || fresh) return cached;
  }
  const out = {
    credit_code: null, legal_rep: null, reg_capital: null, paid_capital: null,
    founded_on: null, status: null, city: null, district: null, address: null,
    industry: null, company_type: null, business_scope: null, profile_text: null,
    people: [], enrich_error: null, matched_name: null
  };
  const targets = [c.legal_name, c.name].filter(Boolean);
  for (const t of targets) {
    try {
      const p = await guarded(() => mcp.callTool('get_company_basic_profile', { company_name: t }), 'profile:' + t);
      const f = kv(p.text || '');
      if (f['统一社会信用代码']) {
        out.credit_code = f['统一社会信用代码'];
        out.legal_rep = f['法定代表人'] || null;
        out.reg_capital = f['注册资本'] || null;
        out.paid_capital = f['实缴资本'] || null;
        out.founded_on = f['成立日期'] || null;
        out.status = f['登记状态'] || null;
        out.city = f['城市'] || null;
        out.district = f['区县'] || null;
        out.address = f['注册地址'] || null;
        out.industry = f['行业'] || null;
        out.company_type = f['企业类型'] || null;
        out.business_scope = f['经营范围'] || null;
        out.profile_text = f['profile'] || null;
        out.matched_name = t;
        break;
      }
      out.enrich_error = '档案未返回统一社会信用代码';
    } catch (e) {
      if (e.quota) throw e;
      out.enrich_error = String(e.message || e).slice(0, 160);
    }
    await sleep(120);
  }
  if (WITH_PEOPLE && out.credit_code) {
    try {
      const pp = await guarded(() => mcp.callTool('get_company_people', { company_name: out.matched_name || c.legal_name || c.name }), 'people:' + c.name);
      out.people = people(pp.text || '').map(p => ({ name: p.name, role: p.role, pid: p.pid }));
    } catch (e) {
      if (e.quota) throw e;
      out.enrich_error = out.enrich_error || ('人员: ' + String(e.message || e).slice(0, 120));
    }
  }
  out.cached_at = new Date().toISOString();
  fs.writeFileSync(cacheFile, JSON.stringify(out, null, 1));
  return out;
}

/* ---------------- 主流程 ---------------- */
(async () => {
  const t0 = Date.now();
  console.log('[vc_scout] window ' + START + ' -> ' + END + ' agencies=' + Math.min(LIMIT, agencies.length) + ' out=' + OUT);
  await mcp.connect();
  log('fetch', '天眼查 MCP 已连接');

  const target = ONLY ? agencies.filter(a => ONLY.includes(a.idx)) : agencies.slice(0, LIMIT);
  const fetched = [];
  let aborted = null;
  for (let i = 0; i < target.length; i++) {
    const ag = target[i];
    let rec;
    try {
      rec = await fetchAgency(ag);
    } catch (e) {
      if (e.quota) { aborted = { phase: 'fetch', agency: ag.name, message: e.message }; break; }
      rec = { idx: ag.idx, name: ag.name, group: ag.group, status: 'ERROR', error: String(e.message || e).slice(0, 200), events: [], records_fetched: 0, in_window: 0 };
    }
    fetched.push(rec);
    log('fetch', `[${ag.idx}] ${ag.name} → ${rec.resolved || '未匹配'}｜抓取 ${rec.records_fetched}｜窗口内 ${rec.in_window}｜${rec.date_min || '-'}~${rec.date_max || '-'}`, { done: i + 1, total: target.length });
    await sleep(80);
  }
  fs.writeFileSync(path.join(OUT, 'fetch.json'), JSON.stringify({ start: START, end: END, fetched, aborted }, null, 1));

  const { candidates, excluded } = buildCandidates(fetched);
  log('classify', `窗口内事件 ${fetched.reduce((s, a) => s + a.in_window, 0)} 条，去重企业 ${candidates.length + excluded.length} 家，AI 初创 ${candidates.length} 家`, { done: candidates.length, total: candidates.length });

  let enriched = 0;
  if (!aborted) {
    for (let i = 0; i < candidates.length; i++) {
      const c = candidates[i];
      try {
        const info = await enrichOne(c);
        Object.assign(c, info);
        // 拿到经营范围后复核一次分类：经营范围只作弱加分，不推翻核心文本结论
        const re = classify({
          name: c.name, legal_name: c.legal_name, description: c.description,
          tags: c.tags, product: c.product, business_scope: info.business_scope, industry: info.industry,
        });
        Object.assign(c, {
          sector: re.sector, sector_name: re.sector_name, parent_sector: re.parent,
          parent_name: re.parent_name, sector_status: re.status, sector_basis: re.basis,
          sector_scores: re.scores, taxonomy_version: re.taxonomy_version, ai_relevance: re.relevance,
        });
        if (info.credit_code) enriched++;
        log('enrich', `[${i + 1}/${candidates.length}] ${c.name}｜${info.credit_code || '信用代码未取得'}｜${info.legal_rep || '法人未取得'}｜${(info.city || '') + (info.district || '')}｜${c.sector || '待分类'}`, { done: i + 1, total: candidates.length });
      } catch (e) {
        if (e.quota) { aborted = { phase: 'enrich', company: c.name, message: e.message }; break; }
        c.enrich_error = String(e.message || e).slice(0, 160);
      }
      await sleep(60);
    }
  }

  const matched = fetched.filter(a => a.resolved).length;
  const result = {
    kind: A.kind || 'monthly',
    window: { start: START, end: END, days: Math.round((new Date(END) - new Date(START)) / 86400000) + 1 },
    started_at: startedAt,
    finished_at: new Date().toISOString(),
    duration_seconds: Math.round((Date.now() - t0) / 1000),
    api_calls: mcp.stats().requests,
    aborted,
    agencies: fetched.map(a => ({
      idx: a.idx, name: a.name, group: a.group, resolved: a.resolved, status: a.status,
      error: a.error, pages: a.pages, records_fetched: a.records_fetched,
      in_window: a.in_window, date_min: a.date_min, date_max: a.date_max, total_listed: a.total
    })),
    stats: {
      agencies_total: target.length,
      agencies_fetched: fetched.length,
      agencies_matched: matched,
      records_fetched: fetched.reduce((s, a) => s + a.records_fetched, 0),
      records_in_window: fetched.reduce((s, a) => s + a.in_window, 0),
      companies_deduped: candidates.length + excluded.length,
      ai_companies: candidates.length,
      enriched
    },
    candidates,
    excluded
  };
  fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(result, null, 1));
  if (aborted) {
    log('quota', `采集中断：${aborted.message}｜已完成机构 ${fetched.length}/${target.length}，AI 初创 ${candidates.length} 家，进度已落盘，配额恢复后可续跑`);
    emit({ ev: 'quota', msg: aborted.message, done: fetched.length, total: target.length });
    console.log('[vc_scout] partial result -> ' + path.join(OUT, 'result.json'));
    process.exit(3);
  }
  log('done', `完成：${candidates.length} 家 AI 初创，接口调用 ${result.api_calls} 次，用时 ${result.duration_seconds}s`);
  console.log('[vc_scout] result -> ' + path.join(OUT, 'result.json'));
})().catch(e => {
  console.error('[vc_scout] FATAL ' + (e && e.stack || e));
  emit({ ev: 'error', msg: String(e && e.message || e) });
  process.exit(1);
});

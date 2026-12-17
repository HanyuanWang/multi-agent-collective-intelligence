// Deterministic UI orchestration regression; synthetic responses, no browser/DB/network.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const { test } = require('node:test');
const source = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8').split("\ndocument.querySelectorAll('[data-view]')")[0];

function fixture() {
  const all = [], elements = new Map(), requests = [], rendered = { overview: [], jobs: [], candidates: [] };
  class Element {
    constructor(tag) { this.tagName = tag; this.children = []; this.className = ''; this.textContent = ''; this.value = ''; this.disabled = false; this.classes = new Set(); this.classList = { add: x => this.classes.add(x), remove: x => this.classes.delete(x), contains: x => this.classes.has(x), toggle: (x, on) => on ? this.classes.add(x) : this.classes.delete(x) }; all.push(this); }
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { this.children = nodes; }
    setAttribute() {}
    removeAttribute() {}
  }
  const document = { createElement: tag => new Element(tag), querySelectorAll: () => [],
    getElementById: id => { if (!elements.has(id)) elements.set(id, new Element('div')); return elements.get(id); } };
  document.getElementById('library-layer').value = 'indexed';
  document.getElementById('library-scope').value = 'target';
  document.getElementById('library-query').value = 'GIM AI';
  const fetch = (url, options) => new Promise((resolve, reject) => {
    const request = { url, aborted: false, respond: (body, status = 200) => resolve({ ok: status < 400, status, json: async () => body }), reject };
    const abort = () => { request.aborted = true; reject(new DOMException('Synthetic request aborted', 'AbortError')); };
    if (options.signal.aborted) abort(); else options.signal.addEventListener('abort', abort, { once: true });
    requests.push(request);
  });
  const context = vm.createContext({ document, fetch, URL, URLSearchParams, window:{}, location:{hostname:'127.0.0.1'}, performance, AbortController, setTimeout, clearTimeout, queueMicrotask, console });
  vm.runInContext(source + '\nglobalThis.ui={state,refresh,api,renderOverview};', context);
  context.recorded = rendered;
  vm.runInContext(`renderOverview=(...args)=>recorded.overview.push(args);renderJobs=value=>{state.jobs=value;recorded.jobs.push(value);};renderCandidates=value=>recorded.candidates.push(value);`, context);
  return { ...context.ui, document, elements, all, requests, rendered,
    request: path => requests.find(request => request.url.startsWith(path) && !request.aborted),
    originalOverview: context.ui.renderOverview };
}
const tick = () => new Promise(resolve => setImmediate(resolve));

test('slow statistics do not gate independently completed overview and jobs', async () => {
  const ui = fixture(), done = ui.refresh();
  ui.request('/api/overview').respond({ counts: { sources: 23 }, worker: {} });
  ui.request('/api/jobs').respond({ items: [{ id: 'SYNTHETIC-job' }] });
  ui.request('/api/pipeline/status').respond({ roles: [] });
  await tick();
  assert.equal(ui.rendered.jobs[0][0].id, 'SYNTHETIC-job');
  assert.equal(ui.rendered.overview.at(-1)[0].counts.sources, 23);
  assert.equal(ui.rendered.overview.at(-1)[1].unavailable, true);
  ui.request('/api/database-summary').respond({ counts: { indexed_papers: 41 } });
  await done;
});

test('navigation cancels slow overview requests and starts GIM search immediately', async () => {
  const ui = fixture(), overview = ui.refresh();
  ui.state.view = 'library';
  const library = ui.refresh();
  assert.ok(ui.requests.find(request => request.url === '/api/database-summary').aborted);
  const request = ui.request('/api/research-results');
  assert.equal(new URL(request.url,'http://127.0.0.1').searchParams.get('q'),'GIM AI');
  request.respond({ total: 4, items: [{ id: 'SYNTHETIC-GIM-positive' }] });
  await Promise.all([overview, library]);
  assert.equal(ui.rendered.candidates.at(-1).total, 4);
  assert.equal(ui.elements.get('refresh-all').disabled, false);
  assert.equal(ui.elements.get('connection-text').textContent, '服务已连接');
});

test('latest library query wins and stale requests cannot repaint results', async () => {
  const ui = fixture(); ui.state.view = 'library';
  const old = ui.refresh(), oldRequest = ui.request('/api/research-results');
  ui.document.getElementById('library-query').value = 'CogAlpha';
  const latest = ui.refresh();
  assert.equal(oldRequest.aborted, true);
  ui.request('/api/research-results').respond({ total: 1, items: [{ id: 'SYNTHETIC-CogAlpha' }] });
  oldRequest.respond({ total: 99, items: [] });
  await Promise.all([old, latest]);
  assert.equal(ui.rendered.candidates.length, 1);
  assert.equal(ui.rendered.candidates[0].items[0].id, 'SYNTHETIC-CogAlpha');
});

test('failed summary leaves successful sections visible and unknown counts unavailable', async () => {
  const ui = fixture(), done = ui.refresh();
  ui.request('/api/overview').respond({ counts: { sources: 23 }, worker: {} });
  ui.request('/api/jobs').respond({ items: [{ id: 'SYNTHETIC-job' }] });
  ui.request('/api/pipeline/status').respond({ roles: [] });
  ui.request('/api/database-summary').respond({ detail: 'SYNTHETIC unavailable statistics' }, 503);
  await done;
  assert.equal(ui.rendered.jobs.length, 1);
  assert.equal(ui.rendered.overview.at(-1)[1].unavailable, true);
  assert.equal(ui.rendered.overview.at(-1)[1].counts, undefined);
  assert.match(ui.elements.get('connection-text').textContent, /部分数据暂不可用/);
  assert.match(ui.elements.get('global-message').textContent, /SYNTHETIC unavailable statistics/);
});

test('all failed workbench requests cannot claim the service is connected', async () => {
  const ui = fixture(), done = ui.refresh();
  for (const request of ui.requests) request.respond({ detail: 'SYNTHETIC unavailable section' }, 503);
  await done;
  assert.equal(ui.elements.get('connection-text').textContent, '服务暂不可用');
  assert.match(ui.elements.get('connection-dot').className, /error/);
  assert.equal(ui.rendered.overview.at(-1)[1].unavailable, true);
  assert.equal(ui.rendered.overview.at(-1)[1].counts, undefined);
});

test('unknown overview statistics are em dashes and worker count is not fabricated', () => {
  const ui = fixture();
  ui.originalOverview({ unavailable: true }, { unavailable: true }, { unavailable: true });
  assert.deepEqual(ui.all.filter(node => node.className === 'stat-value').map(node => node.textContent), Array(6).fill('—'));
  assert.ok(ui.all.some(node => node.textContent === '运行状态暂不可用'));
  assert.ok(!ui.all.some(node => String(node.textContent).includes('0/6')));
});

test('historical coverage shows evaluation provenance and stale status cannot appear green', () => {
  const ui = fixture();
  ui.originalOverview({}, { historical: { verified_complete: true, freshness: { fresh: false },
    evaluated_at: '2026-11-03T12:00:00Z', verification_note_zh: 'SYNTHETIC stored report is stale' } }, {});
  assert.ok(ui.all.some(node => node.textContent === 'SYNTHETIC stored report is stale'));
  assert.ok(ui.all.some(node => node.textContent === '最近覆盖评估'));
  assert.ok(ui.all.some(node => node.textContent === '尚未验证完整覆盖'));
  assert.ok(!ui.all.some(node => node.textContent === '范围完整性已验证'));
});

test('bounded GET timeout is explicit and cancels the underlying request', async () => {
  const ui = fixture();
  await assert.rejects(ui.api('/api/SYNTHETIC-stall', { timeoutMs: 5 }), /读取超时/);
  assert.equal(ui.requests[0].aborted, true);
});

test('first background statistics refresh shows unknown counts and a warming message', () => {
  const ui=fixture();
  ui.originalOverview({}, {unavailable:true,counts_status:'warming_up',counts_refreshing:true,indexed_papers:null}, {});
  assert.deepEqual(ui.all.filter(n=>n.className==='stat-value').map(n=>n.textContent),Array(6).fill('—'));
  assert.match(ui.elements.get('summary-status').textContent,/正在后台计算/);
});

test('stale background statistics retain real previous values with an explicit warning', () => {
  const ui=fixture();
  ui.originalOverview({}, {counts_status:'stale',counts_as_of:'2026-11-12T12:00:00Z',indexed_papers:123,counts_refreshing:false}, {});
  assert.equal(ui.all.find(n=>n.className==='stat-value').textContent,'123');
  assert.match(ui.elements.get('summary-status').textContent,/统计截至/);
  assert.match(ui.elements.get('summary-status').textContent,/上次成功统计/);
  assert.match(ui.elements.get('summary-status').className,/coverage-warning/);
});

test('fresh background statistics communicate their refresh interval', () => {
  const ui=fixture();
  ui.originalOverview({}, {counts_status:'ready',counts_as_of:'2026-11-12T12:00:00Z',counts_refresh_interval_seconds:300,indexed_papers:124}, {});
  assert.match(ui.elements.get('summary-status').textContent,/每 5 分钟更新/);
  assert.doesNotMatch(ui.elements.get('summary-status').className,/coverage-warning/);
});

test('scheduled statistics refresh is not misreported as a failed retry', () => {
  const ui=fixture();
  ui.originalOverview({}, {counts_status:'stale',counts_refreshing:true,counts_last_error:null,indexed_papers:124}, {});
  const note=ui.elements.get('summary-status').textContent;
  assert.match(note,/正在后台更新/);
  assert.doesNotMatch(note,/失败|重试/);
});

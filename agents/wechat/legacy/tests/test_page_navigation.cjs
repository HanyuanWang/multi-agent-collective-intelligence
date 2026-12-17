const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
const turn = () => new Promise(resolve => setImmediate(resolve));
function harness(respond) {
  const nodes = new Map(), events = new Map(), calls = [];
  function element(selector) {
    if (!nodes.has(selector)) nodes.set(selector, { innerHTML: '', textContent: '', outerHTML: '', hidden: false, open: false, dataset: {}, addEventListener() {}, querySelector() { return null; } });
    return nodes.get(selector);
  }
  const document = { querySelector: element, querySelectorAll: () => [], addEventListener(type, fn) { const list = events.get(type) || []; list.push(fn); events.set(type, list); }, hidden: false, activeElement: null };
  const context = vm.createContext({ document, window: { addEventListener() {}, scrollTo() {} }, location: { hash: '#sources' }, URL, URLSearchParams, AbortController, FormData, Intl, setTimeout, clearTimeout, setInterval() {}, requestAnimationFrame() {} });
  context.fetch = (url, options) => {
    const call = { url, signal: options.signal }; calls.push(call);
    return new Promise((resolve, reject) => {
      const stop = () => reject(Object.assign(new Error('navigation aborted'), { name: 'AbortError' }));
      if (options.signal?.aborted) return stop();
      options.signal?.addEventListener('abort', stop, { once: true });
      Promise.resolve().then(() => respond(url, options)).then(value => resolve({ ok: true, status: 200, text: async () => JSON.stringify(value) }), reject);
    });
  };
  for (const name of ['research.js', 'quality.js', 'app.js']) {
    let source = fs.readFileSync(path.join(__dirname, '../web', name), 'utf8');
    if (name === 'app.js') source = source.replace(/\nloadPage\(\);\s*$/, '\n');
    vm.runInContext(source, context);
  }
  return { context, calls, events, element,
    state: () => vm.runInContext('state', context),
    go: hash => { context.location.hash = hash; return context.loadPage(); },
    close: () => vm.runInContext('state.pageAbort?.abort()', context)
  };
}

test('sources finish rendering without waiting for the optional login status', async () => {
  const slow = deferred();
  const h = harness(url => url === '/api/weread/status' ? slow.promise : [{ id: 's1', name: 'Visible source', kind: 'official', url: 'https://example.org' }]);
  try {
    await h.go('#sources');
    assert.match(h.element('#main').innerHTML, /Visible source/);
    assert.equal(h.state().loading, false);
    assert.equal(h.state().pendingLoads, 0);
    slow.resolve({ ready: false, paused: true, diagnostic: 'Source paused' });
    await turn();
    assert.match(h.element('.weread-panel').outerHTML, /Source paused/);
  } finally { h.close(); }
});

test('changing routes cancels old requests and a late response cannot replace new data', async () => {
  const oldSources = deferred(), oldStatus = deferred();
  const h = harness(url => url === '/api/sources' ? oldSources.promise : url === '/api/weread/status' ? oldStatus.promise : [{ id: 'a1', title: 'Current article page', integrity_status: 'TITLE_ONLY' }]);
  try {
    const old = h.go('#sources');
    await turn();
    const oldCalls = h.calls.slice();
    await h.go('#articles');
    await old;
    oldSources.resolve([{ id: 's1', name: 'Late old source' }]);
    oldStatus.resolve({ ready: true });
    await turn();
    assert.ok(oldCalls.every(call => call.signal.aborted));
    assert.match(h.element('#main').innerHTML, /Current article page/);
    assert.doesNotMatch(h.element('#main').innerHTML, /Late old source/);
    assert.equal(h.state().page, 'articles');
    assert.equal(h.state().pendingLoads, 0);
    assert.equal(h.state().loading, false);
  } finally { h.close(); }
});

test('industry renders only 100 rows with a working next-page request', async () => {
  const h = harness(url => {
    const page = Number(new URL(url, 'http://localhost').searchParams.get('offset'));
    return Array.from({ length: page ? 1 : 101 }, (_, i) => ({ id: `${page}-${i}`, entity_name: `Fact ${page + i}`, category: 'technology' }));
  });
  try {
    h.state().filters.industryQ = 'inference';
    h.state().filters.industryCat = 'technology';
    await h.go('#industry');
    assert.equal(h.state().data.length, 100);
    assert.match(h.element('#main').innerHTML, /data-industry-offset="100" >下一页/);
    assert.doesNotMatch(h.element('#main').innerHTML, />Fact 100</);
    const target = { dataset: { industryOffset: '100' }, hasAttribute: name => name === 'data-industry-offset' };
    for (const callback of h.events.get('click') || []) await callback({ target: { closest: () => target } });
    const last = new URL(h.calls.at(-1).url, 'http://localhost');
    assert.equal(last.searchParams.get('offset'), '100');
    assert.equal(last.searchParams.get('limit'), '101');
    assert.equal(last.searchParams.get('q'), 'inference');
    assert.equal(last.searchParams.get('category'), 'technology');
    assert.match(h.element('#main').innerHTML, />Fact 100</);
    assert.match(h.element('#main').innerHTML, /data-industry-offset="200" disabled>下一页/);
  } finally { h.close(); }
});

test('overview publishes its main data before optional funding verification', async () => {
  const slow = deferred();
  const h = harness(url => url.startsWith('/api/quality/funding') ? slow.promise : { stats: {}, funding: [], industry: [], alerts: [] });
  try {
    const loading = h.go('#overview');
    await turn();
    assert.match(h.element('#main').innerHTML, /融资核验结果正在单独加载/);
    assert.doesNotMatch(h.element('#main').innerHTML, /正在读取数据库/);
    slow.reject(new Error('optional funding unavailable'));
    await loading;
    assert.match(h.element('#main').innerHTML, /optional funding unavailable/);
    assert.equal(h.state().loading, false);
  } finally { h.close(); }
});

test('operations requests bounded summaries and does not wait for login status', async () => {
  const slow = deferred();
  const h = harness(url => url === '/api/weread/status' ? slow.promise : []);
  try {
    await h.go('#operations');
    assert.ok(h.calls.some(call => call.url === '/api/jobs?limit=101&summary=true&offset=0'));
    assert.ok(h.calls.some(call => call.url === '/api/logs?limit=100&summary=true'));
    assert.match(h.element('#main').innerHTML, /任务每页100条，可翻页查看历史/);
    assert.equal(h.state().loading, false);
  } finally { h.close(); }
});

test('quality route calls receive the captured route abort signal', async () => {
  const slow = deferred();
  const h = harness(url => url.startsWith('/api/quality/entities') ? slow.promise : []);
  try {
    const old = h.go('#quality/entities');
    await turn();
    const qualityCall = h.calls.find(call => call.url.startsWith('/api/quality/entities'));
    assert.ok(qualityCall?.signal);
    await h.go('#articles');
    await old;
    assert.equal(qualityCall.signal.aborted, true);
    slow.resolve({ items: [] });
    await turn();
    assert.equal(h.state().page, 'articles');
    assert.equal(h.state().loading, false);
  } finally { h.close(); }
});


const overviewCore = { stats: {}, funding: [], industry: [{ id: 'core-fact', entity_name: 'Core industry evidence', category: 'technology', value: 'Stored fact text' }], alerts: [] };

test('slow article growth never blocks core overview or completed funding', async () => {
  const growth = deferred();
  const h = harness(url => {
    if (url === '/api/article-growth?summary=true') return growth.promise;
    if (url.startsWith('/api/quality/funding')) return [{ raw_company_name: 'Funding result arrived', fields: {}, status: 'VERIFIED' }];
    if (url === '/api/overview?include_acquisition=false') return overviewCore;
    throw new Error('Unexpected endpoint: ' + url);
  });
  try {
    const loading = h.go('#overview');
    await turn();
    assert.ok(h.calls.some(call => call.url === '/api/overview?include_acquisition=false'));
    assert.match(h.element('#main').innerHTML, /Core industry evidence/);
    assert.match(h.element('#main').innerHTML, /Funding result arrived/);
    assert.match(h.element('#main').innerHTML, /正在核对全文归档并计算真实统计/);
    assert.doesNotMatch(h.element('#main').innerHTML, /正在读取数据库/);
    growth.resolve({ ready: true, metrics: { discovered_articles: 7123 }, levels: {}, months: [] });
    await loading;
    assert.match(h.element('#main').innerHTML, /7,123/);
    assert.doesNotMatch(h.element('#main').innerHTML, /正在核对全文归档并计算真实统计/);
    assert.equal(h.state().loading, false);
  } finally { h.close(); }
});

test('failed article growth leaves the saved core overview usable', async () => {
  const growth = deferred();
  const h = harness(url => url === '/api/article-growth?summary=true' ? growth.promise : url.startsWith('/api/quality/funding') ? [] : overviewCore);
  try {
    const loading = h.go('#overview');
    await turn();
    assert.match(h.element('#main').innerHTML, /Core industry evidence/);
    growth.reject(new Error('Growth statistics unavailable'));
    await loading;
    assert.match(h.element('#main').innerHTML, /Core industry evidence/);
    assert.match(h.element('#main').innerHTML, /Growth statistics unavailable/);
    assert.doesNotMatch(h.element('#main').innerHTML, /重新连接/);
    assert.equal(h.state().pendingLoads, 0);
    assert.equal(h.state().loading, false);
  } finally { h.close(); }
});

test('overview to sources cancels optional panels and late results never republish overview', async () => {
  const growth = deferred(), funding = deferred();
  const h = harness(url => {
    if (url === '/api/article-growth?summary=true') return growth.promise;
    if (url.startsWith('/api/quality/funding')) return funding.promise;
    if (url === '/api/overview?include_acquisition=false') return overviewCore;
    if (url === '/api/sources') return [{ id: 'current-source', name: 'Current sources page', kind: 'official' }];
    if (url === '/api/weread/status') return { paused: true };
    throw new Error('Unexpected endpoint: ' + url);
  });
  try {
    const old = h.go('#overview');
    await turn();
    assert.match(h.element('#main').innerHTML, /Core industry evidence/);
    const optionalCalls = h.calls.filter(call => call.url === '/api/article-growth?summary=true' || call.url.startsWith('/api/quality/funding'));
    await h.go('#sources');
    await old;
    growth.resolve({ ready: true, metrics: { discovered_articles: 9911 }, levels: {}, months: [] });
    funding.resolve([{ raw_company_name: 'Late funding entry', fields: {}, status: 'VERIFIED' }]);
    await turn();
    assert.ok(optionalCalls.every(call => call.signal.aborted));
    assert.match(h.element('#main').innerHTML, /Current sources page/);
    assert.doesNotMatch(h.element('#main').innerHTML, /Core industry evidence|Late funding entry|9,911/);
    assert.equal(h.state().page, 'sources');
    assert.equal(h.state().pendingLoads, 0);
    assert.equal(h.state().loading, false);
  } finally { h.close(); }
});

test('operations summary preserves display titles and pages beyond the first 100 records', async () => {
  const slow = deferred();
  const h = harness(url => {
    if (url === '/api/weread/status') return slow.promise;
    if (url.startsWith('/api/jobs?')) {
      const offset = Number(new URL(url, 'http://localhost').searchParams.get('offset'));
      return offset === 0 ? Array.from({ length: 101 }, (_, i) => ({ id: `job-${i}`, display_title: `AI research task ${i}`, kind: 'search', status: 'queued', attempts: 0 })) : [{ id: 'job-100', display_title: 'Preserved historical task', kind: 'search', status: 'failed', attempts: 2 }];
    }
    return [];
  });
  try {
    await h.go('#operations');
    assert.equal(h.state().data.jobs.length, 100);
    assert.match(h.element('#main').innerHTML, /AI research task 0/);
    assert.match(h.element('#main').innerHTML, /AI research task 99/);
    assert.doesNotMatch(h.element('#main').innerHTML, /AI research task 100/);
    assert.match(h.element('#main').innerHTML, /本页待处理/);
    assert.match(h.element('#main').innerHTML, /data-operations-offset="100" >下一页/);
    const target = { dataset: { operationsOffset: '100' }, hasAttribute: name => name === 'data-operations-offset' };
    for (const callback of h.events.get('click') || []) await callback({ target: { closest: () => target } });
    const request = h.calls.filter(call => call.url.startsWith('/api/jobs?')).at(-1);
    const params = new URL(request.url, 'http://localhost').searchParams;
    assert.equal(params.get('offset'), '100');
    assert.equal(params.get('limit'), '101');
    assert.equal(params.get('summary'), 'true');
    assert.match(h.element('#main').innerHTML, /Preserved historical task/);
    assert.match(h.element('#main').innerHTML, /任务第 2 页 · 本页 1 条/);
    assert.match(h.element('#main').innerHTML, /data-operations-offset="200" disabled>下一页/);
  } finally { h.close(); }
});

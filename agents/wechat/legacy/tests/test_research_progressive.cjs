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
function ui() {
  const context = vm.createContext({ window: {}, document: { addEventListener() {} }, URL, URLSearchParams, location: { hash: '#research' } });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/research.js'), 'utf8'), context);
  return context.window.ResearchUI;
}
const docs = { total: 1, items: [{ id: 'saved-doc', title: 'Saved research article', url: 'https://example.org/article', article_types: [], domains: [] }] };

test('article list renders before a delayed overview, then retains rows when overview fails', async () => {
  const app = ui(), overview = deferred(), first = deferred();
  const result = app.load(['research'], async endpoint => endpoint === '/api/research/overview' ? overview.promise : docs, () => {}, first.resolve);
  const partial = await first.promise;
  assert.equal(partial.data.overview.loading, true);
  assert.match(partial.html, /Saved research article/);
  assert.match(partial.html, /覆盖统计正在单独加载/);
  assert.doesNotMatch(partial.html, /唯一文章（文章族）/);
  overview.reject(new Error('stats unavailable'));
  const final = await result;
  assert.match(final.html, /Saved research article/);
  assert.match(final.html, /stats unavailable/);
  assert.match(final.html, /不能据此认定统计为零/);
  assert.doesNotMatch(final.html, /唯一文章（文章族）/);
});

test('successful overview fills real numbers after the first listing', async () => {
  const app = ui(), overview = deferred(), first = deferred();
  const result = app.load(['research'], async endpoint => endpoint === '/api/research/overview' ? overview.promise : docs, () => {}, first.resolve);
  await first.promise;
  overview.resolve({ unique_documents: 701, unique_articles: 602, fulltext_article_documents: 503, fulltext_resource_documents: 4, metadata_only_documents: 198, reported_quantitative_documents: 99, category_counts: [{ label: 'Technical research', unique_documents: 67 }] });
  const final = await result;
  assert.equal(final.data.overview.unique_documents, 701);
  assert.match(final.html, /701/);
  assert.match(final.html, /Technical research：67（正文 未返回，候选 未返回）/);
  assert.doesNotMatch(final.html, /覆盖统计正在单独加载/);
});

test('saved body renders before optional claims and stays readable on claims failure', async () => {
  const app = ui(), quality = deferred(), first = deferred();
  const document = { id: 'body-doc', title: 'Article with saved body', url: 'https://example.org/body', body_complete: true, source_document: { paragraphs: [{ id: 'p1', text: 'Stored body content remains visible.' }] } };
  const result = app.load(['research', 'body-doc'], async endpoint => endpoint.startsWith('/api/research/quality/') ? quality.promise : document, () => {}, first.resolve);
  const partial = await first.promise;
  assert.match(partial.html, /Stored body content remains visible/);
  assert.match(partial.html, /核验记录正在单独加载/);
  quality.reject(new Error('claims unavailable'));
  const final = await result;
  assert.match(final.html, /Stored body content remains visible/);
  assert.match(final.html, /claims unavailable/);
  assert.match(final.html, /不能据此判断是否已核验/);
});

test('required list failure propagates instead of reporting an empty library', async () => {
  const app = ui();
  let partialCalls = 0;
  await assert.rejects(app.load(['research'], async endpoint => {
    if (endpoint === '/api/research/overview') return {};
    throw new Error('required list unavailable');
  }, () => {}, () => { partialCalls += 1; }), /required list unavailable/);
  assert.equal(partialCalls, 0);
});

test('overlapping routes keep their own API closure and partial callback', async () => {
  const app = ui(), oldOverview = deferred(), oldFirst = deferred();
  const oldCalls = [], newCalls = [];
  const oldResult = app.load(['research'], async endpoint => { oldCalls.push(endpoint); return endpoint === '/api/research/overview' ? oldOverview.promise : docs; }, () => {}, oldFirst.resolve);
  await oldFirst.promise;
  const newResult = await app.load(['research', 'new-doc'], async endpoint => { newCalls.push(endpoint); return endpoint.startsWith('/api/research/quality/') ? { items: [], total: 0 } : { id: 'new-doc', title: 'New page', source_document: { markdown: 'New saved content' } }; }, () => {});
  oldOverview.resolve({ unique_documents: 1, category_counts: [] });
  const oldFinal = await oldResult;
  assert.match(newResult.html, /New saved content/);
  assert.match(oldFinal.html, /Saved research article/);
  assert.equal(oldCalls.length, 2);
  assert.equal(newCalls.length, 2);
  assert.ok(newCalls.every(endpoint => endpoint.includes('new-doc')));
});

// Real read-only Edge checks. No synthetic production records or API mutations.
const fs = require('fs');
const path = require('path');
const os = require('os');
let playwright;
try { playwright = require('playwright'); }
catch { playwright = require(path.join(os.homedir(), '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright')); }
const base = process.env.RT_UI_URL || 'http://127.0.0.1:18790';
const dir = path.resolve(__dirname, '../data/acceptance/gim-ui-' + new Date().toISOString().replace(/[:.]/g, '-'));
fs.mkdirSync(dir, { recursive: true });
const record = { checked_at: new Date().toISOString(), base, result: 'RUNNING', checks: [],
  mutations: [], page_errors: [], console: [], failed_requests: [], api_responses: [], steps: [], screenshots: [],
  boundary: 'Real positive samples and preserved legacy UI only; not proof that all GIM or AI research has been enumerated or deeply analyzed.' };
const check = (name, passed, evidence) => record.checks.push({ name, passed: Boolean(passed), evidence });
const requireThat = (name, passed, evidence) => { check(name, passed, evidence); if (!passed) throw new Error(name); };
const write = (name, value) => fs.writeFileSync(path.join(dir, name), JSON.stringify(value, null, 2));
let browser, page;

(async () => {
  const probe = await playwright.request.newContext({ timeout: 45000 });
  try {
    const response = await probe.get(base + '/api/health');
    requireThat('Independent service identity', response.ok() && (await response.json()).service === 'research-technology');
  } finally { await probe.dispose(); }
  browser = await playwright.chromium.launch({ channel: process.env.RT_BROWSER || 'msedge', headless: true });
  page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
  page.setDefaultTimeout(45000);
  page.on('pageerror', error => record.page_errors.push({ message: error.message, stack: error.stack }));
  page.on('console', message => { if (['error', 'warning'].includes(message.type())) record.console.push({ type: message.type(), text: message.text(), location: message.location() }); });
  page.on('requestfailed', request => record.failed_requests.push({ url: request.url(), method: request.method(), failure: request.failure() }));
  page.on('response', response => {
    if (response.url().startsWith(base + '/api/')) record.api_responses.push({ url: response.url(), status: response.status() });
  });
  await page.route(base + '/api/**', async route => {
    if (route.request().method() !== 'GET') {
      record.mutations.push({ url: route.request().url(), method: route.request().method(), blocked: true });
      return route.abort('blockedbyclient');
    }
    return route.continue();
  });
  async function idle() { await page.waitForFunction(() => !document.getElementById('refresh-all').disabled); }
  async function screenshot(name) {
    const file = path.join(dir, name + '.png');
    const fullPage = !/date-proof|source-evidence|legacy-transformer-evidence/.test(name);
    await page.screenshot({ path: file, fullPage });
    record.screenshots.push(file);
  }
  async function noOverflow(name) {
    const sizes = await page.evaluate(() => {
      const dialog = document.querySelector('dialog[open]');
      return { viewport: innerWidth, document: document.documentElement.scrollWidth,
        dialogClient: dialog?.clientWidth, dialogScroll: dialog?.scrollWidth };
    });
    check(name, sizes.document <= sizes.viewport + 1 && (!sizes.dialogClient || sizes.dialogScroll <= sizes.dialogClient + 1), sizes);
  }
  async function getJSON(apiPath, name) {
    const response = await page.request.get(base + apiPath, { timeout: 45000 });
    requireThat('API ' + name, response.ok(), { status: response.status(), url: apiPath });
    const body = await response.json();
    write(name + '.json', body);
    return body;
  }
  async function search(query, endpoint = '/api/research-results', replacePending = false) {
    if (!replacePending) await idle();
    await page.locator('#library-query').fill(query);
    const responsePromise = page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.origin === new URL(base).origin && url.pathname === endpoint && (url.searchParams.get('q') || '') === query;
    });
    await page.locator('#library-search').evaluate(form => form.requestSubmit());
    const response = await responsePromise;
    requireThat('UI search response ' + query, response.ok(), { endpoint, status: response.status() });
    const data = await response.json();
    await idle();
    if (endpoint === '/api/research-results') {
      await page.waitForFunction(expected => document.getElementById('library-count').textContent.includes('已索引 ' + expected + ' 项'), data.total);
    }
    record.steps.push({ action: 'search', query, endpoint, replace_pending_request: replacePending, total: data.total, rendered_cards: await page.locator('.artifact-card').count(),
      count_label: await page.locator('#library-count').innerText() });
    return data;
  }
  function card(fragment) { return page.locator('.artifact-card').filter({ has: page.locator('a.artifact-source[href*="' + fragment + '"]') }); }
  async function openCandidate(fragment, filename) {
    const target = card(fragment);
    requireThat('One real card ' + fragment, await target.count() === 1);
    const responsePromise = page.waitForResponse(response => new URL(response.url()).pathname.startsWith('/api/candidates/') && response.request().method() === 'GET');
    await target.getByRole('button', { name: '查看元数据与状态', exact: false }).click();
    const response = await responsePromise;
    requireThat('Candidate detail response ' + fragment, response.ok(), response.status());
    const data = await response.json();
    write(filename + '-api.json', data);
    await page.locator('#artifact-dialog[open] #artifact-dialog-title').waitFor();
    const pairs = await page.locator('#artifact-detail .info-pair').evaluateAll(nodes => Object.fromEntries(nodes.map(node => [node.firstElementChild.textContent, node.lastElementChild.textContent])));
    const text = await page.locator('#artifact-detail').innerText();
    write(filename + '-rendered.json', { title: await page.locator('#artifact-dialog-title').innerText(), pairs, text });
    return { data, pairs, text };
  }
  async function closeDetail() { await page.getByRole('button', { name: '关闭研究详情' }).click(); }

  // The unfiltered first page is a separate acceptance checkpoint. Let its
  // real response finish instead of replacing it with a keyword query.
  record.steps.push({ action: 'load_default_library_without_query_or_cancellation' });
  const defaultPageResponse = page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.origin === new URL(base).origin && url.pathname === '/api/research-results'
      && !url.searchParams.has('q') && url.searchParams.get('offset') === '0';
  });
  const defaultStarted = Date.now();
  await page.goto(base + '/#library', { waitUntil: 'domcontentloaded' });
  const defaultResponse = await defaultPageResponse;
  requireThat('Unfiltered default library response200', defaultResponse.status() === 200, defaultResponse.status());
  const defaultData = await defaultResponse.json();
  write('default-library-api.json', defaultData);
  await idle();
  await page.waitForFunction(expected => document.querySelectorAll('#artifact-list .artifact-card').length === expected,
    defaultData.items.length);
  const defaultElapsed = Date.now() - defaultStarted;
  requireThat('Unfiltered real first page completes within15seconds', defaultElapsed <= 15000,
    { elapsed_ms: defaultElapsed, response_url: defaultResponse.url(), total: defaultData.total,
      received: defaultData.items.length, rendered: await page.locator('#artifact-list .artifact-card').count() });
  requireThat('Unfiltered first-page cards preserve actual API count', defaultData.items.length === 50
    && await page.locator('#artifact-list .artifact-card').count() === defaultData.items.length
    && defaultData.total >= defaultData.items.length && await page.locator('#library-query').inputValue() === '',
    { total: defaultData.total, received: defaultData.items.length, rendered: await page.locator('#artifact-list .artifact-card').count() });
  await noOverflow('Default desktop first-page widths');
  await screenshot('desktop-default-library');

  // Delay only delivery of a real GET in this browser, never its contents.
  // Prove that the original workbench can navigate while summary is pending.
  let summaryHeld = false, releaseSummary;
  const summaryGate = new Promise(resolve => { releaseSummary = resolve; });
  const delaySummary = async route => { summaryHeld = true; await summaryGate;
    try { await route.fallback(); } catch {} };
  await page.route(base + '/api/database-summary', delaySummary);
  record.steps.push({ action: 'open_real_workbench_with_browser_transport_delay',
    boundary: 'Only summary GET delivery is held; overview/jobs/library still use real service records.' });
  await page.goto(base + '/#workbench', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => /条任务/.test(document.getElementById('job-list-count').textContent));
  check('Real jobs render while summary is held', summaryHeld && await page.locator('.job-row').count() > 0);
  check('Pending summary values remain unknown', (await page.locator('#overview-stats .stat-value').allTextContents()).every(value => value === '—'));
  await screenshot('desktop-partial-workbench');
  const libraryRequest = page.waitForRequest(request => new URL(request.url()).pathname === '/api/research-results');
  const navigatedAt = Date.now();
  await page.getByRole('button', { name: '科研技术库', exact: false }).click();
  await libraryRequest;
  check('Library request starts without waiting for slow summary', Date.now() - navigatedAt < 2500,
    { request_delay_ms: Date.now() - navigatedAt, summary_was_held: summaryHeld });
  releaseSummary();
  await page.unroute(base + '/api/database-summary', delaySummary);
  record.steps.push({ action: 'open_real_library' });
  await page.getByRole('heading', { name: '科研技术库', exact: true }).waitFor();
  requireThat('Target window remains selected', await page.locator('#library-scope').inputValue() === 'target');
  const gim = await search('GIM AI', '/api/research-results', true);
  await page.getByText('服务已连接', { exact: true }).waitFor();
  write('gim-target-search-api.json', gim);
  const known = new Set(gim.items.map(item => item.candidate_key));
  for (const id of ['2511.18850', '2607.08332', '2607.03935']) check('Known paper ' + id, known.has('arxiv:' + id));
  requireThat('Four GIM target-window records rendered', gim.total === 4 && await page.locator('.artifact-card').count() === 4,
    { api_total: gim.total, cards: await page.locator('.artifact-card').count() });
  check('Organization provenance mode', gim.search?.mode === 'organization_source_relations' && gim.search?.organization_alias_matches?.length > 0);
  check('Institution explanation visible', await page.locator('#artifact-list').innerText().then(text => text.includes('机构关系不等于知识产权归属')));
  const noteWidths = await page.locator('#artifact-list').evaluate(list => ({ list: list.clientWidth,
    notes: [...list.querySelectorAll(':scope > .inline-note')].map(note => note.getBoundingClientRect().width) }));
  check('Institution notes span the result grid', noteWidths.notes.every(width => width >= noteWidths.list - 2), noteWidths);
  const papers = await getJSON('/api/papers?q=GIM%20AI&start_date=2024-11-03&end_date=2026-11-02', 'gim-papers-only-api');
  check('Preview excluded from paper count', papers.total === 3 && papers.items.every(item => item.kind === 'paper'), papers.total);
  const preview = gim.items.find(item => item.kind === 'research_output');
  requireThat('MicroTSM remains a research preview', Boolean(preview) && /microtsm/i.test(preview.title), preview?.title);
  const previewCard = card('microtsm-financial-time-series-market-microstructure');
  check('Preview has explicit non-paper badge', (await previewCard.locator('.artifact-kind').innerText()).includes('研究成果 / 预览'));
  check('Month precision preserves no exact first-submission day', preview.index_date === null && preview.normalized_first_submitted_at === null && preview.date_precision === 'month'
    && preview.normalized_date_lower_bound === '2026-07-01' && preview.normalized_date_upper_bound === '2026-07-31',
    { exact: preview.index_date, first: preview.normalized_first_submitted_at, precision: preview.date_precision,
      lower: preview.normalized_date_lower_bound, upper: preview.normalized_date_upper_bound });
  await noOverflow('Desktop GIM result widths');
  await screenshot('desktop-gim-results');

  const xalpha = await openCandidate('2607.08332', 'xalpha-detail');
  check('X-Alpha visible first submission is July9', xalpha.pairs['首次提交']?.startsWith('2026-07-09'), xalpha.pairs['首次提交']);
  check('X-Alpha current title and v1 date evidence', /X-Alpha/.test(xalpha.data.title) && xalpha.data.index_state?.submission_date_evidence?.version?.version === 'v1'
    && String(xalpha.data.index_state.submission_date_evidence.version.date).startsWith('2026-07-09'), xalpha.data.index_state?.submission_date_evidence);
  const evidenceDetails = page.locator('#artifact-detail details').filter({ has: page.locator('summary').filter({ hasText: '首投日期原始证据与冲突' }) });
  await evidenceDetails.locator(':scope > summary').click();
  const sourceEvidence = await evidenceDetails.locator('pre').innerText();
  check('Version-history source evidence is readable', sourceEvidence.includes('2026-07-09') && sourceEvidence.includes('v1') && /source_url/.test(sourceEvidence));
  await evidenceDetails.scrollIntoViewIfNeeded();
  await noOverflow('Desktop X-Alpha date evidence widths');
  await screenshot('desktop-xalpha-date-proof');
  const versionsDetails = page.locator('#artifact-detail details').filter({ has: page.locator('summary').filter({ hasText: '元数据与论文版本记录' }) });
  await versionsDetails.locator(':scope > summary').click();
  const oldVersions = await versionsDetails.locator('pre').innerText();
  const earlierCreatedClaim = xalpha.data.versions.find(version => version.metadata?.oai_metadata_prefix === 'arXiv'
    && String(version.metadata?.first_submitted_at).startsWith('2026-10-15')
    && /<(?:[a-zA-Z0-9_]+:)?created>\s*2026-10-15\s*</.test(version.metadata?.raw_metadata_xml || ''));
  check('Earlier OAI source-created October15 claim preserved', Boolean(earlierCreatedClaim) && oldVersions.includes('2026-10-15'),
    { current_created_field: xalpha.pairs['源端 created 字段'], archived_version: earlierCreatedClaim?.id,
      source_prefix: earlierCreatedClaim?.metadata?.oai_metadata_prefix, claimed_first: earlierCreatedClaim?.metadata?.first_submitted_at });
  const companyDetails = page.locator('#artifact-detail details').filter({ has: page.locator('summary').filter({ hasText: '主体关联与审核状态' }) });
  await companyDetails.locator(':scope > summary').click();
  const companyText = await companyDetails.locator('pre').innerText();
  check('Original organization relation quotes and URLs remain readable', /Grace Investment Machine|GIM INTELLIGENCE/.test(companyText)
    && companyText.includes('source_url') && companyText.includes('quote') && /official_research_listing|paper_affiliation/.test(companyText));
  await closeDetail();
  const hase = await openCandidate('2607.03935', 'hase-detail');
  check('HASE visible first submission is July4', hase.pairs['首次提交']?.startsWith('2026-07-04'), hase.pairs['首次提交']);
  await closeDetail();
  const micro = await openCandidate('microtsm-financial-time-series-market-microstructure', 'microtsm-detail');
  check('Preview detail retains a month rather than invented submission day', micro.pairs['首次提交'] === '未记录' && /2026-07-01.*2026-07-31/.test(micro.pairs['日期范围'] || ''), micro.pairs);
  await closeDetail();

  const oldTitle = 'XALPHA: A Memory-Driven AI Quant Researcher for Hypothesis-to-Code Alpha Discovery';
  const oldTitleData = await search(oldTitle);
  write('xalpha-old-title-search-api.json', oldTitleData);
  check('Complete historical XALPHA title finds one current work', oldTitleData.total === 1 && oldTitleData.items[0].candidate_key === 'arxiv:2607.08332',
    { total: oldTitleData.total, title: oldTitleData.items[0]?.title, channels: oldTitleData.items[0]?.search_match_channels });
  const cog = await search('CogAlpha');
  check('CogAlpha project alias is searchable', cog.total === 1 && cog.items[0].candidate_key === 'arxiv:2511.18850', { total: cog.total, title: cog.items[0]?.title });
  await openCandidate('2511.18850', 'cogalpha-metadata-detail');
  const acquiredResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/artifacts/6f5734b2ab8d4ab0a2d1676201254a0a');
  await page.locator('#artifact-detail .detail-open-acquired').click();
  const acquired = await acquiredResponse;
  requireThat('CogAlpha acquired detail response', acquired.ok(), acquired.status());
  const fulltext = await acquired.json();
  write('cogalpha-reviewed-fulltext-api.json', fulltext);
  await page.waitForFunction(() => document.querySelectorAll('#artifact-detail .experiment-card').length === 132);
  const reviewedCells = (fulltext.experiments || []).map(row => row.data || row);
  check('All132 reviewed author-reported experiment cells are visible', reviewedCells.length === 132
    && await page.locator('#artifact-detail .experiment-card').count() === 132);
  check('CogAlpha source version and partial analysis remain explicit', fulltext.version === 'v4'
    && fulltext.analysis_status === 'extractive_partial'
    && (await page.locator('#artifact-detail .detail-meta').innerText()).includes('深度分析待处理'),
    { version: fulltext.version, analysis_status: fulltext.analysis_status });
  check('No reviewed cell claims platform reproduction', reviewedCells.every(row => row.result_origin === 'author_reported' && row.reproduced === false));
  check('Each reviewed cell retains row, column and source evidence', reviewedCells.every(row => row.quote?.includes('CSI300 | 10 days')
    && row.evidence_locator?.table_id === 'S4.T1.2.1' && Number.isInteger(row.evidence_locator.row)
    && Number.isInteger(row.evidence_locator.column) && row.source_version === 'v4'
    && row.raw_sha256 === 'd9cd3e60b8b4cc523e1790a8abb9d98726943a01fafc3ffa9686c94608605188'));
  check('Baseline mining rounds remain unknown', reviewedCells.filter(row => row.method_category !== 'CogAlpha')
    .every(row => row.uncertainty?.mining_rounds_as_reported === null));
  const own = reviewedCells.filter(row => row.method_category === 'CogAlpha');
  check('CogAlpha six printed metrics retain exact values', own.length === 6
    && own.find(row => row.metric === 'IC')?.value_as_reported === '0.0591'
    && own.find(row => row.metric === 'RankICIR')?.value_as_reported === '0.4350'
    && own.find(row => row.metric === 'AER')?.value_as_reported === '0.1639'
    && own.find(row => row.metric === 'IR')?.value_as_reported === '1.8999');
  check('Earlier extraction is retained alongside reviewed extraction', fulltext.versions.some(row => row.id === '1ab6c18cb69046ab9cdaada75eefa48b')
    && fulltext.versions.some(row => row.id === '2133669824bf473cb70580c14d327972'));
  const reviewedIndex = (fulltext.experiments || []).findIndex(row => (row.data || row).method_category === 'CogAlpha'
    && (row.data || row).metric === 'IC');
  requireThat('Reviewed CogAlpha IC card is identified by method and metric', reviewedIndex >= 0);
  const reviewedEvidence = page.locator('#artifact-detail .experiment-card').nth(reviewedIndex).locator('.evidence-details').first();
  await reviewedEvidence.locator(':scope > summary').click();
  const reviewedQuote = await reviewedEvidence.locator('blockquote').innerText();
  check('Reviewed experiment quote opens with method and dataset context', reviewedQuote.includes('CogAlpha | gpt-oss-120B | CSI300 | 10 days')
    && reviewedQuote.includes('0.0591'));
  await reviewedEvidence.scrollIntoViewIfNeeded();
  await noOverflow('Desktop CogAlpha experiment evidence widths');
  await screenshot('desktop-cogalpha-source-evidence');
  write('cogalpha-reviewed-experiment-rendered.json', { experiment_cards: await page.locator('#artifact-detail .experiment-card').count(),
    quote: reviewedQuote, analysis_status: fulltext.analysis_status, source_version: fulltext.version });
  await closeDetail();

  await page.setViewportSize({ width: 390, height: 844 });
  await search('GIM AI');
  await noOverflow('Mobile GIM result widths');
  await screenshot('mobile-gim-results');
  await openCandidate('2607.08332', 'mobile-xalpha-detail');
  const mobileDateProof = page.locator('#artifact-detail details').filter({ has: page.locator('summary').filter({ hasText: '首投日期原始证据与冲突' }) });
  await mobileDateProof.locator(':scope > summary').click();
  await mobileDateProof.scrollIntoViewIfNeeded();
  await noOverflow('Mobile X-Alpha source evidence widths');
  await screenshot('mobile-xalpha-source-evidence');
  await closeDetail();

  // Reproduce the old failing route with explicit request completion, so a JS
  // renderer failure is distinguishable from a test racing a pending refresh.
  await idle();
  const layerResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/artifacts');
  await page.locator('#library-layer').selectOption('acquired');
  await layerResponse;
  await idle();
  const transformer = await search('Attention Is All You Need', '/api/artifacts');
  write('legacy-transformer-artifacts-api.json', transformer);
  const artifactItems = Array.isArray(transformer) ? transformer : transformer.items || [];
  requireThat('Legacy acquired Transformer record exists', artifactItems.length > 0, artifactItems.map(item => ({ id: item.id, title: item.title })));
  await page.getByRole('button', { name: '阅读研究与证据', exact: false }).first().waitFor();
  check('Legacy L2 cards render after awaited response', await page.locator('.artifact-card').count() === artifactItems.length, await page.locator('#library-count').innerText());
  await page.getByRole('button', { name: '阅读研究与证据', exact: false }).first().click();
  await page.locator('#artifact-dialog[open] #artifact-dialog-title').waitFor();
  const originalEvidence = page.locator('#artifact-detail .evidence-details').first();
  await originalEvidence.locator(':scope > summary').click();
  const quote = await originalEvidence.locator('blockquote').innerText();
  check('Legacy acquired original evidence opens', quote.length >= 20 && (await page.locator('#artifact-dialog-title').innerText()).includes('Attention'),
    { quote_characters: quote.length, title: await page.locator('#artifact-dialog-title').innerText() });
  await noOverflow('Mobile legacy L2 evidence widths');
  await screenshot('mobile-legacy-transformer-evidence');
  await closeDetail();
  check('No JavaScript runtime errors', record.page_errors.length === 0, record.page_errors);
  check('No API mutation attempted', record.mutations.length === 0, record.mutations);
  check('No failed production API responses', !record.api_responses.some(response => response.status >= 400), record.api_responses.filter(response => response.status >= 400));
  record.result = record.checks.every(entry => entry.passed) ? 'PASS' : 'FAIL';
})().catch(async error => {
  record.result = 'FAIL'; record.failure = { message: error.message, stack: error.stack };
  if (page) {
    try { await page.screenshot({ path: path.join(dir, 'failure.png'), fullPage: true }); record.screenshots.push(path.join(dir, 'failure.png')); } catch {}
    try { fs.writeFileSync(path.join(dir, 'failure.html'), await page.content()); } catch {}
    try { write('failure-rendered.json', await page.evaluate(() => ({ url: location.href, text: document.body.innerText,
      layer: document.getElementById('library-layer')?.value, query: document.getElementById('library-query')?.value,
      global_message: document.getElementById('global-message')?.textContent, library_count: document.getElementById('library-count')?.textContent }))); } catch {}
  }
}).finally(async () => {
  if (record.result === 'FAIL' && page) {
    try { if (!fs.existsSync(path.join(dir, 'failure.html'))) fs.writeFileSync(path.join(dir, 'failure.html'), await page.content()); } catch {}
    try { if (!fs.existsSync(path.join(dir, 'failure.png'))) { await page.screenshot({ path: path.join(dir, 'failure.png'), fullPage: true }); record.screenshots.push(path.join(dir, 'failure.png')); } } catch {}
    try { if (!fs.existsSync(path.join(dir, 'failure-rendered.json'))) write('failure-rendered.json', await page.evaluate(() => ({ url: location.href, text: document.body.innerText,
      layer: document.getElementById('library-layer')?.value, query: document.getElementById('library-query')?.value,
      global_message: document.getElementById('global-message')?.textContent, library_count: document.getElementById('library-count')?.textContent }))); } catch {}
  }
  record.completed_at = new Date().toISOString();
  write('result.json', record);
  if (browser) await browser.close();
  console.log(JSON.stringify({ result: record.result, checked_at: record.checked_at, completed_at: record.completed_at,
    checks: record.checks.length, failed_checks: record.checks.filter(entry => !entry.passed), failure: record.failure,
    page_errors: record.page_errors, mutations: record.mutations, directory: dir }));
  if (record.result !== 'PASS') process.exitCode = 1;
});

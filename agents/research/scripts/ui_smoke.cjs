// Read-only smoke against the real independent service. No synthetic production data.
const fs = require('fs');
const path = require('path');
const os = require('os');
let playwright;
try { playwright = require('playwright'); }
catch { playwright = require(path.join(os.homedir(), '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright')); }
const base = process.env.RT_UI_URL || 'http://127.0.0.1:18790';

(async () => {
  const probe = await playwright.request.newContext();
  try {
    const response = await probe.get(base + '/api/health');
    if (!response.ok() || (await response.json()).service !== 'research-technology') throw new Error('Target is not the independent research-technology service; stopping before UI interaction');
  } finally { await probe.dispose(); }
  const browser = await playwright.chromium.launch({ channel: process.env.RT_BROWSER || 'msedge', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
    const errors = [], mutations = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', req => { if (req.url().startsWith(base + '/api/') && req.method() !== 'GET') mutations.push(req.url()); });
    await page.goto(base, { waitUntil: 'networkidle' });
    await page.getByText('服务已连接', { exact: true }).waitFor();
    await page.getByRole('heading', { name: '从研究问题，到原始证据', exact: true }).waitFor();
    await page.getByLabel('研究入口', { exact: true }).selectOption('official');
    await page.getByLabel('公开研究页面 URL', { exact: true }).waitFor();
    await page.getByLabel('任务方式', { exact: true }).selectOption('backfill');
    await page.getByLabel('历史起始日期', { exact: true }).waitFor();
    await page.getByLabel('任务方式', { exact: true }).selectOption('continuous');
    await page.getByLabel('检查间隔 / 小时', { exact: true }).waitFor();
    await page.getByLabel('任务方式', { exact: true }).selectOption('on_demand');
    await page.getByLabel('研究入口', { exact: true }).selectOption('arxiv');
    const overviewResponse = await page.request.get(base + '/api/overview');
    if (!overviewResponse.ok()) throw new Error('Overview API unavailable');
    const overview = await overviewResponse.json();
    const dir = path.resolve(__dirname, '../data/acceptance/ui-' + new Date().toISOString().replace(/[:.]/g, '-'));
    fs.mkdirSync(dir, { recursive: true });
    await page.screenshot({ path: path.join(dir, 'desktop.png'), fullPage: true });
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) throw new Error('Desktop horizontal overflow');
    await page.getByRole('button', { name: '来源与运行', exact: false }).click();
    await page.locator('.source-row').first().waitFor();
    const sourceResponse = await page.request.get(base + '/api/sources');
    const sources = (await sourceResponse.json()).items;
    const owned = sources.filter(s => s.owner_agent === 'research-technology');
    if (await page.locator('.source-row').count() !== owned.length) throw new Error('Owned-source filter mismatches API');
    await page.getByRole('checkbox', { name: '仅本 Agent 负责' }).uncheck();
    if (await page.locator('.source-row').count() !== sources.length) throw new Error('All-source filter mismatches API');
    await page.getByLabel('搜索来源', { exact: true }).fill(sources[0].name);
    if (await page.locator('.source-row').count() === 0) throw new Error('Source-name search missing existing source');
    await page.getByLabel('搜索来源', { exact: true }).fill('');
    await page.getByRole('checkbox', { name: '仅本 Agent 负责' }).check();
    await page.setViewportSize({ width: 390, height: 844 });
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) throw new Error('Mobile horizontal overflow');
    await page.screenshot({ path: path.join(dir, 'mobile-sources.png'), fullPage: true });
    await page.getByRole('button', { name: '科研技术库', exact: false }).click();
    await page.getByRole('button', { name: '查看元数据与状态', exact: false }).first().waitFor();
    const indexedCards=await page.locator('.artifact-card').count();
    if (indexedCards < 1) throw new Error('Real metadata library did not render');
    if ((await page.locator('#library-count').innerText()).includes('当前索引')) throw new Error('Target-date API rows were unexpectedly rejected by UI date guard');
    await page.getByRole('button', { name: '查看元数据与状态', exact: false }).first().click();
    await page.locator('#artifact-dialog-title').waitFor();
    if (!(await page.locator('#artifact-detail').innerText()).includes('日期依据')) throw new Error('Date evidence missing from metadata details');
    await page.getByRole('button', { name: '关闭研究详情' }).click();
    await page.locator('#library-layer').selectOption('acquired');
    await page.locator('#library-query').fill('Attention Is All You Need');
    await page.locator('#library-search').evaluate(form => form.requestSubmit());
    await page.getByRole('button', { name: '阅读研究与证据', exact: false }).first().waitFor();
    const artifactResponse = await page.request.get(base + '/api/artifacts');
    const artifacts = (await artifactResponse.json()).items;
    let detailChecked = false, evidenceChecked = false;
    if (artifacts.length) {
      await page.locator('.artifact-card').first().waitFor();
      await page.getByRole('button', { name: '阅读研究与证据', exact: false }).first().click();
      await page.locator('#artifact-dialog-title').waitFor();
      detailChecked = true;
      const evidence = page.locator('.evidence-details').first();
      if (await evidence.count()) { await evidence.locator(':scope > summary').click(); await evidence.locator('blockquote').waitFor(); evidenceChecked = true; }
      await page.screenshot({ path: path.join(dir, 'mobile-research-detail.png'), fullPage: true });
      if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) throw new Error('Research detail horizontal overflow');
      await page.getByRole('button', { name: '关闭研究详情' }).click();
    } else await page.getByText('当前范围内没有研究记录', { exact: true }).waitFor();
    if (errors.length) throw new Error(errors.join('; '));
    if (mutations.length) throw new Error('Unexpected production API mutation: ' + mutations.join('; '));
    const result = { result: 'PASS', base, checked_at: new Date().toISOString(), real_sources: sources.length, research_owned_sources: owned.length, real_artifacts: artifacts.length, indexed_cards:indexedCards,detail_checked: detailChecked, evidence_checked: evidenceChecked, model_calls: 0, mutations, overview_counts: overview.counts, screenshots_directory: dir };
    fs.writeFileSync(path.join(dir, 'result.json'), JSON.stringify(result, null, 2));
    console.log(JSON.stringify(result));
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });

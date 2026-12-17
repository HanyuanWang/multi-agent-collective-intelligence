// Read-only browser acceptance for the existing live research workbench.
const fs=require('fs'),path=require('path'),os=require('os'),assert=require('assert');
let playwright;try{playwright=require('playwright');}catch{playwright=require(path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));}
const base=process.env.RT_UI_URL||'http://127.0.0.1:18790';
const project='D:/YanXu/investment-agent/research-technology';
const dir=path.join(project,'data/acceptance/search-ui-'+new Date().toISOString().replace(/[:.]/g,'-'));
fs.mkdirSync(dir,{recursive:true});
const record={started_at:new Date().toISOString(),base,checks:[],page_errors:[],api_mutations:[],search_reads:[],screenshots:[],result:'RUNNING'};
function check(name,condition,evidence){record.checks.push({name,passed:!!condition,evidence});assert(condition,name);}
let browser,page;
async function idle(){await page.waitForFunction(()=>!document.getElementById('refresh-all').disabled&&document.getElementById('artifact-list').getAttribute('aria-busy')==='false'&&document.getElementById('library-status').textContent.length>0,{},{timeout:45000});const status=await page.locator('#library-status').innerText();assert(status.startsWith('已更新'),'Live search did not finish successfully: '+status);}
async function search(q){await page.locator('#library-query').fill(q);await page.locator('#library-search').evaluate(form=>form.requestSubmit());await idle();}
async function screenshot(name){const file=path.join(dir,name+'.png');await page.screenshot({path:file,fullPage:true});record.screenshots.push(file);}
async function noOverflow(name){const evidence=await page.evaluate(()=>({viewport:innerWidth,width:document.documentElement.scrollWidth}));check(name,evidence.width<=evidence.viewport+1,evidence);}
(async()=>{
  browser=await playwright.chromium.launch({channel:process.env.RT_BROWSER||'msedge',headless:true});
  page=await browser.newPage({viewport:{width:1440,height:1050}});page.setDefaultTimeout(45000);
  page.on('pageerror',e=>record.page_errors.push(e.message));
  page.on('request',req=>{if(req.url().startsWith(base+'/api/')&&req.method()!=='GET')record.api_mutations.push({method:req.method(),url:req.url()});});
  page.on('response',async response=>{if(new URL(response.url()).pathname==='/api/research-results'){let body;try{body=await response.json();}catch{}record.search_reads.push({url:response.url(),status:response.status(),total:body?.total});}});
  await page.goto(base+'/?q=GIM%20AI#library',{waitUntil:'domcontentloaded'});await idle();
  check('URL restores GIM AI and library',await page.locator('#library-query').inputValue()==='GIM AI'&&await page.locator('#view-library').isVisible());
  const sourceHrefs=await page.locator('.artifact-source').evaluateAll(nodes=>nodes.map(n=>n.href));
  check('Three real GIM papers discoverable', ['2511.18850','2607.08332','2607.03935'].every(id=>sourceHrefs.some(h=>h.includes(id))),sourceHrefs);
  await noOverflow('Desktop no horizontal overflow');await screenshot('desktop-gim-library');

  // A rapid sequence must cause one browser request for the final string.
  const before=record.search_reads.length;
  await page.locator('#library-query').fill('C');await page.locator('#library-query').fill('Cog');await page.locator('#library-query').fill('CogAlpha');
  await page.waitForTimeout(650);await idle();
  const rapid=record.search_reads.slice(before);
  check('Input debounce only requests final keyword',rapid.length===1&&new URL(rapid[0].url).searchParams.get('q')==='CogAlpha',rapid);

  const beforeIME=record.search_reads.length;
  await page.locator('#library-query').evaluate(input=>{input.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true}));input.value='GIM';input.dispatchEvent(new InputEvent('input',{bubbles:true,isComposing:true}));});
  await page.waitForTimeout(600);
  check('IME composition does not issue partial query',record.search_reads.length===beforeIME);
  await page.locator('#library-query').evaluate(input=>{input.value='GIM AI';input.dispatchEvent(new CompositionEvent('compositionend',{bubbles:true,data:'GIM AI'}));});
  await page.waitForTimeout(650);await idle();
  check('IME completion triggers actual final query',record.search_reads.length===beforeIME+1&&new URL(record.search_reads.at(-1).url).searchParams.get('q')==='GIM AI');

  // Hold delivery of a real server response, then replace it with another real query.
  let heldReady,releaseHeld;
  const heldPromise=new Promise(r=>heldReady=r),releasePromise=new Promise(r=>releaseHeld=r);
  await page.route(base+'/api/research-results?**',async route=>{
    if(new URL(route.request().url()).searchParams.get('q')==='HASE'){
      const actual=await route.fetch();heldReady({status:actual.status(),body:await actual.json()});await releasePromise;
      try{await route.fulfill({response:actual});}catch{}return;
    }await route.continue();
  });
  await page.locator('#library-query').fill('HASE');await page.locator('#library-search').evaluate(form=>form.requestSubmit());
  const held=await Promise.race([heldPromise,new Promise((_,reject)=>setTimeout(()=>reject(new Error('Actual held GET exceeded45seconds')),45000))]);check('Delayed response obtained from real API',held.status===200&&held.body.total>0,{status:held.status,total:held.body.total});
  await search('X-Alpha');const finalTitles=await page.locator('.artifact-title').allTextContents();releaseHeld();await page.waitForTimeout(500);
  check('Stale response cannot replace latest results',JSON.stringify(await page.locator('.artifact-title').allTextContents())===JSON.stringify(finalTitles)&&finalTitles.some(t=>/X-Alpha/i.test(t)),{finalTitles});
  await page.unroute(base+'/api/research-results?**');

  await page.locator('#library-field').selectOption('identifier');await search('2607.08332');
  check('Identifier field exact paper result',(await page.locator('.artifact-card').count())===1&&(await page.locator('.artifact-source').first().getAttribute('href')).includes('2607.08332'));
  await page.locator('#library-field').selectOption('all');await search('GIM AI');
  await page.locator('#library-stage').selectOption('analyzed');await idle();
  check('Server-backed analyzed filter returns three reviewed GIM papers',await page.locator('.artifact-card').count()===3,await page.locator('#library-count').innerText());
  await page.locator('#library-sort').selectOption('oldest');await idle();
  await page.locator('#library-scope').selectOption('custom');
  await page.locator('#library-start-date').fill('2025-01-01');await page.locator('#library-start-date').dispatchEvent('change');
  await page.locator('#library-end-date').fill('2026-11-02');await page.locator('#library-end-date').dispatchEvent('change');await idle();
  const saved=page.url();await page.reload({waitUntil:'domcontentloaded'});await idle();
  check('Reload restores filters and custom dates',await page.locator('#library-query').inputValue()==='GIM AI'&&await page.locator('#library-stage').inputValue()==='analyzed'&&await page.locator('#library-sort').inputValue()==='oldest'&&await page.locator('#library-start-date').inputValue()==='2025-01-01'&&page.url()===saved,saved);
  await page.locator('#library-unknown-dates').check();await idle();
  check('Unknown date option persists in URL',new URL(page.url()).searchParams.get('unknown')==='1');
  await page.locator('#library-copy-link').click();
  check('Copy link reports local access boundary',/本机|共享访问|请复制/.test(await page.locator('#library-share-note').innerText()));

  await page.locator('#library-reset').click();await idle();
  await page.locator('#library-page-size').selectOption('20');await idle();
  check('Server pagination page size20',await page.locator('.artifact-card').count()===20);
  const firstIds=await page.locator('.artifact-source').evaluateAll(nodes=>nodes.map(n=>n.href));
  await page.locator('#library-next').click();await idle();
  const nextIds=await page.locator('.artifact-source').evaluateAll(nodes=>nodes.map(n=>n.href));
  check('Next page has distinct rows and URL offset',new URL(page.url()).searchParams.get('offset')==='20'&&JSON.stringify(firstIds)!==JSON.stringify(nextIds));
  await page.goBack({waitUntil:'domcontentloaded'});await idle();
  check('Browser back restores page1',!new URL(page.url()).searchParams.has('offset')&&await page.locator('#library-page-state').innerText().then(t=>t.startsWith('第 1 ')));
  await page.locator('#library-page-number').fill('3');await page.locator('#library-jump').evaluate(form=>form.requestSubmit());await idle();
  check('Page jump uses correct offset',new URL(page.url()).searchParams.get('offset')==='40');
  await page.setViewportSize({width:390,height:844});await noOverflow('Mobile no horizontal overflow');await screenshot('mobile-library-filters');

  await search('no-research-match-9b0eca0ad8bb45c2');
  check('Empty result offers filter reset',await page.getByText('当前检索范围没有索引记录',{exact:true}).isVisible()&&await page.locator('.empty-state button').isVisible());
  await search('GIM AI');await page.locator('#library-layer').selectOption('acquired');await idle();
  check('Original acquired-data layer retained with scoped filters disabled',await page.locator('#library-field').isDisabled()&&await page.locator('#library-sort').isDisabled());
  await page.getByRole('button',{name:'研究工作台',exact:false}).click();
  await page.getByRole('heading',{name:'从研究问题，到原始证据',exact:true}).waitFor();
  check('Original workbench retained',await page.locator('#job-form').isVisible());
  check('No JavaScript errors',record.page_errors.length===0,record.page_errors);check('No production mutation',record.api_mutations.length===0,record.api_mutations);
  record.result='PASS';
})().catch(e=>{record.result='FAIL';record.error=e.stack;console.error(e);process.exitCode=1;}).finally(async()=>{record.finished_at=new Date().toISOString();fs.writeFileSync(path.join(dir,'result.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({result:record.result,checks:record.checks.length,receipt:path.join(dir,'result.json'),error:record.error}));await browser?.close();});

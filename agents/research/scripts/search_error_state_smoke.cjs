// Read-only browser checks. Only the specified 503/delay faults are synthetic.
// Successful research payloads always come from the real matching GET query.
const fs=require('fs'),path=require('path'),os=require('os'),assert=require('assert');
let pw;try{pw=require('playwright');}catch{pw=require(path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));}
const base='http://127.0.0.1:18790';
const dir=path.join('D:/ResearchTechnologyIntelligenceAgent-runtime/data/acceptance','search-error-ui-'+new Date().toISOString().replace(/[:.]/g,'-'));fs.mkdirSync(dir,{recursive:true});
const record={started_at:new Date().toISOString(),base,result:'RUNNING',boundary:'Synthetic HTTP503/delayed delivery only; successful data from real GETs; no production writes',checks:[],page_errors:[],api_mutations:[],screenshots:[]};
let browser,page,releaseCognitive,heldCognitive=false,mode='hold-cognitive',faultGimCount=0,networkGimCount=0,latePayload,releaseLate,heldLate=false;
function check(name,passed,evidence){record.checks.push({name,passed:!!passed,evidence});assert(passed,name);}
async function updated(){await page.waitForFunction(()=>!document.getElementById('refresh-all').disabled&&document.getElementById('library-status').textContent.startsWith('已更新'),{},{timeout:25000});}
async function failure(){await page.waitForFunction(()=>document.getElementById('library-count').textContent==='本次结果不可用'&&!!document.getElementById('library-retry'),{},{timeout:10000});}
async function query(value){await page.locator('#library-query').fill(value);await page.locator('#library-search').evaluate(form=>form.requestSubmit());}
(async()=>{
  browser=await pw.chromium.launch({channel:'msedge',headless:true});
  page=await browser.newPage({viewport:{width:1440,height:1000}});
  page.on('pageerror',error=>record.page_errors.push(error.message));
  page.on('request',request=>{if(request.url().startsWith(base+'/api/')&&request.method()!=='GET')record.api_mutations.push({url:request.url(),method:request.method()});});
  await page.route('**/api/research-results?*',async route=>{
    const q=new URL(route.request().url()).searchParams.get('q')||'';
    if(q==='cognitive'&&mode==='hold-cognitive'){
      heldCognitive=true;await new Promise(resolve=>{releaseCognitive=resolve;});
      try{await route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({detail:'数据库暂时繁忙，请缩小搜索范围或稍后重试。'})});}catch{}
      return;
    }
    if(q==='GIM AI'&&mode==='fault-gim-once'&&faultGimCount++===0){await route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({detail:'SYNTHETIC HTTP503 for read-only retry verification'})});return;}
    if(q==='GIM AI'&&mode==='network-gim-once'&&networkGimCount++===0){await route.abort('connectionfailed');return;}
    if(q==='XALPHA'&&mode==='hold-real-success'){
      latePayload=await route.fetch();check('Delayed old success payload is from real matching API',latePayload.status()===200);
      heldLate=true;await new Promise(resolve=>{releaseLate=resolve;});try{await route.fulfill({response:latePayload});}catch{}return;
    }
    await route.continue();
  });
  await page.goto(base+'/?q=GIM%20AI#library',{waitUntil:'domcontentloaded'});await updated();
  const initialCount=await page.locator('#library-count').innerText();
  const initialURLs=await page.locator('.artifact-source').evaluateAll(nodes=>nodes.map(node=>node.href));
  check('Initial successful results are real GIM research',initialURLs.length===4&&['2511.18850','2607.08332','2607.03935'].every(id=>initialURLs.some(url=>url.includes(id))),{count:initialCount});
  await page.locator('#library-query').fill('cognitive');
  check('Input immediately removes old cards and old total',await page.locator('.artifact-card').count()===0&&await page.locator('#library-count').innerText()==='正在检索…');
  await page.waitForFunction(()=>document.getElementById('artifact-list').getAttribute('aria-busy')==='true');
  for(let i=0;i<100&&!heldCognitive;i++)await page.waitForTimeout(20);
  check('Synthetic cognitive response held while showing pending state',heldCognitive&&await page.locator('#library-count').innerText()==='正在检索…'&&!await page.locator('#library-pagination').isVisible());
  releaseCognitive();await failure();
  check('HTTP503 displays unavailable rather than zero or old total',(await page.locator('#library-count').innerText())==='本次结果不可用'&&await page.locator('.artifact-card').count()===0&&!await page.locator('#library-pagination').isVisible());
  check('Failure names current query and offers retry',(await page.locator('#artifact-list').innerText()).includes('“cognitive”的搜索未完成')&&await page.getByRole('button',{name:'重试本次搜索',exact:true}).isVisible());
  check('Old data timestamp is not presented as current',await page.locator('#data-as-of').innerText()==='本次检索数据时间未取得');
  check('HTTP503 keeps service reachable rather than claiming disconnection',await page.locator('#connection-text').innerText()==='服务已连接 · 本次查询未完成');
  const errorShot=path.join(dir,'cognitive-http503.png');await page.screenshot({path:errorShot,fullPage:true});record.screenshots.push(errorShot);
  mode='normal';await query('GIM AI');await updated();check('Changing search recovers real results',await page.locator('.artifact-card').count()===4&&!await page.locator('#global-message').isVisible());
  mode='fault-gim-once';await page.locator('#refresh-all').click();await failure();
  check('Failed manual refresh also clears stale success',await page.locator('.artifact-card').count()===0&&await page.locator('#library-count').innerText()==='本次结果不可用');
  await page.getByRole('button',{name:'重试本次搜索',exact:true}).click();await updated();
  check('Retry performs real matching GET and restores data',faultGimCount>=2&&await page.locator('.artifact-card').count()===4&&!await page.locator('#library-retry').count());
  mode='network-gim-once';await page.locator('#refresh-all').click();await failure();
  check('A real network-failure signal displays disconnected',await page.locator('#connection-text').innerText()==='服务未连接'&&await page.locator('.artifact-card').count()===0);
  mode='normal';await page.getByRole('button',{name:'重试本次搜索',exact:true}).click();await updated();
  check('Retry after network failure reconnects with real data',await page.locator('.artifact-card').count()===4&&await page.locator('#connection-text').innerText()==='服务已连接');
  mode='hold-real-success';await query('XALPHA');
  for(let i=0;i<300&&!heldLate;i++)await page.waitForTimeout(20);
  check('Real old success has been held',heldLate);
  mode='normal';await query('GIM AI');await updated();releaseLate();await page.waitForTimeout(150);
  const finalURLs=await page.locator('.artifact-source').evaluateAll(nodes=>nodes.map(node=>node.href));
  check('Late old success cannot replace current-query results',await page.locator('#library-query').inputValue()==='GIM AI'&&finalURLs.length===4&&initialURLs.every(url=>finalURLs.includes(url)));
  await page.setViewportSize({width:390,height:844});
  mode='fault-gim-once';faultGimCount=0;await page.locator('#refresh-all').click();await failure();
  const dims=await page.evaluate(()=>({width:document.documentElement.scrollWidth,viewport:innerWidth}));
  check('Mobile error and retry fit viewport',dims.width<=dims.viewport+1,dims);
  const mobile=path.join(dir,'mobile-http503.png');await page.screenshot({path:mobile,fullPage:true});record.screenshots.push(mobile);
  check('No JavaScript errors',record.page_errors.length===0,record.page_errors);check('No production API mutation',record.api_mutations.length===0,record.api_mutations);
  record.result='PASS';
})().catch(error=>{record.result='FAIL';record.error=String(error.stack||error);process.exitCode=1;}).finally(async()=>{
  releaseCognitive?.();releaseLate?.();record.finished_at=new Date().toISOString();
  record.source_files=['web/app.js','web/index.html'].map(name=>{const source=path.join('D:/YanXu/investment-agent/research-technology',name);return {path:source,sha256:require('crypto').createHash('sha256').update(fs.readFileSync(source)).digest('hex')};});
  const receipt=path.join(dir,'result.json');fs.writeFileSync(receipt,JSON.stringify(record,null,2));console.log(JSON.stringify({result:record.result,checks:record.checks.length,receipt,error:record.error}));await browser?.close();
});

// Authenticated read-only browser check; password only held in process memory.
const fs=require('fs'),path=require('path'),os=require('os'),assert=require('assert');
let playwright;try{playwright=require('playwright');}catch{playwright=require(path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));}
const base=process.env.RT_SHARE_URL||'http://127.0.0.1:18791';
const dir=path.join('D:/ResearchTechnologyIntelligenceAgent-runtime/data/acceptance','shared-ui-'+new Date().toISOString().replace(/[:.]/g,'-'));fs.mkdirSync(dir,{recursive:true});
const credentials=fs.readFileSync('D:/ResearchTechnologyIntelligenceAgent-runtime/private/share-login/VIEWER-CREDENTIALS.txt','utf8');
const username=credentials.match(/(?:用户名|Username)\s*[：:]\s*([^\r\n]+)/i)?.[1]?.trim(),password=credentials.match(/(?:密码|Password)\s*[：:]\s*([^\r\n]+)/i)?.[1]?.trim();
if(!username||!password)throw new Error('Could not parse protected credential file; no credential contents printed');
const record={started_at:new Date().toISOString(),base,result:'RUNNING',checks:[],requests:[],page_errors:[],screenshots:[]};
function check(name,passed,evidence){record.checks.push({name,passed:!!passed,evidence});assert(passed,name);}
let browser,page;
async function idle(){await page.waitForFunction(()=>document.body.classList.contains('shared-mode')&&!document.getElementById('refresh-all').disabled&&document.getElementById('library-status').textContent.startsWith('已更新'),{},{timeout:45000});}
async function shot(name){const target=path.join(dir,name+'.png');await page.screenshot({path:target,fullPage:true});record.screenshots.push(target);}
(async()=>{
  browser=await playwright.chromium.launch({channel:process.env.RT_BROWSER||'msedge',headless:true,...(process.env.RT_BROWSER_PROXY?{proxy:{server:process.env.RT_BROWSER_PROXY}}:{})});
  const context=await browser.newContext({viewport:{width:1440,height:1050}});page=await context.newPage();page.setDefaultTimeout(45000);
  page.on('pageerror',e=>record.page_errors.push(e.message));
  // Exclude query strings and cookies from the audit to avoid retaining secrets.
  page.on('request',req=>{if(req.url().startsWith(base+'/api/'))record.requests.push({method:req.method(),path:new URL(req.url()).pathname});});
  await page.goto(base+'/?q=GIM%20AI#workbench',{waitUntil:'domcontentloaded'});
  check('Anonymous viewer is sent to login',new URL(page.url()).pathname==='/login');
  await page.locator('#username').fill(username);await page.locator('#password').fill(password);await page.locator('form button[type=submit]').click();await idle();
  check('Authenticated shared library forces safe view',new URL(page.url()).hash==='#library'&&await page.locator('#view-library').isVisible()&&!await page.locator('#view-workbench').isVisible());
  check('Management navigation hidden',!await page.locator('[data-view=workbench]').isVisible()&&!await page.locator('[data-view=sources]').isVisible());
  check('Three real GIM papers discoverable',await page.locator('.artifact-source').evaluateAll(nodes=>['2511.18850','2607.08332','2607.03935'].every(id=>nodes.some(n=>n.href.includes(id)))));
  const access=await page.evaluate(()=>fetch('/api/access').then(r=>r.json()));check('Shared read-only API identity',access.mode==='shared'&&access.read_only===true&&access.authenticated===true);
  const cogCard=page.locator('.artifact-card').filter({has:page.locator('a.artifact-source[href*="2511.18850"]')});await cogCard.locator('button').click();await page.locator('#artifact-dialog[open] #artifact-dialog-title').waitFor();
  check('Existing research detail opens in shared mode',(await page.locator('#artifact-detail').innerText()).includes('日期依据'));
  await page.locator('.detail-open-acquired').click();await page.locator('#artifact-dialog[open] #artifact-dialog-title').waitFor();
  await page.locator('.evidence-details').first().locator(':scope>summary').click();await page.locator('.evidence-details[open] blockquote').first().waitFor();
  check('Real CogAlpha fulltext and evidence available',(await page.locator('#artifact-detail').innerText()).includes('已取得的原文章节')&&await page.locator('.evidence-details[open] blockquote').first().innerText().then(t=>t.length>15));
  await page.locator('#close-artifact').click();await page.reload({waitUntil:'domcontentloaded'});await idle();
  check('Browser refresh retains authenticated shared search',await page.locator('#library-query').inputValue()==='GIM AI'&&await page.locator('#view-library').isVisible());await shot('authenticated-shared-library');
  await page.evaluate(()=>{location.hash='#workbench';});await idle();check('Direct management hash cannot activate management',new URL(page.url()).hash==='#library'&&!await page.locator('#view-workbench').isVisible());
  const before=record.requests.filter(r=>r.path==='/api/research-results').length;
  const tick=await page.waitForResponse(r=>new URL(r.url()).pathname==='/api/research-results'&&r.status()===200,{timeout:40000});await tick.finished();await idle();
  check('Shared library reads live backend again automatically',record.requests.filter(r=>r.path==='/api/research-results').length>before);
  await page.setViewportSize({width:390,height:844});const dims=await page.evaluate(()=>({width:document.documentElement.scrollWidth,viewport:innerWidth}));check('Mobile shared view fits',dims.width<=dims.viewport+1,dims);await shot('mobile-shared-library');
  check('Shared UI performs no management API reads',!record.requests.some(r=>/^\/api\/(?:overview|jobs|sources|pipeline|history|coverage|database-summary)/.test(r.path)),record.requests);
  check('Shared UI performs no API writes',record.requests.every(r=>r.method==='GET'));check('No JavaScript errors',record.page_errors.length===0,record.page_errors);
  await page.locator('#shared-logout button').click();await page.waitForURL('**/login**');
  const afterLogout=await page.evaluate(()=>fetch('/api/access').then(r=>r.status));check('Native form logout invalidates session',afterLogout===401);
  record.result='PASS';
})().catch(e=>{record.result='FAIL';record.error=String(e.stack||e).split(password).join('[REDACTED]');console.error(record.error);process.exitCode=1;}).finally(async()=>{record.finished_at=new Date().toISOString();fs.writeFileSync(path.join(dir,'result.json'),JSON.stringify(record,null,2));console.log(JSON.stringify({result:record.result,checks:record.checks.length,receipt:path.join(dir,'result.json'),error:record.error}));await browser?.close();});

const fs=require('fs'),path=require('path'),os=require('os'),assert=require('assert');
let p;try{p=require('playwright');}catch{p=require(path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));}
const root='D:/YanXu/investment-agent/research-technology',base='http://127.0.0.1:18790';
const dir=path.join(root,'data/acceptance','search-ui-final-followup-'+new Date().toISOString().replace(/[:.]/g,'-'));fs.mkdirSync(dir,{recursive:true});
const out={started_at:new Date().toISOString(),result:'RUNNING',checks:[],mutations:[],errors:[]};let b;
function check(name,ok,evidence){out.checks.push({name,passed:!!ok,evidence});assert(ok,name);}
(async()=>{b=await p.chromium.launch({channel:'msedge',headless:true});const page=await b.newPage({viewport:{width:390,height:844}});page.setDefaultTimeout(30000);
page.on('pageerror',e=>out.errors.push(e.message));page.on('request',r=>{if(r.url().startsWith(base+'/api/')&&r.method()!=='GET')out.mutations.push(new URL(r.url()).pathname);});
await page.goto(base+'/?q=GIM%20AI&scope=custom&from=2025-01-01&to=2026-11-02&stage=analyzed#library',{waitUntil:'domcontentloaded'});
await page.waitForFunction(()=>document.getElementById('library-status').textContent.startsWith('已更新')&&!document.getElementById('refresh-all').disabled);
const footer=await page.locator('#data-as-of').innerText();check('Direct library link updates footer from actual response',footer.startsWith('数据截至 ')&&!footer.includes('等待'),footer);
const sizes=await page.evaluate(()=>({width:document.documentElement.scrollWidth,viewport:innerWidth}));check('Mobile custom date filters fit',sizes.width<=sizes.viewport+1,sizes);
await page.screenshot({path:path.join(dir,'mobile-custom-date-filters.png'),fullPage:true});
await page.locator('#library-stage').selectOption('all');await page.waitForFunction(()=>document.getElementById('library-status').textContent.startsWith('已更新')&&!document.getElementById('refresh-all').disabled);
check('GIM AI retains four evidenced research results',await page.locator('.artifact-card').count()===4);
const haseResponse=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/research-results'&&new URL(r.url()).searchParams.get('q')==='HASE');
await page.locator('#library-query').fill('HASE');await page.locator('#library-search').evaluate(form=>form.requestSubmit());const response=await haseResponse,data=await response.json();
await page.waitForFunction(()=>document.getElementById('library-status').textContent.startsWith('已更新')&&!document.getElementById('refresh-all').disabled);
const titles=await page.locator('.artifact-title').allTextContents(),first=await page.locator('.artifact-source').first().getAttribute('href');
check('Latest HASE query succeeds and ranks real GIM HASE first',response.status()===200&&data.total>0&&first.includes('2607.03935'),{status:response.status(),total:data.total,first,first_titles:titles.slice(0,5),timing:await page.locator('#library-status').innerText()});
const falseTitles=data.items.filter(a=>/phase/i.test(a.title)&&!/\bHASE\b/i.test(a.title)&&(a.search_match_channels||[]).some(c=>['current_title','normalized_title'].includes(c)));
check('HASE title matching excludes phase-only substring matches',falseTitles.length===0,{false_match_count:falseTitles.length});
await page.getByRole('button',{name:'来源与运行',exact:false}).click();await page.locator('.source-row').first().waitFor();
const owned=await page.locator('.source-row').count();check('Original source center remains available',owned>0,{owned});
await page.locator('#source-owned').uncheck();const all=await page.locator('.source-row').count();check('Original owned-source filter works',all>=owned,{owned,all});
const name=await page.locator('.source-title>span').first().innerText();await page.locator('#source-search').fill(name);check('Original source-name search works',await page.locator('.source-row').count()>=1&&await page.locator('.source-row').count()<=all);
check('No UI errors or mutations',!out.errors.length&&!out.mutations.length,{errors:out.errors,mutations:out.mutations});
out.source_sha256=Object.fromEntries(['web/app.js','web/index.html','web/style.css'].map(n=>[n,require('crypto').createHash('sha256').update(fs.readFileSync(path.join(root,n))).digest('hex')]));out.result='PASS';
})().catch(e=>{out.result='FAIL';out.error=e.stack;process.exitCode=1;}).finally(async()=>{out.finished_at=new Date().toISOString();const receipt=path.join(dir,'result.json');fs.writeFileSync(receipt,JSON.stringify(out,null,2));console.log(JSON.stringify({result:out.result,checks:out.checks.length,receipt,error:out.error}));await b?.close();});

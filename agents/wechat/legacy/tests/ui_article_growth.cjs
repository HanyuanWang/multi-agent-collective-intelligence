// Actual local service, no mocks and no write requests.
const fs=require('fs'),path=require('path'),os=require('os');
let pw;try{pw=require('../../investment-os/frontend/node_modules/playwright')}catch{pw=require(path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'))}
const out=path.resolve(process.argv[2] || path.join(__dirname,'../acceptance/article-growth-ui'));
const base='http://127.0.0.1:18780';
(async()=>{
  fs.mkdirSync(out,{recursive:true});
  const browser=await pw.chromium.launch({channel:'msedge',headless:true});
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[],writes=[];let overview=null;
  page.on('pageerror',e=>errors.push(e.message));
  page.on('request',r=>{if(r.url().startsWith(base+'/api/') && r.method()!=='GET')writes.push(r.url())});
  page.on('response',async r=>{if(r.url()===base+'/api/overview' && r.ok())overview=await r.json()});
  try{
    await page.goto(base+'/#overview',{waitUntil:'networkidle',timeout:60000});
    await page.getByRole('heading',{name:'2025 年逐月采集结果',exact:true}).waitFor({timeout:30000});
    if(!overview?.acquisition?.ready)throw Error('No real acquisition metrics were loaded');
    const a=overview.acquisition,m=a.metrics;
    const checks=[['全部已知文章 / 链接',m.discovered_articles],['已获取完整文字',m.full_text_available],
      ['已保存微信原文链接',m.original_wechat_links_saved],['正文涉及公众号',m.live_wechat_accounts_with_text],
      ['公众号整篇核验 L1',a.levels.L1],['已核实 AI 企业',m.verified_ai_companies],['已核实融资事件',m.fully_verified_funding_events],
      ['待补正文线索',m.body_gaps],['失败 / 阻塞任务',m.failed_or_blocked_tasks]];
    for(const [label,value] of checks){
      const actual=await page.locator('.stat').filter({has:page.locator('.stat-label').filter({hasText:label})}).locator('.stat-value').innerText();
      if(actual!==Number(value || 0).toLocaleString('zh-CN'))throw Error(label+' differs from the captured real API snapshot');
    }
    if(m.full_text_available>m.discovered_articles)throw Error('Invalid fulltext denominator');
    if(m.known_date_in_window+m.publication_date_unknown_or_conflicting+m.outside_window!==m.discovered_articles)throw Error('Publication date ledger does not balance');
    const years={};for(const year of ['2025','2026']){
      const rows=await page.locator('.panel').filter({has:page.getByRole('heading',{name:year+' 年逐月采集结果',exact:true})}).locator('tbody tr').count();
      const expected=a.months.filter(r=>r.month.startsWith(year)).length;
      if(rows!==expected)throw Error('Missing actual months in '+year);years[year]=rows;
    }
    await page.screenshot({path:path.join(out,'article-growth-overview.png'),fullPage:true});
    const desktopOverflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth);
    await page.setViewportSize({width:390,height:844});await page.screenshot({path:path.join(out,'article-growth-mobile.png'),fullPage:true});
    const mobileOverflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth);
    if(errors.length || writes.length || desktopOverflow || mobileOverflow)throw Error(JSON.stringify({errors,writes,desktopOverflow,mobileOverflow}));
    const report={observed_at:new Date().toISOString(),read_only:true,pass:true,errors,writes,desktopOverflow,mobileOverflow,years,
      captured_overview:overview,definitions:a.definitions};
    fs.writeFileSync(path.join(out,'article-growth-ui.json'),JSON.stringify(report,null,2));
    console.log(JSON.stringify({pass:true,output:out,metrics:m,years}));
  }catch(error){
    fs.writeFileSync(path.join(out,'article-growth-ui-failure.json'),JSON.stringify({error:String(error),url:page.url(),errors,writes,body:await page.locator('body').innerText()},null,2));
    await page.screenshot({path:path.join(out,'article-growth-error.png'),fullPage:true});throw error;
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});

// Read-only UI verification against the real service. No synthetic data or POST.
const fs=require('fs'),path=require('path'),os=require('os');
let pw;try{pw=require('../../investment-os/frontend/node_modules/playwright')}catch{pw=require(path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'))}
const out=path.resolve(process.argv[2] || path.join(__dirname,'../acceptance/quality-center-ui'));
const base='http://127.0.0.1:18780';
(async()=>{
  fs.mkdirSync(out,{recursive:true});
  const browser=await pw.chromium.launch({channel:'msedge',headless:true});
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[],mutations=[],results=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('request',r=>{if(r.url().startsWith(base+'/api/') && r.method()!=='GET')mutations.push(r.url());});
  try{
    for(const [route,heading] of [
      ['#quality/overview','数据质量与核验中心'],['#quality/entities','数据质量与核验中心'],
      ['#quality/funding','数据质量与核验中心'],['#quality/accounts','数据质量与核验中心'],
      ['#quality/months','数据质量与核验中心'],['#quality/corrections','数据质量与核验中心'],
      ['#quality/reviews','数据质量与核验中心'],['#quality/runs','数据质量与核验中心'],
      ['#companies','初创企业投资情报'],['#sources','公众号与来源库']
    ]){
      await page.goto(base+'/'+route,{waitUntil:'networkidle',timeout:60000});
      await page.getByRole('heading',{name:heading,exact:true}).waitFor({timeout:30000});
      if(await page.locator('.notice.error').count())throw Error('Real API failed on '+route+': '+await page.locator('.notice.error').innerText());
      results.push({route,main_heading:heading,table_rows:await page.locator('tbody tr').count(),
        horizontal_overflow:await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)});
      if(route==='#quality/funding'){
        await page.getByText('默认只展示全部所需字段通过证据核验的融资事件。',{exact:false}).waitFor();
      }
      if(route==='#quality/entities'){
        const detail=page.getByRole('link',{name:'字段、原文与修订 →'}).first();
        if(await detail.count()){
          await detail.click();await page.getByRole('heading',{name:'字段级核验',exact:true}).waitFor();
          results.push({route:'entity_detail',detail_loaded:true});
        }
      }
      if(route==='#quality/overview')await page.screenshot({path:path.join(out,'quality-overview.png'),fullPage:true});
      if(route==='#quality/months')await page.screenshot({path:path.join(out,'quality-months.png'),fullPage:true});
      if(route==='#sources' && await page.getByRole('button',{name:'监控中',exact:true}).count())throw Error('Configuration still mislabelled as monitoring execution');
    }
    const check=await page.request.get(base+'/api/quality/entities?q=OpenAI&limit=100');
    if(!check.ok())throw Error('Cannot read real OpenAI quality assessment');
    const openai=(await check.json()).items.find(r=>r.raw_name==='OpenAI');
    if(openai){
      if(String(openai.website || '').includes('smapply.org'))throw Error('Retracted application portal still displayed as corporate website');
      for(const c of openai.claims || [])for(const e of c.evidence || []){
        if(e.validity_status!=='ACTIVE' || e.validated_by!==c.current_decision?.agent_version)throw Error('Historical assertion mixed into current evidence');
      }
      await page.goto(base+'/#quality/entity/'+encodeURIComponent(openai.id),{waitUntil:'networkidle',timeout:60000});
      await page.getByRole('heading',{name:'字段级核验',exact:true}).waitFor();
      const history=page.locator('summary').filter({hasText:/条历史证据/}).first();
      if(await history.count())await history.click();
      await page.screenshot({path:path.join(out,'quality-openai-evidence.png'),fullPage:true});
      results.push({route:'openai_evidence_policy',corporate_website:openai.website,
        current_identity_status:openai.identity_status,current_evidence_policy_matches:true,
        historical_assertions:(openai.claims || []).reduce((n,c)=>n+(c.historical_evidence || []).length,0)});
    }
    await page.goto(base+'/#overview',{waitUntil:'networkidle',timeout:60000});
    await page.getByRole('heading',{name:'已核实融资事件',exact:true}).waitFor();
    await page.getByRole('heading',{name:'原始融资候选 · 待独立核验',exact:true}).waitFor();
    if(errors.length || mutations.length)throw Error(JSON.stringify({errors,mutations}));
    const report={observed_at:new Date().toISOString(),base,read_only:true,errors,mutations,routes:results,pass:true};
    fs.writeFileSync(path.join(out,'ui-smoke.json'),JSON.stringify(report,null,2));
    console.log(JSON.stringify({pass:true,routes:results.length,errors:0,mutations:0,output:out}));
  }catch(error){
    fs.writeFileSync(path.join(out,'ui-smoke-failure.json'),JSON.stringify({error:String(error),url:page.url(),errors,mutations,routes:results,body:await page.locator('body').innerText()},null,2));
    await page.screenshot({path:path.join(out,'quality-error.png'),fullPage:true});
    throw error;
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});

const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../web/preanalysis.js'),'utf8');
class Element {
  constructor(tag,cls='',text=''){this.tag=tag;this.className=cls;this.textContent=text;this.children=[];this.listeners={};this.attributes={};this.value='';this.style={removeProperty(){}};this.classList={contains(){return false;},add(){}};}
  append(...items){for(const item of items){this.children.push(item);item.parent=this;}}
  addEventListener(name,callback){this.listeners[name]=callback;}
  setAttribute(name,value){this.attributes[name]=value;}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(item=>item!==this);}
  showModal(){this.open=true;}
}
const ids=Object.fromEntries(['preanalysis-open','artifact-detail','artifact-dialog'].map(id=>[id,new Element(id)]));
const urls=[],head=new Element('head'),body=new Element('body');
function all(root){return [root,...root.children.flatMap(all)];}
function find(predicate){const value=all(ids['artifact-detail']).find(predicate);assert(value,'Expected rendered control');return value;}
function text(root){return all(root).map(node=>node.textContent).join('\n');}
const tick=async()=>{for(let n=0;n<8;n++)await Promise.resolve();};
const batchRows=[{id:'new8',label:'IF 8–10 初读',selectable:true,total:80,records:80},{id:'old10',label:'IF≥10及AI顶会',selectable:true,total:35120,records:35120},{id:'draft',label:'历史未验收批次',selectable:false}];
const context={
  document:{getElementById:id=>ids[id],head,body},location:{hostname:'127.0.0.1'},state:{readOnly:false},MutationObserver:class{observe(){}},URLSearchParams,
  el:(tag,cls,text)=>new Element(tag,cls,text),clear:root=>{root.children=[];return root;},
  section:title=>new Element('section','',title),pair:(key,value)=>new Element('p','',key+' '+value),
  safeLink:(url,title)=>new Element('a','',title),badge:label=>new Element('span','',label),date:value=>value,
  evidenceDetails:()=>new Element('details'),
  api:async url=>{
    urls.push(url);
    if(url==='/api/preanalysis/batches')return {items:batchRows};
    const params=new URL(url,'http://localhost').searchParams,batch=params.get('batch_id');
    assert(['new8','old10'].includes(batch),'Every record request must fix an explicit selectable batch');
    return {batch_id:batch,items:[{candidate_id:'c-'+batch,title:'Paper '+batch,eligibility:{status:'confirmed',lane:batch==='new8'?'journal_if_8_to_10':'confirmed_conference'}}],has_more:params.get('offset')==='0',batch_status:{total:batch==='new8'?80:35120,records:batch==='new8'?80:35120,pending:0,batch:{id:batch,scope:batch==='new8'?{target_start:'2024-11-03',target_end:'2026-11-02',jif_min:8,jif_max:10,jif_max_exclusive:true,include_conferences:false}:{}},qualification_counts:[]}};
  },
  loadResearchDetail:async(url,message,render)=>{urls.push(url);render({candidate_id:'c-old10',items:[{title:'Paper old10',eligibility:{},analysis:{}}]});},
};
(async()=>{
  vm.runInNewContext(script,context);
  await ids['preanalysis-open'].listeners.click();await tick();
  let batches=find(node=>node.attributes['aria-label']==='初读批次');
  assert.equal(batches.children.length,2);assert(!text(batches).includes('历史未验收'));
  assert(text(ids['artifact-detail']).includes('8 ≤ JIF < 10'));
  assert(text(ids['artifact-detail']).includes('不含会议补选'));
  batches.value='old10';batches.listeners.change();await tick();
  assert(urls.at(-1).includes('batch_id=old10'));
  const search=find(node=>node.tag==='input');search.value='reasoning';
  find(node=>node.tag==='form').listeners.submit({preventDefault(){}});await tick();
  assert(urls.at(-1).includes('batch_id=old10'));assert(urls.at(-1).includes('q=reasoning'));
  find(node=>node.textContent==='下一页').listeners.click();await tick();
  assert(urls.at(-1).includes('batch_id=old10'));assert(urls.at(-1).includes('offset=50'));
  find(node=>node.textContent==='查看初读原句与证据 ↗').listeners.click();await tick();
  assert(urls.at(-1).includes('/candidates/c-old10?batch_id=old10'));
  find(node=>node.textContent==='← 返回本批列表').listeners.click();await tick();
  assert(urls.at(-1).includes('batch_id=old10'));assert(urls.at(-1).includes('q=reasoning'));assert(urls.at(-1).includes('offset=50'));
  await ids['preanalysis-open'].listeners.click();await tick();
  assert(urls.at(-1).includes('batch_id=old10'),'Reopening must preserve the selected historical cohort');
  batches=find(node=>node.attributes['aria-label']==='初读批次');batches.value='new8';batches.listeners.change();await tick();
  assert(urls.at(-1).includes('batch_id=new8'));assert(!urls.at(-1).includes('q='));assert(urls.at(-1).includes('offset=0'));
  console.log('UI batch switching, draft exclusion, interval, search, pagination, detail and reopen checks passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});

const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../web/preanalysis.js'),'utf8');
const start=script.indexOf('  function eligibilitySection('),end=script.indexOf('  function selectControl(',start);
assert(start>=0&&end>start);
const declarations=['laneLabels','qualificationLabels'].map(name=>script.match(new RegExp('  const '+name+' = [^\\n]+'))[0]).join('\n');
function node(tag,text=''){return {tag,text,children:[],append(...children){this.children.push(...children);}};}
function render(sample,exclusive=false){
 const context={sample,view:{status:{batch:{scope:{jif_max_exclusive:exclusive}}}},el:(tag,cls,text)=>node(tag,text),section:title=>node('section',title),pair:(title,value)=>node('p',title+' '+value),safeLink:(url,title)=>({...node('a',title),url})};
 const laneStart=script.indexOf('  function laneLabel('),laneEnd=script.indexOf('\n',laneStart);
 const result=vm.runInNewContext(declarations+'\n'+script.slice(laneStart,laneEnd)+'\n'+script.slice(start,end)+'\neligibilitySection(sample)',context);
 const all=[];function walk(n){all.push(n);for(const child of n.children||[])walk(child);}walk(result);
 return {text:all.map(n=>n.text||'').join('\n'),urls:all.filter(n=>n.url).map(n=>n.url)};
}
const journal=render({eligibility:{status:'confirmed',lane:'journal_if_ge_10',doi_verification:{doi:'10.1109/example',title_similarity:1,expected_journals:[{journal:'IEEE Transactions on Affective Computing',issn_match:true,jif:11.3,metric_year:2025,jif_source_url:'https://open.ieee.org/metrics.pdf'}],doi_evidence:{source_url:'https://api.crossref.org/works/10.1109/example'}}}});
for(const text of ['入选依据','IEEE Transactions on Affective Computing','11.3','2025 年度','论文 DOI'])assert(journal.text.includes(text),text);
assert(journal.urls.includes('https://open.ieee.org/metrics.pdf'));
assert(journal.urls.includes('https://api.crossref.org/works/10.1109/example'));
assert(!journal.text.includes('title_similarity'));
const conference=render({eligibility:{status:'confirmed',lane:'confirmed_conference',publication_assessment:{conference_names:['ICML'],source_url:'https://proceedings.mlr.press/v267/paper.html',evidence_text:'Proceedings of the 42nd International Conference on Machine Learning'}}});
assert(conference.text.includes('International Conference on Machine Learning'));
assert(conference.text.includes('会议不使用期刊 JIF'));
assert(conference.urls.includes('https://proceedings.mlr.press/v267/paper.html'));
for(const lane of ['author_reported_journal','author_reported_conference','journal_metric_pending']){
 const pending=render({canonical_url:'https://arxiv.org/abs/2504.17279',eligibility:{status:'qualification_pending',lane,publication_assessment:{evidence_text:'accepted at ICRA 2025',source_url:'https://arxiv.org/abs/2504.17279'},source_evidence:{journal_reference:'Nature Computational Science 2025',comments:'published in Nature Computational Science',source_url:'https://oaipmh.arxiv.org/oai'}}});
 assert(pending.text.includes('尚不能计入本批已确认'));
 assert(!pending.text.includes('JIF ≥ 10'));
 assert(pending.text.includes('Nature Computational Science 2025'));
 assert(pending.text.includes('accepted at ICRA 2025'));
 assert(pending.urls.includes('https://arxiv.org/abs/2504.17279'));
 assert(!pending.text.includes(lane));
}
for(const [value,included] of [[7.9,false],[8,true],[9.7,true],[10,true],[10.1,false]]){
 const sample={eligibility:{status:'confirmed',lane:'journal_if_8_to_10',doi_verification:{expected_journals:[{journal:'Boundary journal',issn_match:true,jif:value,metric_year:2025,jif_source_url:'https://example.org/metrics'}]}}};
 const item=render(sample);
 assert.equal(item.text.includes('Boundary journal'),included,'Inclusive range at '+value);
 if(value===10)assert(!render(sample,true).text.includes('Boundary journal'),'Exclusive max must exclude 10');
}
console.log('Eligibility source, pending wording, and 8/10 inclusive/exclusive boundary display checks passed.');

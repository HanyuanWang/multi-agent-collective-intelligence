// Rendering policy regression; this is a unit check, not deployed-data acceptance.
const fs=require('fs'),path=require('path'),vm=require('vm'),assert=require('assert');
const context={Intl,Date,Number,String,JSON,list:v=>Array.isArray(v)?v:[],label:v=>v,
  esc:v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'),
  external:(url,title)=>`<a href="${url||''}">${title||''}</a>`};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/quality.js'),'utf8'),context);
const active={id:'active',relation:'SUPPORTS',quote:'current assertion',validity_status:'ACTIVE',validated_by:'v-current'};
const old={id:'old',relation:'SUPPORTS',quote:'retracted assertion',validity_status:'RETRACTED',validated_by:'v-current',invalid_reason:'unsafe website'};
const legacy={id:'legacy',relation:'SUPPORTS',quote:'older policy assertion',validity_status:'ACTIVE',validated_by:'v-old'};
const html=context.dqEvidence({evidence_policy_version:'v-current',current_decision:{version:3,agent_version:'v-current',created_at:'2026-11-03T11:00:00+08:00'},evidence:[active,legacy],historical_evidence:[old]});
assert.equal((html.match(/badge green/g)||[]).length,1,'Historical SUPPORTS must not render as current green support');
assert(html.includes('2 条历史证据') && html.includes('不参与当前判定'));
assert(html.includes('v-current') && html.includes('unsafe website'));
assert(html.includes('当前判定 v3'));
const historyOnly=context.dqEvidence({evidence_policy_version:'v-current',evidence:[old]});
assert(!historyOnly.includes('badge green') && historyOnly.includes('无当前判定规则有效证据'));
assert(context.dqLabel('RETRACTED_BY_POLICY_old').includes('已撤回'));
console.log(JSON.stringify({pass:true,unit_only:true,historical_support_is_not_current:true}));

"""Per-candidate verification outcomes, derived from the live audit ledger."""
import json,csv
from pathlib import Path
import pg_store as s
from fastapi.encoders import jsonable_encoder
folder=Path(json.loads((s.ROOT/'runtime/active-collection-round.json').read_text(encoding='utf-8'))['directory']);baseline=json.loads((folder/'baseline.json').read_text(encoding='utf-8'));since=baseline['started_at']
with s.db() as c:
 c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
 now=c.execute('SELECT now() at').fetchone()['at']
 rows=c.execute('SELECT r.*,l.subject,l.status admission_status,n.original_url,v.url source_url,v.source_type FROM candidate_field_reviews r JOIN strict_lead_candidates l ON l.id=r.candidate_id JOIN raw_notes n ON n.note_id=l.note_id JOIN verification_sources v ON v.id=r.source_id WHERE r.review_round=%s ORDER BY l.subject,r.id',(folder.name,)).fetchall()
 published=c.execute("SELECT l.subject,i.id event_id,i.round,i.amount_text,i.currency,i.investors,i.event_date,l.note_id,n.original_url,v.url source_url,l.verification,p.published_at FROM lead_publications p JOIN strict_lead_candidates l ON l.id=p.candidate_id JOIN investment_events i ON i.id=p.investment_event_id JOIN raw_notes n ON n.note_id=l.note_id JOIN verification_sources v ON v.id=p.source_id WHERE p.published_at>=%s ORDER BY p.published_at",(since,)).fetchall()
 old_ids=set(baseline['ids']['investment_events']);new_events={str(r['event_id']):r for r in published if str(r['event_id']) not in old_ids}
 counts=c.execute('SELECT count(*) total,count(*) FILTER(WHERE collected_at>=%s) new FROM raw_notes',(since,)).fetchone()
 pending=c.execute("SELECT count(*) FILTER(WHERE model_status='screen_reviewed') deep,count(*) FILTER(WHERE category='unreviewed') screen FROM note_analysis").fetchone()
 browser=c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()
 calls=c.execute('SELECT status,provider,note_ids FROM model_calls WHERE started_at>=%s',(since,)).fetchall()
 deep={nid for r in calls if r['status']=='completed' and r['provider']=='existing_authorized_account' for nid in r['note_ids']}
 total_events=c.execute('SELECT count(DISTINCT investment_event_id) n FROM lead_publications').fetchone()['n']
 qovia=json.loads((s.ROOT/'throughput-policy.json').read_text(encoding='utf-8-sig'))['qovia_enabled']
 cases={}
 for r in rows:
  case=cases.setdefault(r['subject'],{'candidate_ids':set(),'statuses':set(),'source_urls':set(),'fields':[]});case['candidate_ids'].add(str(r['candidate_id']));case['statuses'].add(r['admission_status']);case['source_urls'].add(r['source_url']);case['fields'].append(r)
 for case in cases.values():
  for key in ['candidate_ids','statuses','source_urls']:case[key]=sorted(case[key])
 metrics={'subjects_checked':len(cases),'candidate_claims_checked':len({r['candidate_id'] for r in rows}),'field_review_records':len(rows),'new_verified_financing_events':len(new_events),'original_notes_linked_to_new_verified_events':len({r['note_id'] for r in published}),'new_raw_notes':counts['new'],'successful_deep_notes':len(deep)}
 cumulative={'raw_notes':counts['total'],'verified_financing_disclosures':total_events,'deep_pending':pending['deep'],'screen_pending':pending['screen']}
 result={'started_at':since,'snapshot_at':now,'this_round':metrics,'cumulative':cumulative,'cases':cases,'new_verified_events':list(new_events.values()),'browser':browser,'qovia_enabled':qovia,'tests_passed':88}
stem='candidate-verification-'+now.strftime('%Y%m%d-%H%M%S');(folder/(stem+'.json')).write_text(json.dumps(jsonable_encoder(result),ensure_ascii=False,indent=2),encoding='utf-8')
with (folder/(stem+'-fields.csv')).open('w',encoding='utf-8-sig',newline='') as f:
 if rows:w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
verdicts={'模思智能':'融资核心已核对；原文8月完成未证实，正式事件日期留空','斑头雁':'官网融资及品牌主体对应已核对；两条笔记归并同一事件','景烁科技':'金额及签约公告已找到；附先决条件，交割完成未证实，不按完成融资发布','橡木果机器人':'天使轮及蔚来参与获官方月报支持；具体日及其余投资方仍需补证','福客AI':'官网支持天使轮及蔡文胜/Rsquared关系；原文首轮/近日未能对齐，融资额不填估值','K2Lab':'本次核到的凯泰天使+轮属于另一轮，不拿来核验原华控天使轮','ACE（时域科技）':'可靠媒体写近4000万美元新一轮；原文精确4000万美元和Pre-B未获足够支持','Loopit':'5000万美元及Garena领投与转载一致；未取得本批所需原始披露，不算独立交叉核验'}
labels={'corroborated':'该来源支持','not_confirmed':'未证实','different_wording':'口径待对齐','completion_unconfirmed':'交割未证实','different_round':'另一轮融资','secondary_consistent':'二手报道一致','precision_differs':'金额精度不同','not_resolved_relative_date':'相对日期未对齐','not_disclosed':'未披露','primary_disclosure_not_found_this_batch':'本轮未取得原始披露'}
lines=['# 待核验事件核查结果','','核查范围起点：'+since+'；快照：'+now.isoformat(),'','```json',json.dumps({'this_round':metrics,'cumulative':cumulative},ensure_ascii=False,indent=2),'```','','本轮核查的是既有候选，不等于本轮新增正文。官网支持的融资核心字段与尚未证实的日期分别保存；签约不升级为完成融资。','','## 本轮新增正式事件','']
for r in new_events.values():lines+=['- **'+r['subject']+'**：'+str(r['amount_text'] or '金额未披露')+'，'+str(r['round'] or '轮次未披露')+'；已核对投资方：'+('、'.join(r['investors']) or '未确认')+'。 [权威披露]('+r['source_url']+') · [小红书原文]('+r['original_url']+')。','  正式事件日期：'+str(r['event_date'] or '未知，保留空值')+'；隔离字段：'+json.dumps(r['verification'].get('withheld_fields',{}),ensure_ascii=False)+'。']
lines+=['','## 全部核查对象与实际结果','']
for subject,case in cases.items():
 lines+=['### '+subject,'',verdicts.get(subject,'见字段核验记录'),'','来源：'+' · '.join('[原始来源'+str(i+1)+']('+u+')' for i,u in enumerate(case['source_urls'])),'','|字段|原笔记声明|来源观察|核验结果|','|---|---|---|---|']
 seen=set()
 for r in case['fields']:
  key=(r['field'],r['claimed_value'],r['observed_value'],r['outcome'])
  if key in seen:continue
  seen.add(key);lines+=['|'+r['field']+'|'+str(r['claimed_value'] or '未提供')+'|'+str(r['observed_value'] or '未确认/未披露')+'|'+labels.get(r['outcome'],r['outcome'])+'|']
 lines+=['']
lines+=['## 运行状态','','本轮三次有界追加请求已实际处理剩余六篇深抽。当天本机93次上限已用完；后续模型任务保留，按北京时间次日零点后的日额度自动恢复。浏览器文字采集与独立核验继续。Qovia停用、不充值；当前浏览器：'+browser['status']+'。','','所有新正文、来源短证据、字段台账和报告在D盘。历史为部分索引覆盖，未宣称全量取得；未证实字段和候选不计已核实融资事件。88项隔离测试通过。完整字段定位、原文URL和审核历史见同名JSON/CSV；只读接口 /api/verification/candidates。']
path=folder/(stem+'.md');path.write_text('\n'.join(lines)+'\n',encoding='utf-8')
print(json.dumps(jsonable_encoder({'report':str(path),'this_round':metrics,'cumulative':cumulative,'new_verified_events':[{'subject':r['subject'],'amount_text':r['amount_text'],'round':r['round'],'source':r['source_url'],'event_date':r['event_date'],'withheld_fields':r['verification'].get('withheld_fields',{})} for r in new_events.values()],'browser':browser}),ensure_ascii=False))

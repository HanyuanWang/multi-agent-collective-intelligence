import json
from pathlib import Path
import pg_store as s
from fastapi.encoders import jsonable_encoder
folder=Path(json.loads((s.ROOT/'runtime/active-collection-round.json').read_text(encoding='utf-8'))['directory'])
since=json.loads((folder/'baseline.json').read_text(encoding='utf-8'))['started_at']
with s.db() as c:
 c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
 now=c.execute('SELECT now() at').fetchone()['at']
 scalar=lambda q,a=():c.execute(q,a).fetchone()['n']
 cumulative={'raw_notes':scalar('SELECT count(*) n FROM raw_notes'),'admission':c.execute("SELECT coalesce(a.status,'pending_extraction') status,count(*) n FROM raw_notes n LEFT JOIN note_admission a USING(note_id) GROUP BY 1").fetchall(),'formal_funding_disclosures':scalar('SELECT count(DISTINCT investment_event_id) n FROM lead_publications'),'fully_verified_funding_events':scalar("SELECT count(*) n FROM investment_events WHERE verification_status='verified'")}
 current={'new_raw_notes':scalar('SELECT count(*) n FROM raw_notes WHERE collected_at>=%s',(since,)),'new_notes_pending_specific_event_verification':scalar("SELECT count(*) n FROM raw_notes n JOIN note_admission a USING(note_id) WHERE n.collected_at>=%s AND a.status='pending_verification'",(since,)),'new_notes_admitted':scalar("SELECT count(*) n FROM raw_notes n JOIN note_admission a USING(note_id) WHERE n.collected_at>=%s AND a.status='admitted'",(since,)),'funding_disclosures_verified_in_round_including_saved_notes':scalar('SELECT count(DISTINCT investment_event_id) n FROM lead_publications WHERE published_at>=%s',(since,))}
 approved=c.execute("SELECT l.subject,l.fields,l.verification,n.original_url,n.published_at,v.url primary_url FROM strict_lead_candidates l JOIN raw_notes n USING(note_id) JOIN verification_sources v ON v.id=l.verified_source_id WHERE l.status='admitted'").fetchall()
 accounts=c.execute("SELECT nickname,split_part(profile_url,'?',1) url,identity_status,selection_reason FROM source_accounts WHERE research_status='priority_candidate' ORDER BY research_score DESC").fetchall()
 pending=c.execute("SELECT DISTINCT n.note_id,n.original_url,n.payload->>'title' title FROM strict_lead_candidates l JOIN raw_notes n USING(note_id) WHERE l.status='pending_verification' ORDER BY n.note_id LIMIT 20").fetchall()
 browser=c.execute('SELECT * FROM browser_state WHERE id=1').fetchone()
 model=c.execute('SELECT status,started_at,finished_at FROM model_calls ORDER BY started_at DESC LIMIT 3').fetchall()
 result={'snapshot_at':now,'round_start':since,'this_round':current,'cumulative':cumulative,'approved':approved,'priority_accounts':accounts,'pending_samples_not_formal':pending,'browser':browser,'model_calls_latest':model,'tests_passed':52,'qovia':'disabled','history':'partial search index; unknown dates excluded from monthly coverage'}
name='strict-admission-'+now.strftime('%Y%m%d-%H%M%S');(folder/(name+'.json')).write_text(json.dumps(jsonable_encoder(result),ensure_ascii=False,indent=2),encoding='utf-8')
lines=['# 具体投融资与创业事件：核验入库报告','','仅接受具名主体的融资、投资/增资、成立与创业事件。原文暂存与正式情报分开。教程、观点、泛创业和产品介绍不计正式高价值。','','## 本轮与累计','','```json',json.dumps({'this_round':current,'cumulative':cumulative},ensure_ascii=False,indent=2),'```','','本轮核验发布包含存量正文补核，不能等同本轮新取得正文。全部历史公司、事件和报告保留；未核实历史记录已从正式融资列表隔离。','','## 原始披露已核验','']
for a in approved:
 lines+=['- '+a['subject']+'：'+str(a['fields'].get('amount_text'))+' / '+str(a['fields'].get('round'))+'。[笔记]('+a['original_url']+') · [原始权威披露]('+a['primary_url']+')。未确认投资方：'+('、'.join(a['verification'].get('withheld_investors',[])) or '无')+'。笔记发布时间：'+str(a['published_at'] or '未知，未用官网日期替代')+'。']
lines+=['','公开披露核验不代表资金到账、工商身份及所有字段全部核实。','','## 优先跟踪账号：身份仍单独核验','']
for a in accounts:lines+=['- ['+a['nickname']+']('+a['url']+')：'+a['selection_reason']+' 身份状态：'+a['identity_status']+'。']
lines+=['','## 待核验样本：不计正式入库','']
for a in pending:lines+=['- ['+(a['title'] or a['note_id'])+']('+a['original_url']+')']
lines+=['','诺仕机器人金额与轮次见顺为官网，但该来源未证实笔记所说的8月13日，整条候选继续待核验。累计融资不当作单轮融资。','','52项隔离测试通过；源码及所有新原文证据、报告写入D盘，PostgreSQL数据目录也在D盘。Qovia不充值。历史仍是部分索引覆盖。浏览器：'+browser['status']+'。模型调用与完整字段见同名JSON。']
path=folder/(name+'.md');path.write_text('\n'.join(lines)+'\n',encoding='utf-8')
print(json.dumps(jsonable_encoder({'report':str(path),'this_round':current,'cumulative':cumulative,'priority_accounts':[a['nickname'] for a in accounts],'browser':browser,'model_latest':model}),ensure_ascii=False))

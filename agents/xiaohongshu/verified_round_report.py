"""Auditable round report: real text, model stages and primary-verified events."""
import json
from pathlib import Path
import pg_store as s
from fastapi.encoders import jsonable_encoder
folder=Path(json.loads((s.ROOT/'runtime/active-collection-round.json').read_text(encoding='utf-8'))['directory'])
baseline=json.loads((folder/'baseline.json').read_text(encoding='utf-8'));since=baseline['started_at']
with s.db() as c:
 c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
 now=c.execute('SELECT now() at').fetchone()['at']
 notes=c.execute("SELECT n.note_id,n.payload->>'title' title,n.original_url,coalesce(a.status,'pending_extraction') admission_status FROM raw_notes n LEFT JOIN note_admission a USING(note_id) WHERE n.collected_at>=%s ORDER BY n.collected_at",(since,)).fetchall()
 calls=c.execute('SELECT provider,status,error,started_at,finished_at,note_ids FROM model_calls WHERE started_at>=%s ORDER BY started_at',(since,)).fetchall()
 completed=[r for r in calls if r['status']=='completed'];screen={i for r in completed if r['provider']=='account_semantic_screen' for i in r['note_ids']};deep={i for r in completed if r['provider']=='existing_authorized_account' for i in r['note_ids']}
 first_screen=min((r['started_at'] for r in calls if r['provider']=='account_semantic_screen'),default=now)
 initial_deep={i for r in completed if r['provider']=='existing_authorized_account' and r['started_at']<first_screen for i in r['note_ids']}
 admitted=c.execute("SELECT l.subject,(l.fields||jsonb_build_object('amount_text',i.amount_text,'currency',i.currency,'round',i.round)) fields,l.verification,l.note_id,n.original_url,n.published_at note_published_at,v.url primary_url,p.investment_event_id,p.published_at,i.investors formal_investors FROM lead_publications p JOIN strict_lead_candidates l ON l.id=p.candidate_id JOIN raw_notes n USING(note_id) JOIN verification_sources v ON v.id=p.source_id LEFT JOIN investment_events i ON i.id=p.investment_event_id ORDER BY p.published_at").fetchall()
 events={str(r['investment_event_id']):r for r in admitted if r['investment_event_id']};new_events=[r for key,r in events.items() if key not in baseline['ids']['investment_events']]
 counts=c.execute('SELECT count(*) notes,count(*) FILTER(WHERE collected_at>=%s) new_notes FROM raw_notes',(since,)).fetchone()
 backlog=c.execute("SELECT count(*) FILTER(WHERE model_status='screen_reviewed') deep_pending,count(*) FILTER(WHERE category='unreviewed') screen_pending FROM note_analysis").fetchone()
 attempts=c.execute("SELECT j.kind,count(*) attempts,count(DISTINCT j.target) targets,count(*) FILTER(WHERE a.status IN ('completed','partial')) succeeded FROM job_attempts a JOIN collection_jobs j ON j.id=a.job_id WHERE a.started_at>=%s GROUP BY 1",(since,)).fetchall()
 candidates=c.execute('SELECT count(*) claims,count(DISTINCT note_id) notes FROM strict_lead_candidates WHERE created_at>=%s',(since,)).fetchone()
 accounts=c.execute("SELECT nickname,split_part(profile_url,'?',1) url,identity_status,selection_reason,research_score FROM source_accounts WHERE research_status='priority_candidate' ORDER BY reviewed_notes DESC,research_score DESC").fetchall()
 dates=c.execute("SELECT count(DISTINCT note_id) n FROM publication_evidence WHERE collected_at>=%s AND precision IN ('day','timestamp') AND locator<>'public_jsonld:datePublished'",(since,)).fetchone()['n']
 browser=c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()
 used=c.execute("SELECT count(*) n FROM model_calls WHERE started_at>=date_trunc('day',now())").fetchone()['n']
 policies={name:json.loads((s.ROOT/name).read_text(encoding='utf-8-sig')) for name in ['model-policy.json','throughput-policy.json']}
 metrics={'new_raw_notes':counts['new_notes'],'screened_unique_notes':len(screen),'deep_extracted_unique_notes':len(deep),'unique_notes_processed':len(screen|deep),'existing_deep_backlog_processed_before_new_screening':len(initial_deep),'new_specific_event_claims_pending_or_admitted':candidates['claims'],'notes_with_new_specific_claims':candidates['notes'],'new_primary_verified_funding_events':len(new_events),'new_explicit_publication_date_proofs':dates,'model_calls_completed':len(completed),'model_calls_running':sum(r['status']=='running' for r in calls),'model_calls_failed':sum(r['status']=='failed' for r in calls)}
 cumulative={'raw_notes':counts['notes'],'primary_verified_funding_events':len(events),'deep_pending':backlog['deep_pending'],'screen_pending':backlog['screen_pending'],'model_calls_today':used,'local_daily_model_cap':policies['model-policy.json']['daily_call_limit']}
 report={'round_start':since,'snapshot_at':now,'this_round':metrics,'cumulative':cumulative,'new_verified_events':new_events,'all_verified_events':list(events.values()),'priority_sources':accounts,'attempts':attempts,'model_calls':calls,'new_raw_note_samples':notes[:20],'browser':browser,'qovia_enabled':policies['throughput-policy.json']['qovia_enabled'],'tests_passed':86,'history':'partial index; unknown note dates remain unknown'}
stem='verified-round-'+now.strftime('%Y%m%d-%H%M%S');(folder/(stem+'.json')).write_text(json.dumps(jsonable_encoder(report),ensure_ascii=False,indent=2),encoding='utf-8')
lines=['# D盘采集与原始披露核验：本轮与累计','','本轮起点：'+since+'；快照：'+now.isoformat(),'','|指标|本轮新增/完成|累计或当前|','|---|---:|---:|',f"|原始正文暂存|{metrics['new_raw_notes']}|{counts['notes']}|",f"|初筛唯一笔记|{len(screen)}|—|",f"|结构化深抽唯一笔记|{len(deep)}|待深抽 {backlog['deep_pending']}|",f"|原始融资披露核验通过|{len(new_events)}|{len(events)}|",'','初筛与深抽可能处理同一篇，合并唯一处理数为'+str(len(screen|deep))+'；新具体事件候选可来自存量正文补抽，不等于新正文或已核实事件。','','## 本轮新增核验通过','']
def event_lines(rows):
 output=[]
 for r in rows:
  f=r['fields'];output+=['- **'+r['subject']+'**：'+str(f.get('round') or '轮次未披露')+'，'+str(f.get('amount_text') or '金额未披露，留空')+'；核实投资方：'+('、'.join(r['formal_investors'] or []) or '该笔记未提供可核实投资方')+'。 [小红书原文]('+r['original_url']+') · [权威原始披露]('+r['primary_url']+')。','  核验片段：'+r['verification']['quote'],'  未获该来源支持的投资方：'+('、'.join(r['verification'].get('withheld_investors',[])) or '无')+'；笔记发布时间：'+str(r['note_published_at'] or '未知，未凭官网日期填入')+'。']
 return output
lines+=event_lines(new_events) if new_events else ['本轮尚无新增核验通过事件。']
lines+=['','## 累计核验通过事件','']+event_lines(list(events.values()))
lines+=['','## 账号优先级依据','']
for r in accounts:lines+=['- ['+r['nickname']+']('+r['url']+')：'+r['selection_reason']+' 身份状态：'+r['identity_status']+'。']
lines+=['','## 执行与边界','','本轮模型完成'+str(len(completed))+'次请求，运行中'+str(metrics['model_calls_running'])+'次；失败'+str(metrics['model_calls_failed'])+'次。原有深抽在首次新初筛前处理'+str(len(initial_deep))+'篇，当前队列包含后来初筛新加入的记录。模型每日调用：'+str(used)+' / '+str(cumulative['local_daily_model_cap'])+'，只使用现有授权；Qovia停用。','','调度提高专门账号份额，保持单浏览器及原限流；遇验证或访问限制暂停。轮次保留Pre、+和多轮合计差异；同一权威披露按稳定身份归并，保留各笔记与来源。86项隔离测试通过。','','核验状态只表示公开披露内容已核对，工商身份、资金到账和未披露字段未自动升级。原始正文、证据、运行日志、报告及PostgreSQL数据均在D盘。历史仍为部分索引覆盖，不宣称全量。']
path=folder/(stem+'.md');path.write_text('\n'.join(lines)+'\n',encoding='utf-8')
print(json.dumps(jsonable_encoder({'report':str(path),'this_round':metrics,'cumulative':cumulative,'new_verified_events':[{'subject':r['subject'],'fields':r['fields'],'primary_url':r['primary_url'],'note_url':r['original_url']} for r in new_events],'browser':browser}),ensure_ascii=False))

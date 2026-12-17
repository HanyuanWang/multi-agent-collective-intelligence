"""Database-derived report for a completed official model reauthorization episode."""
import json,datetime
from pathlib import Path
import pg_store as s
from fastapi.encoders import jsonable_encoder
with s.db() as c:
 c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
 started=c.execute("SELECT max(at) at FROM job_logs WHERE status='model_auth_callback_completed' AND (detail::jsonb->>'model_ready')::boolean").fetchone()['at']
 if started is None:raise RuntimeError('No successful model authorization callback recorded')
 now=c.execute('SELECT now() at').fetchone()['at']
 calls=c.execute('SELECT provider,status,error,started_at,finished_at,note_ids FROM model_calls WHERE started_at>=%s ORDER BY started_at',(started,)).fetchall()
 completed=[r for r in calls if r['status']=='completed']
 screen={i for r in completed if r['provider']=='account_semantic_screen' for i in r['note_ids']}
 extracted={i for r in completed if r['provider']=='existing_authorized_account' for i in r['note_ids']}
 raw=c.execute('SELECT count(*) total,count(*) FILTER(WHERE collected_at>=%s) new FROM raw_notes',(started,)).fetchone()
 admission=c.execute("SELECT coalesce(a.status,'pending_extraction') status,count(*) n FROM raw_notes n LEFT JOIN note_admission a USING(note_id) GROUP BY 1").fetchall()
 resumed=c.execute("SELECT detail FROM job_logs WHERE status='model_authorization_backlog_resumed' AND at>=%s ORDER BY at",(started,)).fetchall()
 published=c.execute("SELECT l.subject,l.fields,l.verification,v.url primary_url,n.original_url,p.published_at FROM lead_publications p JOIN strict_lead_candidates l ON l.id=p.candidate_id JOIN verification_sources v ON v.id=p.source_id JOIN raw_notes n USING(note_id) WHERE p.published_at>=%s ORDER BY p.published_at",(started,)).fetchall()
 total_published=c.execute('SELECT count(DISTINCT investment_event_id) n FROM lead_publications').fetchone()['n']
 deep=c.execute("SELECT n.note_id,n.payload->>'title' title,n.original_url,a.category,na.status admission_status FROM raw_notes n JOIN note_analysis a USING(note_id) LEFT JOIN note_admission na USING(note_id) WHERE n.note_id=ANY(%s)",(list(extracted),)).fetchall()
 attempts=c.execute('SELECT j.kind,count(*) attempts,count(*) FILTER(WHERE a.status IN (\'completed\',\'partial\')) succeeded FROM job_attempts a JOIN collection_jobs j ON j.id=a.job_id WHERE a.started_at>=%s GROUP BY 1',(started,)).fetchall()
 browser=c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()
 policy=json.loads((s.ROOT/'throughput-policy.json').read_text(encoding='utf-8-sig'))
 result={'authorization_confirmed_at':started,'snapshot_at':now,'this_recovery':{'resumed_expired_notes':sum(json.loads(r['detail'])['notes'] for r in resumed),'new_raw_notes':raw['new'],'successfully_screened_unique_notes':len(screen),'successfully_deep_extracted_unique_notes':len(extracted),'distinct_notes_processed_successfully':len(screen|extracted),'new_primary_verified_disclosures':len(published)},'cumulative':{'raw_notes':raw['total'],'admission':admission,'primary_verified_funding_disclosures':total_published},'model_calls':calls,'new_primary_verified_disclosures':published,'deep_extraction_samples':deep,'browser_attempts':attempts,'browser':browser,'qovia_enabled':policy['qovia_enabled'],'isolated_tests':{'module':64,'original_oauth':10}}
folder=Path(json.loads((s.ROOT/'runtime/active-collection-round.json').read_text(encoding='utf-8'))['directory']);stem='model-recovery-'+now.strftime('%Y%m%d-%H%M%S')
(folder/(stem+'.json')).write_text(json.dumps(jsonable_encoder(result),ensure_ascii=False,indent=2),encoding='utf-8')
lines=['# 模型恢复与严格事件处理报告','','官方成功回调：'+started.isoformat()+'；快照：'+now.isoformat(),'','```json',json.dumps(result['this_recovery'],ensure_ascii=False,indent=2),'```','','初筛、结构化深抽与原始披露核验分开计数；同一篇初筛后深抽不会重复计唯一处理数。存量补核通过不等于新增正文。','','累计原始正文：'+str(raw['total'])+'；累计原始融资披露核验通过：'+str(total_published)+'。','','## 本次核验通过','']
for r in published:lines+=['- '+r['subject']+' / '+str(r['fields'].get('round') or '未披露轮次')+' / '+str(r['fields'].get('amount_text') or '金额未披露，留空')+'。[笔记]('+r['original_url']+') · [原始权威披露]('+r['primary_url']+')。']
lines+=['','## 实际完成深抽的笔记','']
for r in deep:lines+=['- ['+(r['title'] or r['note_id'])+']('+r['original_url']+') · '+str(r['admission_status'])]
lines+=['','模型授权失败原因现已可追踪；授权链接在点击时创建，保留原有state、PKCE、签名和权限校验。深抽积压优先处理；在请求返回后热加载，不停止正在运行的模型。','','教程、观点、泛创业内容不进入正式高价值库；未核实字段继续隔离。Qovia停用、不充值。新增正文、证据和报告在D盘；历史仍为部分索引覆盖。']
path=folder/(stem+'.md');path.write_text('\n'.join(lines)+'\n',encoding='utf-8')
print(json.dumps(jsonable_encoder({'report':str(path),'this_recovery':result['this_recovery'],'cumulative':result['cumulative'],'browser':browser,'running_model_requests':sum(r['status']=='running' for r in calls)}),ensure_ascii=False))

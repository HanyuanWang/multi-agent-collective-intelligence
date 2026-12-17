"""Immutable database-driven repair report, including source audit and 20 real note links."""
import csv,datetime,hashlib,json,sys
from pathlib import Path
root=Path(r'D:\YanXu\investment-agent\xiaohongshu-intelligence');sys.path.insert(0,str(root))
import pg_store as s
import durable_pipeline as p

def dump(path,obj):path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
def csvout(path,rows):
 if not rows:return
 with path.open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader()
  for row in rows:w.writerow({k:json.dumps(v,ensure_ascii=False,default=str) if isinstance(v,(list,dict)) else v for k,v in row.items()})

stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S');folder=root/'runtime/pipeline-repair'/('report-'+stamp);folder.mkdir(parents=True)
base=json.loads(sorted((root/'runtime/pipeline-repair').glob('baseline-*.json'))[0].read_text(encoding='utf-8'))
with s.db() as c:
 c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
 companies=c.execute('''WITH refs AS (
  SELECT company_id,note_id,quote FROM note_company_mentions
  UNION SELECT i.company_id,e.note_id,e.quote FROM investment_events i JOIN evidence_records e ON e.id=i.evidence_id
  UNION SELECT t.company_id,e.note_id,e.quote FROM technology_events t JOIN evidence_records e ON e.id=t.evidence_id
  UNION SELECT ce.company_id,e.note_id,e.quote FROM candidate_entities ce JOIN evidence_records e ON e.id=ce.evidence_id
 ) SELECT co.id,co.name,co.status,co.verified_identity_key,
  count(distinct r.note_id) source_notes,count(distinct r.note_id) FILTER(WHERE position(r.quote in n.body)>0 AND position(co.name in r.quote)>0) exact_body_source_notes,
  EXISTS(SELECT 1 FROM pipeline_changes ch WHERE ch.entity_type='company' AND ch.entity_id=co.id::text AND ch.reason='candidate from exact body evidence, identity unverified') created_in_repair
 FROM companies co LEFT JOIN refs r ON r.company_id=co.id LEFT JOIN raw_notes n ON n.note_id=r.note_id GROUP BY co.id ORDER BY co.name''').fetchall()
 publications=c.execute('''SELECT l.note_id,l.subject,l.fields,l.verification,lp.investment_event_id,n.original_url,n.published_at,
  v.url verification_url,v.content_hash,position(l.quote in n.body)>0 original_quote_present,
  position(coalesce(l.verification->>'quote','NO_CHECKED_QUOTE') in v.content)>0 primary_quote_present,v.content
  FROM lead_publications lp JOIN strict_lead_candidates l ON l.id=lp.candidate_id JOIN raw_notes n ON n.note_id=l.note_id JOIN verification_sources v ON v.id=lp.source_id''').fetchall()
 for row in publications:
  row['source_hash_valid']=hashlib.sha256(row.pop('content').encode()).hexdigest()==row['content_hash']
 latest=c.execute('SELECT run_id FROM pipeline_acceptance ORDER BY id DESC LIMIT 1').fetchone()
 acceptance=c.execute('SELECT * FROM pipeline_acceptance WHERE run_id=%s ORDER BY id',(latest['run_id'],)).fetchall() if latest else []
 taskstates=c.execute('SELECT stage,status,outcome,count(*) n FROM pipeline_tasks GROUP BY 1,2,3 ORDER BY 1,2,3').fetchall()
 named_queries=c.execute('''SELECT id,task_id,note_id,search_query,provider,source_url,conclusion,error,checked_at
   FROM pipeline_verifications WHERE network_executed ORDER BY id''').fetchall()
 claims=c.execute('SELECT kind,verification_status,count(*) n,count(distinct note_id) notes FROM candidate_events GROUP BY 1,2 ORDER BY 1,2').fetchall()
 body_validity=c.execute("SELECT count(*) n FROM candidate_events ce JOIN evidence_records e ON e.id=ce.evidence_id JOIN raw_notes n ON n.note_id=ce.note_id WHERE e.char_start IS NULL OR substring(n.body from e.char_start+1 for e.char_end-e.char_start)<>e.quote").fetchone()['n']
 all_counts={t:c.execute('SELECT count(*) n FROM '+t).fetchone()['n'] for t in base['counts']}
 coidentity=c.execute("SELECT count(*) n FROM companies WHERE verified_identity_key IS NOT NULL AND merged_into IS NULL").fetchone()['n']
 structured_notes=c.execute('SELECT count(distinct note_id) n FROM candidate_events').fetchone()['n']
 named_company_ids=c.execute('SELECT count(distinct company_id) n FROM candidate_entities').fetchone()['n']
 model=c.execute("SELECT status,count(*) calls,sum(jsonb_array_length(note_ids)) notes,avg(extract(epoch from finished_at-started_at)) avg_seconds FROM model_calls WHERE provider='durable_pipeline_extract' GROUP BY 1").fetchall()
 fetch_failures=c.execute("SELECT fetch_status,fetch_error,count(*) n FROM raw_notes WHERE fetch_error IS NOT NULL GROUP BY 1,2").fetchall()
 month=c.execute("SELECT to_char(published_at,'YYYY-MM') AS month_key,count(*) n FROM raw_notes WHERE length(coalesce(body,''))>0 GROUP BY 1 ORDER BY 1").fetchall()
 sectors=c.execute('SELECT tag,count(*) notes FROM note_analysis a,jsonb_array_elements_text(a.sector_tags) tag GROUP BY 1 ORDER BY count(*) DESC').fetchall()
 field_evidence=c.execute('SELECT count(*) n FROM candidate_field_evidence').fetchone()['n']
 invalid_fields=c.execute("SELECT count(*) n FROM candidate_field_evidence f JOIN raw_notes n ON n.note_id=f.note_id WHERE f.basis='literal_unverified' AND substring(n.body from f.char_start+1 for f.char_end-f.char_start)<>f.value").fetchone()['n']
 executions=c.execute("SELECT t.id,t.note_id,t.stage,t.status,t.outcome,t.attempts,t.started_at,t.finished_at,t.error,n.original_url FROM pipeline_tasks t JOIN raw_notes n USING(note_id) ORDER BY t.id").fetchall()
 stats=p.metrics(c)
data={'at':datetime.datetime.now().astimezone().isoformat(),'baseline':base,'current_counts':all_counts,
 'delta':{k:all_counts[k]-v for k,v in base['counts'].items()},'metrics':stats,'structured_notes':structured_notes,'candidate_company_ids':named_company_ids,
 'legal_identity_verified_companies':coidentity,'invalid_body_evidence':body_validity,'field_evidence_rows':field_evidence,'invalid_literal_field_positions':invalid_fields,'model':model,'candidate_claim_distribution':claims,'body_months':month,'sector_tags':sectors,
 'new_canonical_candidate_profiles':sum(r['created_in_repair'] and r['status'] not in ('merged','extraction_rejected','non_company','identity_review_required') for r in companies),
 'company_source_audit':{'all':len(companies),'preexisting':sum(not r['created_in_repair'] for r in companies),'preexisting_without_exact_body_name_evidence':sum(not r['created_in_repair'] and not r['exact_body_source_notes'] for r in companies)},
 'acceptance_run':latest['run_id'] if latest else None,'acceptance_rows':len(acceptance),'full_live_fetch_acceptance':False,
 'limitation':'CAPTCHA pending user verification. Saved-body replay is not live FETCH; no new body acquired in this round.'}
dump(folder/'report.json',data);dump(folder/'20-real-note-results.json',acceptance);dump(folder/'formal-disclosure-audit.json',publications)
csvout(folder/'company-source-audit.csv',companies);csvout(folder/'stage-status.csv',taskstates);csvout(folder/'network-verification-log.csv',named_queries);csvout(folder/'body-months.csv',month);csvout(folder/'candidate-claims.csv',claims);csvout(folder/'fetch-failures.csv',fetch_failures)
csvout(folder/'executed-stage-tasks.csv',[r for r in executions if r['attempts'] or r['status']=='succeeded']);csvout(folder/'pending-stage-tasks.csv',[r for r in executions if r['status'] not in ('succeeded','failed')])
lines=['# 研序·小红书流水线修复运行报告','',f"快照：{data['at']}",'',
 '本轮没有执行新的小红书搜索或正文访问；原会话 CAPTCHA 仍暂停，用户回复等待验证。历史目录覆盖仍未知。',
 '20条真实记录重放包含17条既有合法正文、3条仅元数据；没有声称20条实时FETCH验收通过。所有原始记录、旧提取与修正审计保留。','',
 '以下是已保存资料与本轮候选处理口径，含境外项目、时间待定和待核实记录；不能把候选总数当作已核实中国初创企业数。', '',
 '|指标|本轮新增/变化|累计|','|---|---:|---:|',
 f"|原始主记录（包含元数据）|{data['delta']['raw_notes']}|{all_counts['raw_notes']}|",
 f"|正文|0|{stats['counts']['full_text']}|",
 f"|企业候选主记录（未等于身份核验）|{data['delta']['companies']}|{all_counts['companies']}|",
 f"|有效候选企业档案（排除合并/名称错误）|{data['new_canonical_candidate_profiles']}|{stats['counts']['active_companies']}|",
 f"|候选企业关联（唯一company_id）|本轮候选层新增|{named_company_ids}|",
 f"|候选事件声明（非唯一已核验事件）|本轮候选层新增|{stats['counts']['candidate_events']}|",
 f"|正式融资事件|{stats['counts']['formal_events']-base['formal_events']}|{stats['counts']['formal_events']}|",
 f"|实际免费外部搜索请求|{stats['counts']['actual_search_requests']}|本轮请求口径|",
 f"|实际外部来源读取尝试|{stats['counts']['actual_source_reads']}|本轮请求口径|",
 f"|有外部请求的唯一笔记|{stats['counts']['externally_checked_notes']}|本轮|",
 f"|原文位置校验错误|{body_validity}|候选全部检查|",'',
 f"字段级原文位置 {field_evidence} 条，字面值位置不匹配 {invalid_fields} 条；status等模型分类单独标记推断依据。共 {structured_notes} 条笔记生成候选事件声明，其余正文处理成功不代表提取了企业或事件。",'',
 f"原始搜索关联 {stats['counts']['discovery_records']} 条，唯一笔记 {stats['counts']['unique_discovered']} 条，跨任务重复关联 {stats['counts']['discovery_records']-stats['counts']['unique_discovered']} 条。新增暂存记录来自历史发现恢复，不能称为新取得正文。",'',
 '|阶段|任务输入|唯一笔记|处理成功|失败|积压|平均执行秒数|','|---|---:|---:|---:|---:|---:|---:|']
for r in stats['stages']:lines.append('|'+ '|'.join(str(r.get(k) if r.get(k) is not None else '未知') for k in ('stage','input','unique_notes','success','failed','pending','avg_seconds'))+'|')
lines += ['', 'EXTRACT耗时是已有模型结果校验与物化耗时，模型HTTP调用耗时单独记录于report.json的model。成功处理UNVERIFIED/无具名主体不代表完成外部事实核验；真实请求数量单独统计。',
 '', '最严重缺口：搜索发现到正文获取。已保存元数据必须保留，FETCH等待本人验证；EXTRACT等待模型深抽；VERIFY按免费通道和主体验证继续，不把无搜索结果视为事件不存在。',
 '', '已有企业来源审计见company-source-audit.csv；旧7条披露笔记/6个唯一融资事件审计见formal-disclosure-audit.json。企业身份未核实不计作已核实企业。',
 '', '## 正式披露证据（累计）']
for r in publications:lines.append(f"- {r['subject']}：[小红书原文]({r['original_url']})；[已留存核验来源]({r['verification_url']})；原文证据有效={r['original_quote_present']}，来源哈希有效={r['source_hash_valid']}。")
lines += ['', '## 20条真实笔记样本', '链接来自真实发现与正文归档；可能需要登录或已失效，本轮未绕过验证检查可访问性。']
for r in acceptance:
 v=r['result'];lines.append(f"- [{v.get('title') or r['note_id']}]({v.get('source_url')}) · {r['case_type']} · {v['fetch_mode']}")
lines += ['', '## 部署与未完成项',
 '源代码、迁移015/016/017、后台进程及新增证据写D盘；Qovia禁用。独立任务XHS-Venture-Durable-Pipeline每5分钟保活，浏览器仅在本人完成验证并正常恢复后读取。',
 '未完成：受限来源实时FETCH、20条实时端到端验收、剩余模型深抽、全部企业身份与融资字段交叉核验、2025年至今完整历史覆盖。',
 '已提供真实任务状态、请求、错误、月度正文和候选来源文件；不能以任务成功或原始数量替代投研质量验收。']
(folder/'REPORT.md').write_text('\n'.join(lines),encoding='utf-8')
print(json.dumps({'report':str(folder/'REPORT.md'),'counts':stats['counts'],'delta':data['delta'],'stages':stats['stages'],'model':model,'source_audit':data['company_source_audit']},ensure_ascii=False,default=str))

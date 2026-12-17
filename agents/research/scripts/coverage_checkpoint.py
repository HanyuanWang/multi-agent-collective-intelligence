"""Fast read-only production checkpoint; never runs acceptance or repairs.

Grouped SQL observes one repeatable-read database snapshot. Source-scoped counts
remain separate from local records and from corpus-wide acceptance claims.
"""
from __future__ import annotations
import hashlib,json,os,re,shutil,sys,time,urllib.request,uuid
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store


def redact(value):
    if isinstance(value,dict):
        return {key:('[redacted]' if re.search(r'password|authorization|api[_-]?key|access[_-]?token|secret',key,re.I) else redact(item)) for key,item in value.items()}
    if isinstance(value,list):return [redact(item) for item in value]
    if isinstance(value,str):
        value=re.sub(r'postgres(?:ql)?://[^\s\"\']+','[redacted database URL]',value)
        value=re.sub(r'(https?://[^\s\"\'<>?]+)\?[^\s\"\'<>]*(?:X-Goog-|X-Amz-|Signature|api_key|access_token)[^\s\"\'<>]*',r'\1?[redacted signed query]',value,flags=re.I)
    return value


def file_tail(path,lines=18):
    if not path.is_file():return {'path':str(path),'exists':False}
    with path.open('rb') as stream:
        stream.seek(max(0,path.stat().st_size-32768));tail=stream.read().decode('utf-8',errors='replace').splitlines()[-lines:]
    return {'path':str(path),'bytes':path.stat().st_size,'modified_at':datetime.fromtimestamp(path.stat().st_mtime,timezone.utc).isoformat(),'last_lines':redact(tail)}


def snapshot():
    began=time.monotonic();errors=[];data={}
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='4s'")
        def query(name,sql,args=(),one=False,timeout_ms=4000):
            try:
                with conn.transaction():
                    conn.execute("SELECT set_config('statement_timeout',%s,true)",(str(timeout_ms),))
                    result=conn.execute(sql,args)
                    data[name]=result.fetchone() if one else result.fetchall()
            except Exception as exc:
                errors.append({'section':name,'type':type(exc).__name__,'message':str(exc)[:500]})
                data[name]=None
            return data[name]
        query('database',"SELECT now() AS database_snapshot_at,current_database() AS database_name",one=True)
        query('database_size',"SELECT pg_database_size(current_database()) AS database_bytes",one=True,timeout_ms=1500)
        query('production_relation_storage',"""SELECT current_schema() AS schema_name,count(*) AS production_tables,
          sum(pg_total_relation_size(c.oid)) AS production_table_index_toast_bytes,
          (SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'rt_test_%%') AS retained_test_schema_count
          FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname=current_schema() AND c.relkind IN ('r','m')""",one=True)
        campaign=query('campaign',"SELECT id,target_start,target_end,harvest_cutoff,status,config FROM historical_campaigns WHERE target_start='2024-11-03' AND target_end='2026-11-02' ORDER BY created_at DESC LIMIT 1",one=True)
        campaign_id=campaign['id'] if campaign else None
        query('snapshot_assets','''SELECT id,state,downloaded_bytes,archive_bytes,archive_sha256,member_name,
          member_uncompressed_bytes,member_crc32,verified_at,error,updated_at,archive_path,
          source_manifest->>'source_url' AS source_url,source_manifest->>'metadata_updated_at' AS metadata_updated_at,
          source_manifest->>'dataset_version' AS dataset_version FROM bulk_snapshot_assets ORDER BY created_at''')
        query('snapshot_scans','SELECT * FROM bulk_snapshot_scans ORDER BY last_heartbeat DESC NULLS LAST')
        query('bulk_task_states',"""SELECT role,kind,state,count(*) AS tasks,sum(retry_count) AS retries,
          max(heartbeat) AS last_heartbeat,min(next_run_at) AS earliest_due FROM pipeline_queue
          WHERE kind IN ('bulk_snapshot_download','bulk_snapshot_scan','bulk_metadata_page','bulk_taxonomy_page')
          GROUP BY role,kind,state ORDER BY role,kind,state""")
        query('bulk_committed_batches',"""SELECT kind,count(*) AS completed_batches,
          sum(CASE WHEN cursor->>'candidate_count' ~ '^\\d+$' THEN (cursor->>'candidate_count')::bigint ELSE 0 END) AS reported_candidate_count,
          max(completed_at) AS last_completed_at FROM pipeline_queue WHERE kind IN ('bulk_metadata_page','bulk_taxonomy_page')
          AND state='completed' GROUP BY kind""")
        query('tail_partitions','''SELECT t.snapshot_id,t.category,t.overlap_days,t.source_snapshot_time,p.id,
          p.start_datestamp,p.end_datestamp,p.state,p.cursor,p.pages,p.records_seen,p.target_records,p.parse_failures,
          p.retry_count,p.pagination_complete,p.heartbeat,p.next_run_at,p.error,p.first_response_date,p.last_response_date,
          p.completed_at FROM snapshot_oai_tails t JOIN historical_partitions p ON p.id=t.partition_id
          WHERE t.campaign_id=%s ORDER BY t.category''',(campaign_id,))
        query('tail_normalization_states',"""WITH pages AS (SELECT p.id FROM harvest_pages p
          JOIN snapshot_oai_tails t ON t.partition_id=p.partition_id WHERE t.campaign_id=%s)
          SELECT q.kind,q.state,count(*) AS tasks,max(q.heartbeat) AS last_heartbeat FROM pages p
          JOIN pipeline_queue q ON q.identity_key IN ('normalize:'||p.id,'quarantine:'||p.id)
          GROUP BY q.kind,q.state ORDER BY q.kind,q.state""",(campaign_id,))
        query('census_states','''SELECT (parent_id IS NULL) AS root_scope,state,source_complete,count(*) AS scopes,
          count(source_total) AS scopes_with_source_totals,sum(source_total) AS scoped_total_sum_with_cross_scope_overlap,
          sum(jsonb_array_length(source_ids)) AS enumerated_ids_with_cross_scope_overlap,sum(page_count) AS committed_page_counter,
          sum(jsonb_array_length(missing_ids)) AS missing_id_entries,sum(jsonb_array_length(pending_normalization_ids)) AS pending_normalization_entries,
          max(last_checked_at) AS last_checked_at,max(verified_at) AS last_verified_at FROM submission_census_scopes
          WHERE campaign_id=%s GROUP BY (parent_id IS NULL),state,source_complete ORDER BY 1 DESC,2,3''',(campaign_id,))
        query('census_current_pages','''SELECT count(*) AS current_generation_pages,count(DISTINCT s.id) AS scopes_with_current_pages,
          sum(jsonb_array_length(p.source_ids)) AS page_id_entries_with_overlap,max(p.created_at) AS last_page_at,
          count(*) FILTER(WHERE p.exhausted) AS exhausted_page_chains FROM submission_census_pages p JOIN submission_census_scopes s
          ON s.id=p.scope_id AND s.generation=p.generation WHERE s.campaign_id=%s''',(campaign_id,),one=True)
        query('census_roots_by_category','''SELECT category,count(*) AS monthly_scopes,count(*) FILTER(WHERE source_complete) AS enumerated_scopes,
          count(*) FILTER(WHERE state='verified') AS stored_verified_scopes,count(source_total) AS scopes_with_known_total,
          sum(source_total) AS category_scoped_total_when_known,sum(jsonb_array_length(source_ids)) AS observed_source_id_entries
          FROM submission_census_scopes WHERE campaign_id=%s AND parent_id IS NULL GROUP BY category ORDER BY category''',(campaign_id,))
        query('census_recent_errors',"""SELECT id,category,start_date,end_date,state,generation,cursor,source_complete,source_total,error,last_checked_at
          FROM submission_census_scopes WHERE campaign_id=%s AND error IS NOT NULL ORDER BY updated_at DESC LIMIT 12""",(campaign_id,))
        query('audit_states','''SELECT state,count(*) AS audits,count(source_total) AS audits_with_source_total,
          sum(jsonb_array_length(missing_ids)) AS missing_id_entries,max(checked_at) AS latest_checked_at
          FROM coverage_audits WHERE campaign_id=%s GROUP BY state ORDER BY state''',(campaign_id,))
        query('audit_details','''SELECT id,category,sample_start,sample_end,state,source_total,
          jsonb_array_length(source_ids) AS source_id_count,jsonb_array_length(missing_ids) AS missing_id_count,
          jsonb_array_length(source_evidence) AS source_evidence_count,checked_at,error FROM coverage_audits
          WHERE campaign_id=%s ORDER BY category,sample_start''',(campaign_id,))
        query('paper_index_counts','''SELECT s.target_membership,s.relevance,s.submission_date_status,s.normalization_status,s.layer,count(*) AS papers,
          min(s.first_submitted_at) AS earliest_first_submission,max(s.first_submitted_at) AS latest_first_submission
          FROM paper_index_state s JOIN research_candidates c ON c.id=s.candidate_id WHERE c.kind='paper'
          GROUP BY 1,2,3,4,5 ORDER BY 1,2,3,4,5''')
        query('candidate_kind_counts','SELECT kind,count(*) AS candidates FROM research_candidates GROUP BY kind ORDER BY kind')
        query('whitelist','''WITH checks AS (SELECT source_id,count(*) AS check_count,max(checked_at) AS last_checked_at,
          count(*) FILTER(WHERE status IN ('success','completed','ok','readable')) AS success_named_checks FROM source_checks GROUP BY source_id)
          SELECT s.id,s.config->>'name' AS name,s.config->>'category' AS category,s.config->>'priority' AS priority,
          s.config->>'original_url' AS original_url,s.states,s.last_success_at,s.last_failure,
          COALESCE(c.check_count,0) AS actual_check_count,c.last_checked_at,COALESCE(c.success_named_checks,0) AS success_named_checks
          FROM source_registry s LEFT JOIN checks c ON c.source_id=s.id WHERE s.config->>'owner_agent'='research-technology'
          AND s.config->>'priority' IN ('P0','P1') ORDER BY priority,s.id''')
        query('source_check_statuses',"""SELECT c.status,count(*) AS checks,max(c.checked_at) AS latest_checked_at FROM source_checks c
          JOIN source_registry s ON s.id=c.source_id WHERE s.config->>'owner_agent'='research-technology'
          AND s.config->>'priority' IN ('P0','P1') GROUP BY c.status ORDER BY c.status""")
        query('extensions',"""SELECT id,config->>'name' AS name,config->>'original_url' AS original_url,states,
          last_success_at,last_failure,history_coverage,updated_at FROM source_capabilities ORDER BY id""")
        query('monitor_run_evidence','''SELECT s.provider,r.status,count(*) AS runs,sum(r.metadata_seen) AS metadata_seen,
          count(*) FILTER(WHERE r.metadata_seen>0 AND r.finished_at IS NOT NULL) AS productive_finished_runs,
          max(r.finished_at) AS last_finished_at FROM monitor_runs r JOIN monitor_subscriptions s ON s.id=r.monitor_id
          GROUP BY s.provider,r.status ORDER BY s.provider,r.status''')
        query('all_pipeline_states','SELECT role,kind,state,count(*) AS tasks,max(heartbeat) AS last_heartbeat FROM pipeline_queue GROUP BY role,kind,state ORDER BY role,kind,state')
        query('recent_pipeline_failures',"""SELECT id,role,kind,state,retry_count,error,heartbeat,next_run_at,cursor FROM pipeline_queue
          WHERE error IS NOT NULL OR state IN ('failed','dead_letter','restricted','needs_review')
          ORDER BY COALESCE(heartbeat,created_at) DESC LIMIT 25""")
        query('recent_pipeline_events','SELECT id,task_id,role,stage,state,details,created_at FROM pipeline_events ORDER BY id DESC LIMIT 30')
        query('service_runtime','SELECT *,extract(epoch FROM now()-heartbeat) AS heartbeat_age_seconds FROM service_runtime ORDER BY id')
        query('worker_health','SELECT * FROM worker_health ORDER BY id')
        query('latest_acceptance',"""SELECT id,acceptance_scope,state,created_at,artifact_path,artifact_status,report_sha256,
          report->'blockers' AS blockers FROM coverage_acceptance_reports WHERE campaign_id=%s ORDER BY created_at DESC LIMIT 1""",(campaign_id,),one=True)
        query('proceedings','SELECT id,provider,scope,pages,records_seen,source_total,state,last_synced_at FROM proceedings_harvests ORDER BY created_at')
    for drive in ('C:/','D:/'):
        try:
            value=shutil.disk_usage(drive);data.setdefault('disk',{})[drive]={'total_bytes':value.total,'used_bytes':value.used,'free_bytes':value.free}
        except OSError as exc:errors.append({'section':'disk:'+drive,'message':str(exc)})
    runtime=ROOT/'data/service/runtime.json'
    try:data['host_runtime_file']=json.loads(runtime.read_text('utf-8'))
    except (OSError,ValueError) as exc:errors.append({'section':'host_runtime_file','message':str(exc)})
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open('http://127.0.0.1:18790/api/health',timeout=3) as response:data['local_http_health']={'http_status':response.status,'body':json.load(response)}
    except Exception as exc:errors.append({'section':'local_http_health','type':type(exc).__name__,'message':str(exc)[:250]})
    data['recent_log_tails']=[file_tail(path) for path in sorted((ROOT/'data/service').glob('*.log'))]
    return redact({'schema_version':'production-readonly-checkpoint-1','checked_at':store.timestamp(),'duration_seconds':round(time.monotonic()-began,3),
      'read_only':True,'acceptance_recomputed':False,'query_errors':errors,'data':data,
      'scope':{'target_start':'2024-11-03','target_end':'2026-11-02','claim':'Operational checkpoint of configured category/source coverage, not a passed coverage acceptance.',
       'denominator':'Snapshot counts refer only to its frozen source asset. Census scoped totals can overlap across categories, generations and parent/child scopes; sums are not a distinct global AI-paper count.',
       'verification':'Stored census/audit states are observed without running live stale-proof validation. Read latest automatic acceptance and its blockers for the evaluated result.',
       'preservation':'No migrations, source rechecks, repairs, queue changes or service changes are performed. Evidence is written only to a new timestamped local file.'}})


def write_report(result):
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ');suffix=uuid.uuid4().hex[:8]
    target=ROOT/'data/acceptance'/f'coverage-checkpoint-{stamp}-{suffix}.json'
    raw=json.dumps(result,ensure_ascii=False,indent=2,default=str).encode('utf-8')
    with target.open('xb') as output:output.write(raw);output.flush();os.fsync(output.fileno())
    return target,hashlib.sha256(raw).hexdigest()


def write_gap_report(result,evidence,digest):
    d=result['data'];scans=d.get('snapshot_scans') or [];whitelist=d.get('whitelist') or []
    indexed=sum(row['papers'] for row in d.get('paper_index_counts') or [])
    strong=sum(row['papers'] for row in d.get('paper_index_counts') or [] if row['target_membership']=='in_target' and row['submission_date_status'] in ('verified_v1_history','verified_submission_history','verified_snapshot_v1_history'))
    tails=d.get('tail_partitions') or [];census=d.get('census_states') or [];audits=d.get('audit_states') or []
    def cell(value):
        text=json.dumps(value,ensure_ascii=False,default=str) if isinstance(value,(dict,list)) else str(value)
        return text.replace('|','／').replace('\r',' ').replace('\n',' ')[:650]
    lines=['# 科研来源覆盖与剩余缺口检查点','',f"检查时间：{result['checked_at']}；数据库只读快照，用时 {result['duration_seconds']} 秒。",
      f'原始证据：[JSON]({evidence.as_posix()})；SHA256 `{digest}`。','',
      '本报告记录当前运行状态，没有重新执行完整验收，也不会把来源读取数量当作全部 AI 论文的分母。目标日期为 2024-11-03 至 2026-11-02；范围限于已配置分类和来源。',
      '', '## 已取得的真实记录','',f'- 已索引论文 {indexed:,} 条；其中目标期内具有明确原始 v1 日期状态的论文 {strong:,} 条。此数来自本地数据库，不能推导总体覆盖率。',
      f'- P0/P1 来源 {len(whitelist)} 个，实际有检查记录 {sum(row["actual_check_count"]>0 for row in whitelist)} 个。入口检查成功不等于两年成果清单完整。']
    for scan in scans:
        lines.append(f'- 官方快照扫描：{scan["total_records"]:,} 条来源记录，目标候选 {scan["matched_records"]:,} 条，解析异常 {scan["unparsed_records"]}，未知 v1 日期 {scan["unknown_date_records"]}，状态 `{scan["state"]}`。')
    lines+=['','## 当前阻碍与边界','',f'- OAI 重叠尾段共 {len(tails)} 个分类分区，完成 {sum(row["state"]=="completed" and row["pagination_complete"] and not row["parse_failures"] for row in tails)} 个；分页结束后还需完成对应标准化任务。',
      f'- 独立分类月份来源清单共 {sum(row["scopes"] for row in census if row["root_scope"])} 个根范围；来源分页完成 {sum(row["scopes"] for row in census if row["root_scope"] and row["source_complete"])} 个。各范围计数跨分类可能重复，不能相加为全部论文数。',
      f'- 预先声明的抽样核对共 {sum(row["audits"] for row in audits)} 个；数据库存储的 verified 状态 {sum(row["audits"] for row in audits if row["state"]=="verified")} 个。本检查点没有重算证明是否过期。',
      '- 快照的 metadata_updated_at 是分发更新时间，不是保证已覆盖的最后投稿时间。完整快照、OAI 尾段、逐项来源 ID 核对和所选范围验收需分别成立。',
      '- 作者姓名保留为来源姓名；机构身份、官方代码关联、全文获取与深度技术分析需各自保留证据，不能由本次元数据计数推断完成。','',
      '### 后台批次与尾段标准化','', '| 类型 | 状态 | 任务数 |','| --- | --- | --- |']
    for row in d.get('bulk_task_states') or []:lines.append(f'| {cell(row["kind"])} | {cell(row["state"])} | {row["tasks"]} |')
    for row in d.get('tail_normalization_states') or []:lines.append(f'| tail:{cell(row["kind"])} | {cell(row["state"])} | {row["tasks"]} |')
    lines+=['','### 扩展来源的实际连接状态','', '| 来源 | 最近成功 | 最近失败／未核实原因 |','| --- | --- | --- |']
    for row in d.get('extensions') or []:
        success=row['last_success_at']
        native=[run for run in d.get('monitor_run_evidence') or [] if row['id']=='extension:github-api' and run['provider'].startswith('github') and run['status']=='completed' and run['productive_finished_runs']]
        if native:
            success=max(str(run['last_finished_at']) for run in native)
            reason=f'原有 GitHub API 已有 {sum(run["productive_finished_runs"] for run in native)} 次完成且取得元数据的真实运行；两年历史清单仍未核实'
        else:
            reason=row['last_failure'] or ('历史清单未通过本次检查点验证' if success else '能力注册表没有成功记录；本字段不能单独判定实际未接入或普遍需要账号')
        lines.append(f'| {cell(row["id"])} | {cell(success)} | {cell(reason)} |')
    latest=d.get('latest_acceptance') or {}
    lines+=['','### 最近一次自动验收（非本次重算）','',f'状态：`{latest.get("state","尚无记录")}`；范围：`{latest.get("acceptance_scope","unknown")}`；时间：{latest.get("created_at","unknown")}。']
    for blocker in latest.get('blockers') or []:
        compact={key:value for key,value in blocker.items() if key not in ('source_ids','sources','missing_or_unverified')}
        for field in ('source_ids','sources','missing_or_unverified'):
            if field in blocker:compact[field+'_count']=len(blocker[field])
        lines.append('- '+cell(compact))
    lines+=['','## 运行与存储','']
    host=d.get('host_runtime_file') or {};lines.append(f'服务宿主 PID：{host.get("host_pid","unknown")}；心跳：{host.get("heartbeat","unknown")}。心跳只证明进程状态，不能证明数据完整。')
    size=d.get('database_size') or {};production=d.get('production_relation_storage') or {}
    lines.append(f'数据库总字节数：{size.get("database_bytes","本次未获取，见查询错误")}；当前生产 schema 表、索引及 TOAST 合计字节数：{production.get("production_table_index_toast_bytes","unknown")}；后者不含保留的测试 schema。')
    for drive,space in (d.get('disk') or {}).items():lines.append(f'- {drive} 可用 {space["free_bytes"]/1024**3:.2f} GiB。')
    if result['query_errors']:
        lines+=['','本次未获取的字段保留真实错误，不能视为零或通过：']
        for error in result['query_errors']:lines.append('- '+cell(error))
    lines+=['','未删除、覆盖或重置历史来源、任务、检查点、数据库记录及用户文件。','']
    target=ROOT/'docs'/('COVERAGE-SOURCE-GAPS-'+evidence.stem.removeprefix('coverage-checkpoint-')+'.md')
    with target.open('x',encoding='utf-8') as output:output.write('\n'.join(lines))
    return target


if __name__=='__main__':
    result=snapshot();target,digest=write_report(result);data=result['data']
    gap_report=write_gap_report(result,target,digest)
    print(json.dumps({'record':str(target),'gap_report':str(gap_report),'sha256':digest,'checked_at':result['checked_at'],'duration_seconds':result['duration_seconds'],
      'query_errors':result['query_errors'],'scan':[{'id':row['id'],'state':row['state'],'source_lines':row['total_records'],'selected':row['matched_records'],'parse_failures':row['unparsed_records']} for row in data.get('snapshot_scans') or []],
      'bulk_task_states':data.get('bulk_task_states'),'tail_states':{state:sum(row['state']==state for row in data.get('tail_partitions') or []) for state in sorted({row['state'] for row in data.get('tail_partitions') or []})},
      'census_states':data.get('census_states'),'audit_states':data.get('audit_states'),'indexed_papers':sum(row['papers'] for row in data.get('paper_index_counts') or []),
      'whitelist_sources':len(data.get('whitelist') or []),'checked_whitelist_sources':sum(row['actual_check_count']>0 for row in data.get('whitelist') or []),
      'database_bytes':(data.get('database_size') or {}).get('database_bytes'),'production_relation_storage':data.get('production_relation_storage'),'disk':data.get('disk')},ensure_ascii=False,default=str),flush=True)

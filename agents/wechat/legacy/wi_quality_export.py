"""Read-only, append-only A–H quality campaign exports with integrity manifests.

No HTTP requests, schema migrations, job dispatch, decisions or corrections run
here. A single PostgreSQL read-only MVCC snapshot supplies every exported row.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
import wi_db as db
import wi_dq_reports as reports

VERSION = 'quality-delivery-export-1.1'
TERMINAL_JOB_STATES = {'completed', 'partial', 'failed', 'cancelled'}
SECRET_KEY = re.compile(r'(?i)^(?:.*(?:password|passwd|secret|credential|cookie|authorization|api[_-]?key|api[_-]?token|access[_-]?token|refresh[_-]?token|database[_-]?url|dsn)|token|skey|wxsid|wxuin|pass_ticket|wxaccesstoken|wrticket|wrwrpa|guesttoken|worker_token)$')
SAFE_FLAGS = {'authorization_kind', 'authorization_confirmed', 'credentials_configured', 'credential_values_saved'}
SOURCE_MODULES = ('wi_entities.py', 'wi_extract.py', 'wi_verification.py', 'wi_verification_net.py',
                  'wi_quality_schedule.py', 'wi_dq_reports.py', 'wi_worker.py', 'server.py')
SUPPORT_FILES = ('wi_quality_export.py', 'web/quality.js',
                 'web/index.html', 'QUALITY_EXPORT.md', 'tests/test_entities.py',
                 'tests/test_extract.py', 'tests/test_verification.py', 'tests/test_dq_reports.py',
                 'tests/test_quality_schedule.py', 'tests/test_quality_export.py',
                 'tests/test_processing_quality.py', 'tests/ui_quality_api.py', 'tests/ui_quality_smoke.cjs')
EXTRA_TABLES = ('companies', 'funding_events', 'scope_members', 'scope_versions', 'history_coverage',
                'monitor_runs', 'source_identity_observations', 'directory_articles', 'directory_batches',
                'collection_channels', 'channel_host_holds', 'channel_budget_counters', 'channel_events', 'sources')


class CampaignNotFinished(RuntimeError):
    pass


def digest_bytes(value):
    return hashlib.sha256(value).hexdigest()


def clean_string(value):
    value = re.sub(r'(?i)\b(?:postgresql|postgres)://[^\s\"\'<>]+', '[REDACTED_DSN]', value)
    value = re.sub(r'(?i)Bearer\s+[^\s\"\'<>]+', 'Bearer [REDACTED]', value)
    value = re.sub(r'(?i)\b(?:Cookie|Set-Cookie)\s*:[^\r\n]+', '[REDACTED_COOKIE_HEADER]', value)
    value = re.sub(r'(?i)((?:password|passwd|secret|authorization|cookie|access[_-]?token|refresh[_-]?token|api[_-]?(?:key|token)|skey|wxsid|wxuin|pass_ticket|wrticket|wrwrpa)\s*[=:]\s*)[^\s;&,\"\'<>]+', r'\1[REDACTED]', value)
    def url(match):
        raw = match.group(0)
        try:
            parts = urlsplit(raw)
            netloc = parts.netloc.rsplit('@', 1)[-1]
            original_query = parse_qsl(parts.query, keep_blank_values=True)
            if '@' not in parts.netloc and not any(SECRET_KEY.fullmatch(k) for k, _ in original_query):
                return raw
            query = [(k, '[REDACTED]' if SECRET_KEY.fullmatch(k) else v) for k, v in original_query]
            return urlunsplit((parts.scheme, netloc, parts.path, urlencode(query), parts.fragment))
        except ValueError:
            return '[REDACTED_INVALID_URL]'
    value = re.sub(r'https?://[^\s\"\'<>]+', url, value)
    # Known configured credentials are removed even if an exception omitted its label.
    for key in ('WI_DATABASE_URL', 'DATABASE_URL', 'WI_AUTHORIZED_API_TOKEN', 'WI_WERSS_TOKEN', 'WI_MODEL_API_KEY'):
        configured = os.getenv(key, '')
        if len(configured) >= 8:
            value = value.replace(configured, '[REDACTED]')
    return value


def safe(value):
    if isinstance(value, dict):
        return {str(k):('[REDACTED]' if str(k) not in SAFE_FLAGS and SECRET_KEY.fullmatch(str(k)) else safe(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe(v) for v in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, str):
        return clean_string(value)
    return value


def campaign_ids(runs, run_id):
    by_id = {r['id']: r for r in runs}
    if run_id not in by_id:
        raise LookupError('指定的核验批次不存在')
    root = by_id[run_id]
    seen = set()
    while root['id'] not in seen:
        seen.add(root['id'])
        p = root.get('parameters') or {}
        parent = p.get('root_run_id') or p.get('parent_run_id')
        if not parent or parent == root['id'] or parent not in by_id:
            break
        root = by_id[parent]
    ids = {root['id']}
    for _ in range(len(runs)):
        old = set(ids)
        for row in runs:
            p = row.get('parameters') or {}
            if p.get('root_run_id') in ids or p.get('parent_run_id') in ids:
                ids.add(row['id'])
        if ids == old:
            break
    return root, ids


def read_snapshot(run_id):
    """No use of migrate(), public APIs, provider/session files or environment exports."""
    from psycopg import sql
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        cutoff = conn.execute('SELECT now() AS at').fetchone()['at']
        present = {r['tablename'] for r in conn.execute('SELECT tablename FROM pg_tables WHERE schemaname=%s', (db.SCHEMA,)).fetchall()}
        missing = set(reports.TABLES).union(EXTRA_TABLES) - present
        if missing:
            raise reports.QualityNotReady('缺少真实交付表：' + ','.join(sorted(missing)))
        data = {'cutoff_at': cutoff, 'schema': db.SCHEMA, 'ready': True}
        for name in tuple(reports.TABLES) + EXTRA_TABLES:
            data[name] = conn.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier(name))).fetchall()
        for name in sorted(present):
            if name.startswith('verification_') and name not in data:
                data[name] = conn.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier(name))).fetchall()
        columns = {}
        for row in conn.execute('''SELECT table_name,column_name FROM information_schema.columns
          WHERE table_schema=%s''', (db.SCHEMA,)).fetchall():
            columns.setdefault(row['table_name'],set()).add(row['column_name'])
        root, ids = campaign_ids(data['quality_runs'], run_id)
        # Decisions belong through claim_id, not a nonexistent run_id. Determine
        # ownership from actual schema columns before filtering related tables.
        data['verification_claims'] = [r for r in data['verification_claims'] if r['run_id'] in ids]
        selected_claims = {r['id'] for r in data['verification_claims']}
        for name in reports.TABLES:
            if name == 'verified_entities':
                continue
            if name == 'quality_runs':
                data[name] = [r for r in data[name] if r['id'] in ids]
            elif 'run_id' in columns[name]:
                data[name] = [r for r in data[name] if r['run_id'] in ids]
            elif 'claim_id' in columns[name]:
                data[name] = [r for r in data[name] if r['claim_id'] in selected_claims]
            else:
                raise RuntimeError('无法按真实表结构确定批次归属：'+name)
        for name in list(data):
            if name.startswith('verification_') and name not in reports.TABLES:
                if 'run_id' in columns[name]:
                    data[name] = [r for r in data[name] if r['run_id'] in ids]
                elif 'claim_id' in columns[name]:
                    data[name] = [r for r in data[name] if r['claim_id'] in selected_claims]
                elif 'source_id' in columns[name]:
                    sources = {r['id'] for r in data['verification_sources']}
                    data[name] = [r for r in data[name] if r['source_id'] in sources]
                else:
                    raise RuntimeError('无法按真实表结构确定核验证据归属：'+name)
        expected_decisions = conn.execute('''SELECT count(*) AS n FROM verification_decisions d
          JOIN verification_claims c ON c.id=d.claim_id WHERE c.run_id=ANY(%s)''', (list(ids),)).fetchone()['n']
        assert len(data['verification_decisions']) == expected_decisions, '判定历史与同快照真实关联查询数量不一致'
        data['snapshot_assertions'] = {'decision_history_exported':len(data['verification_decisions']),
          'decision_history_sql_join_count':expected_decisions,'decision_history_count_matches':True,
          'decision_ownership_basis':'verification_decisions.claim_id -> verification_claims.id -> run_id',
          'same_read_only_mvcc_snapshot':True}
        data['jobs'] = conn.execute('''SELECT id,kind,source_id,status,business_state,channel_id,channel_scope,
          blocked_state,blocked_condition,error,attempts,max_attempts,network_attempts,paused,payload,result,
          lease_until,resume_after,created_at,updated_at FROM jobs ORDER BY created_at,id''').fetchall()
        jobs = {j['id'] for j in data['jobs'] if j['payload'].get('run_id') in ids}
        data['logs'] = conn.execute('''SELECT id,level,job_id,message,details,created_at FROM logs
          WHERE job_id=ANY(%s) OR created_at>=%s ORDER BY created_at,id''', (list(jobs), root['started_at'])).fetchall()
        data['articles'] = conn.execute('''SELECT id,url,title,source_kind,integrity_status,analysis_allowed,
          published_at,version,duplicate_of,collected_at,last_checked_at,document->'metadata' AS metadata FROM articles''').fetchall()
        data['facts'] = conn.execute('''SELECT id,article_id,article_version,track,category,field,entity_name,
          value,quote,paragraph_id,verification_status,active,evidence_group FROM facts''').fetchall()
        data['account_request_batches'] = [{'id':r['id'], 'account_id':r['account_id'], 'provider':r['provider'],
          'status':r['status'], 'observed_at':r['observed_at'], 'request_sent':r['response'].get('request_sent'),
          'category':r['response'].get('category')} for r in data['directory_batches']]
        data['selected_root_run_id'] = root['id']
        data['selected_campaign_run_ids'] = sorted(ids)
    return data


def preflight(data):
    ids = set(data['selected_campaign_run_ids'])
    jobs = [r for r in data['jobs'] if r['payload'].get('run_id') in ids and r['kind'] in ('quality_entity', 'quality_funding')]
    pending = [r for r in jobs if r['status'] not in TERMINAL_JOB_STATES]
    unfinished_runs = [r['id'] for r in data['quality_runs'] if r['status'] in ('RUNNING', 'BLOCKED')]
    result = {'run_id': data['selected_root_run_id'], 'run_ids': sorted(ids),
      'cutoff_at': data['cutoff_at'], 'quality_job_count': len(jobs), 'pending_quality_jobs': len(pending),
      'quality_job_states': dict(Counter(j['status'] for j in jobs)), 'pending_job_ids': [j['id'] for j in pending],
      'unfinished_run_ids':unfinished_runs,'ready_to_export': not pending and not unfinished_runs}
    return result


def csv_value(value):
    if value is None:
        return ''
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(safe(value), ensure_ascii=False, default=str, sort_keys=True)
    else:
        value = str(safe(value))
    # Spreadsheet programs may evaluate exported article text as a formula.
    if value.lstrip().startswith(('=', '+', '-', '@')):
        value = "'" + value
    return value


def export_snapshot(data, output_root, acceptance_dir=None):
    """Write a new directory only, and fail before creating one for pending work."""
    readiness = preflight(data)
    if not readiness['ready_to_export']:
        raise CampaignNotFinished(f"当前仍有{readiness['pending_quality_jobs']}条核验任务或{len(readiness['unfinished_run_ids'])}个批次未结束，未生成最终交付包")
    package = Path(output_root) / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex[:8])
    package.mkdir(parents=True, exist_ok=False)
    manifest_files = []
    def register(path, kind, count=None, original=None):
        item = {'path':path.relative_to(package).as_posix(), 'kind':kind, 'bytes':path.stat().st_size,
                'sha256':digest_bytes(path.read_bytes())}
        if count is not None:
            item['record_count'] = count
        if original is not None:
            item['original_path'] = str(original)
        manifest_files.append(item)
    def write_json(name, payload, count=None):
        path = package / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(safe(payload), ensure_ascii=False, indent=2, default=str), 'utf-8')
        register(path, 'json', count)
    def write_csv(name, items, fields):
        path = package / name
        with path.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows({k:csv_value(row.get(k)) for k in fields} for row in items)
        register(path, 'csv', len(items))
    run = reports._latest_run(data)
    entities = reports._entities(data)
    funding = reports._funding(data)
    accounts = reports._accounts(data)
    months = reports._requested_month_rows(data)
    frozen = reports._month_rows(data)
    claims = reports._latest_claim_rows(data, run)
    ids = set(data['selected_campaign_run_ids'])
    campaign_jobs = [j for j in data['jobs'] if j['payload'].get('run_id') in ids]
    collections = {'entities':entities, 'funding':funding, 'accounts':accounts,
      'months':months, 'frozen_months':frozen, 'field_claims':claims,
      'field_claims_all_versions':data['verification_claims'], 'decision_history':data['verification_decisions'],
      'corrections':data['quality_corrections'], 'reviews':data['human_review_tasks'],
      'assessments':data['entity_assessments'], 'searches':data['verification_searches'],
      'verification_sources':data['verification_sources'], 'evidence':data['verification_evidence'],
      'raw_companies':data['companies'], 'raw_funding_events':data['funding_events'],
      'trusted_entities':data['verified_entities'], 'trusted_funding':data['verified_funding_events'],
      'raw_facts_all_versions':data['facts'], 'article_metadata':data['articles'],
      'identity_observations':data['source_identity_observations'], 'scope_versions':data['scope_versions'],
      'scope_members':data['scope_members'], 'directory_batches':data['directory_batches'],
      'directory_articles':data['directory_articles'], 'monitor_runs':data['monitor_runs'],
      'channels':data['collection_channels'], 'host_holds':data['channel_host_holds'],
      'budget_counters':data['channel_budget_counters'],
      'network_events':[r for r in data['channel_events'] if r['created_at']>=min(x['started_at'] for x in data['quality_runs'])],
      'campaign_jobs':campaign_jobs, 'all_collection_and_quality_jobs':data['jobs'], 'actual_runtime_logs':data['logs'],
      'quality_runs':data['quality_runs']}
    for name in sorted(data):
        if name.startswith('verification_') and name not in reports.TABLES:
            collections[name] = data[name]
    for name, items in collections.items():
        write_json(name+'.json', {'kind':name, 'cutoff_at':data['cutoff_at'], 'run':run,
          'total':len(items), 'items':items, 'raw_records_preserved':True}, len(items))
    write_csv('entities.csv', entities, ('raw_company_id','raw_name','normalized_name','canonical_name','entity_type',
      'status','identity_status','website','source_count','independent_source_count','last_verified_at','review_status'))
    funding_csv = [{**r, 'normalized_company_name':r.get('fields',{}).get('company_name'),
      'normalized_round':r.get('fields',{}).get('round'), 'normalized_amount':r.get('fields',{}).get('amount_original'),
      'normalized_currency':r.get('fields',{}).get('currency'), 'event_date':r.get('fields',{}).get('event_date'),
      'investors':r.get('fields',{}).get('investors')} for r in funding]
    write_csv('funding.csv', funding_csv, ('raw_funding_event_id','raw_company_name','raw_description','raw_fields',
      'normalized_company_name','normalized_round','normalized_amount','normalized_currency','event_date','investors',
      'status','field_statuses','event_fingerprint','source_count','independent_source_count'))
    write_csv('corrections.csv', data['quality_corrections'], ('id','run_id','record_type','raw_record_id','field',
      'old_value','new_value','status','reason','evidence_ids','agent_version','corrected_at','manual_confirmed'))
    write_csv('claims.csv', claims, ('id','record_type','raw_record_id','subject_name','field','raw_value',
      'proposed_value','status','reason','evidence_count','decision_version','verified_at'))
    source_inventory = []
    migration_files = tuple(path.relative_to(ROOT).as_posix() for path in sorted((ROOT/'migrations').glob('*.sql')))
    for name in SOURCE_MODULES + SUPPORT_FILES + migration_files:
        original = ROOT / name
        entry = {'path':name, 'required_module':name in SOURCE_MODULES, 'exists':original.is_file()}
        if original.is_file():
            target = package / 'source' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            body = original.read_bytes()
            target.write_bytes(body)
            register(target, 'source', original=original)
            entry.update(bytes=len(body), sha256=digest_bytes(body))
        source_inventory.append(entry)
    write_json('source_inventory.json', source_inventory, len(source_inventory))
    copied_acceptance = []
    if acceptance_dir:
        base = Path(acceptance_dir)
        # Explicit audit artifacts only; never include .env, sessions, cookies or login stores.
        for pattern in ('collection-diagnosis.json','collection-diagnosis.md','diagnosis-baseline.json',
                        'unresolved-ledger-audit.json','raw-baseline.json','runtime-process-check.json',
                        '*-tests.json','regression-tests.json','tool-primary-evidence-*.json',
                        'tool-ingestion-*.json','additional-real-http-reads.json','neuroxess-real-http-read.json',
                        'final-*.json','final-*.md'):
            for original in sorted(base.glob(pattern)):
                if not original.is_file() or original.name in copied_acceptance:
                    continue
                name = 'acceptance/'+original.name
                if original.suffix.lower()=='.json':
                    write_json(name, json.loads(original.read_text('utf-8-sig')))
                else:
                    target=package/name;target.parent.mkdir(parents=True,exist_ok=True)
                    target.write_text(clean_string(original.read_text('utf-8-sig')),'utf-8');register(target,'markdown',original=original)
                copied_acceptance.append(original.name)
    summary = {'exporter_version':VERSION, 'cutoff_at':data['cutoff_at'], 'campaign':run,
      'totals':{name:len(items) for name,items in collections.items()},
      'claim_states':dict(Counter(c['status'] for c in claims)),
      'entity_identity_states':dict(Counter(e['identity_status'] for e in entities)),
      'funding_states':dict(Counter(f['status'] for f in funding)),
      'correction_states':dict(Counter(c['status'] for c in data['quality_corrections'])),
      'corrections_completed_active':sum(c['status'] in ('APPLIED','APPLIED_TO_TRUSTED_LAYER') for c in data['quality_corrections']),
      'normalization_only_corrections':sum(c['status']=='NORMALIZATION_ONLY' for c in data['quality_corrections']),
      'trusted_fields_enriched_active':sum(c['status']=='ENRICHED_TRUSTED_FIELD' for c in data['quality_corrections']),
      'corrections_retracted_or_superseded':sum(c['status'].startswith(('RETRACTED','SUPERSEDED')) for c in data['quality_corrections']),
      'review_states':dict(Counter(r['status'] for r in data['human_review_tasks'])),
      'fully_verified_unique_funding_events':len(reports._unique_verified_funding(funding)),
      'stable_mapped_accounts':sum(bool(a['stable_id']) for a in accounts),
      'currently_corroborated_accounts':sum(a['identity_corroborated'] for a in accounts),
      'readiness':readiness,'read_only_snapshot_assertions':data.get('snapshot_assertions'),
      'source_modules_count':len(SOURCE_MODULES),'migration_files_count':len(migration_files),
      'safety':{'database_read_only':True,'external_requests':0,'raw_rows_mutated':0,'credentials_included':False},
      'delivery_status':'PARTIAL_UNLESS_ALL_REQUIRED_EVIDENCE_EXISTS',
      'notes':['所有计数由同一个数据库MVCC快照计算，非预填验收目标。','SOURCE_REPORTED不是独立核实；未找到证据不等于事实错误。',
        'months为本轮2025起窗口，frozen_months为原冻结窗口，原任务及范围没有重写。',
        'source/为明确列出的代码、测试及导出时全部migrations/*.sql；不包含环境、DSN、微信个人会话或Cookie。',
        'E保留RETRACTED/SUPERSEDED修订及其原值、拟修值和撤销状态；F完成数量只计算当前APPLIED/APPLIED_TO_TRUSTED_LAYER，撤销或被替代修订不计完成。',
        'NORMALIZATION_ONLY仅格式规范化，单列统计，不计实质纠错完成或待应用。']}
    write_json('summary.json',summary)
    index = {
      'A':{'title':'采集状态和真实障碍','files':['channels.json','host_holds.json','actual_runtime_logs.json'] + (['acceptance/collection-diagnosis.md'] if 'collection-diagnosis.md' in copied_acceptance else [])},
      'B':{'title':'账号身份与受限原因','files':['accounts.json','identity_observations.json','scope_members.json']},
      'C':{'title':'全部候选逐条实体复核','files':['entities.json','entities.csv','assessments.json']},
      'D':{'title':'全部融资逐条字段核查','files':['funding.json','funding.csv','field_claims.json','verification_sources.json']},
      'E':{'title':'修订对照与证据','files':['corrections.json','corrections.csv','decision_history.json','evidence.json']},
      'F':{'title':'实际数量、待核实及冲突','files':['summary.json','reviews.json','claims.csv']},
      'G':{'title':'真实运行与网络证据','files':['campaign_jobs.json','actual_runtime_logs.json','network_events.json','searches.json','verification_sources.json']},
      'H':{'title':'源码、迁移和测试','files':['source_inventory.json','source/']}}
    write_json('acceptance_index.json',{'run_id':data['selected_root_run_id'],'cutoff_at':data['cutoff_at'],'sections':index})
    text = ['# A–H 核验交付包','',f'数据库快照：{data["cutoff_at"]}；根批次：{data["selected_root_run_id"]}。',
      '', '所有JSON均导出完整数组，不受网页分页上限影响。`summary.json`为实际数量，`field_claims.json`为逐字段最新主张，历史主张及判定单独保留。',
      '', '此包是实际进度交付；未满足证据的记录保留原状态，不因导出完成变成已核实。原始表未被修改。','']
    for letter, section in index.items():
        text.append(f'- {letter}. {section["title"]}：'+ '；'.join('`'+p+'`' for p in section['files']))
    text += ['', '`manifest.json`列出全部数据、CSV、验收证据和源码的SHA256；`manifest.sha256`校验manifest本身。清单不递归记录自己及其校验文件。',
      'CSV使用UTF-8 BOM、标准引用及公式防护；完整嵌套证据以JSON为准。重复执行总是生成新的UTC时间戳目录，原报告和历史包保持原样。','']
    path=package/'INDEX.md';path.write_text('\n'.join(text),'utf-8');register(path,'markdown')
    manifest = {'format_version':1,'exporter_version':VERSION,'generated_at':datetime.now(timezone.utc).isoformat(),
      'database_cutoff_at':data['cutoff_at'],'root_run_id':data['selected_root_run_id'],
      'files':sorted(manifest_files,key=lambda r:r['path']), 'self_hash_file':'manifest.sha256',
      'manifest_and_self_hash_excluded_from_files':True}
    body=json.dumps(safe(manifest),ensure_ascii=False,indent=2,default=str).encode('utf-8')
    (package/'manifest.json').write_bytes(body)
    (package/'manifest.sha256').write_text(digest_bytes(body)+'  manifest.json\n','ascii')
    return {'package':str(package),'cutoff_at':data['cutoff_at'],'totals':summary['totals'],
            'files':len(manifest_files),'manifest_sha256':digest_bytes(body),'raw_rows_mutated':0,'external_requests':0}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id',required=True)
    parser.add_argument('--output-root',type=Path,default=ROOT/'deliveries'/'quality')
    parser.add_argument('--acceptance-dir',type=Path)
    parser.add_argument('--preflight',action='store_true',help='只读检查是否仍有未结束任务，不写交付包')
    args=parser.parse_args()
    snapshot=read_snapshot(args.run_id)
    result=preflight(snapshot) if args.preflight else export_snapshot(snapshot,args.output_root,args.acceptance_dir)
    print(json.dumps(safe(result),ensure_ascii=False,default=str))


if __name__=='__main__':
    main()

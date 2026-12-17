"""Operate and preserve the real data-quality reconstruction, never demo data."""
from __future__ import annotations
import argparse,hashlib,json,sys
from datetime import datetime,timezone,timedelta
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
BJ=timezone(timedelta(hours=8))


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()


def write(path,value):
    if path.exists():raise RuntimeError('既有核验记录保留，请使用新文件名')
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),encoding='utf-8')


def audit():
    folder=ROOT/'acceptance'/('quality-rebuild-'+datetime.now(BJ).strftime('%Y%m%d-%H%M%S'))
    folder.mkdir(parents=True)
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        def rows(sql,args=()):return conn.execute(sql,args).fetchall()
        raw={name:rows('SELECT * FROM '+name+' ORDER BY id') for name in ('companies','funding_events','facts')}
        snapshots={name:{r['id']:digest(r) for r in data} for name,data in raw.items()}
        counts={name:len(data) for name,data in raw.items()}
        counts.update(rows('''SELECT
            (SELECT count(*) FROM scope_members) AS frozen_members,
            (SELECT count(DISTINCT subject) FROM scope_members) AS distinct_subject_names,
            (SELECT count(*) FROM scope_members WHERE stable_id<>'') AS members_with_stable_id,
            (SELECT count(DISTINCT stable_id) FROM scope_members WHERE stable_id<>'') AS distinct_stable_ids,
            (SELECT count(*) FROM history_coverage) AS account_months,
            (SELECT count(*) FROM articles WHERE duplicate_of IS NULL) AS unique_articles,
            (SELECT count(*) FROM facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version
                WHERE f.active AND a.duplicate_of IS NULL) AS current_facts,
            (SELECT count(*) FROM companies c WHERE EXISTS(SELECT 1 FROM facts f JOIN articles a ON a.id=f.article_id
                AND a.version=f.article_version WHERE f.active AND a.duplicate_of IS NULL AND f.track='startup' AND f.entity_name=c.name)) AS visible_candidates,
            (SELECT count(*) FROM facts WHERE category='funding') AS raw_funding_facts,
            (SELECT count(*) FROM facts WHERE field='funding_event') AS raw_funding_event_facts,
            (SELECT count(*) FROM facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version
                WHERE f.active AND a.duplicate_of IS NULL AND f.field='funding_event') AS current_funding_event_facts''')[0])
        metrics={
            'source_registry':rows('SELECT kind,enabled,count(*) AS n FROM sources GROUP BY kind,enabled'),
            'identities':rows('SELECT identity_status,count(*) AS n FROM scope_members GROUP BY identity_status'),
            'identity_observations':rows('SELECT state,request_sent,count(*) AS n FROM source_identity_observations GROUP BY state,request_sent'),
            'months':rows('SELECT status,count(*) AS n FROM history_coverage GROUP BY status'),
            'articles':rows('SELECT source_kind,integrity_status,analysis_allowed,count(*) AS n FROM articles WHERE duplicate_of IS NULL GROUP BY source_kind,integrity_status,analysis_allowed'),
            'facts_verification':rows('SELECT verification_status,count(*) AS n FROM facts GROUP BY verification_status'),
            'jobs':rows('SELECT kind,status,business_state,blocked_state,count(*) AS n FROM jobs GROUP BY kind,status,business_state,blocked_state'),
            'stale_running':rows("SELECT id,kind,lease_until FROM jobs WHERE status='running' AND lease_until<now()"),
            'duplicate_dedupe_keys':rows('SELECT dedupe_key,count(*) AS n FROM jobs GROUP BY dedupe_key HAVING count(*)>1'),
            'current_funding':rows('''SELECT f.*,a.title,a.url,a.published_at,a.integrity_status FROM facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version
                WHERE f.active AND a.duplicate_of IS NULL AND f.field='funding_event' ORDER BY f.id'''),
        }
        contexts=rows('''SELECT c.id AS company_id,c.name,f.id AS fact_id,f.field,f.value,f.quote,f.paragraph_id,
            f.article_id,f.article_version,a.url,a.title,a.published_at,a.document->'paragraphs' AS paragraphs
            FROM companies c LEFT JOIN facts f ON f.entity_name=c.name
            LEFT JOIN articles a ON a.id=f.article_id ORDER BY c.id,f.id''')
        history=rows("SELECT id,kind,payload FROM jobs WHERE kind IN ('history_backfill','history_month','scope_incremental') ORDER BY id")
        ledger=rows('''SELECT status,blocked_state,count(*) AS n FROM jobs
            WHERE status NOT IN ('completed') GROUP BY status,blocked_state''')
        frozen=rows('SELECT version_id,historical_start,historical_end,incremental_start FROM scope_versions')
    write(folder/'raw-baseline.json',{'observed_at':datetime.now(BJ).isoformat(),'raw_hashes':snapshots,
        'raw':raw,'original_history_jobs':history,'source_scopes':frozen,'no_external_requests':True})
    write(folder/'diagnosis-baseline.json',{'observed_at':datetime.now(BJ).isoformat(),'counts':counts,
        'metrics':metrics,'ledger':ledger,'entity_contexts':contexts,'requested_window':{
            'start':'2025-01-01T00:00:00+08:00','end':datetime.now(BJ).isoformat(),
            'original_frozen_scope_unchanged':True},'no_credentials_logged':True})
    print(json.dumps({'run_dir':str(folder),'counts':counts,
        'raw_preserved':True,'history_checkpoints':len(history)},ensure_ascii=False,default=str))


def migrate(folder):
    db.migrate()
    from wi_channels import ensure_channels
    ensure_channels()
    import wi_delivery
    from collections import Counter
    exceptions=wi_delivery.exceptions()
    keys=[digest({k:r.get(k) for k in ('kind','account_id','month','article_id','fact_id','url','channel_id','host')}) for r in exceptions]
    result={'observed_at':datetime.now(BJ).isoformat(),'exception_rows':len(exceptions),
            'by_kind':dict(Counter(r.get('kind') for r in exceptions)),
            'identical_exception_key_duplicates':len(keys)-len(set(keys)),
            'overlap_warning':'账号、月份、文章、字段和通道缺口会重叠，不能把台账条数当唯一失败账号或文章数量',
            'exceptions':exceptions}
    write(folder/'unresolved-ledger-audit.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='exceptions'},ensure_ascii=False))


def start(folder):
    from wi_verification import start_quality_run
    if (folder/'run.json').exists():raise RuntimeError('本轮已建持久核验任务，不能重复种全量批次')
    result=start_quality_run(window_start='2025-01-01T00:00:00+08:00')
    write(folder/'run.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='job_ids'},ensure_ascii=False))


def ingest(folder,manifest='tool-primary-evidence-1.json',reconcile=True):
    import wi_verification as verify
    rid=json.loads((folder/'run.json').read_text('utf-8'))['run_id']
    path=(folder/manifest).resolve()
    if not path.is_relative_to(folder):raise ValueError('证据清单必须位于本轮目录')
    result=verify.import_tool_evidence(rid,path)
    if reconcile:result['reconciliation']=verify.reconcile_run(rid)
    write(folder/('tool-ingestion-'+datetime.now(BJ).strftime('%H%M%S')+'.json'),result)
    print(json.dumps(result,ensure_ascii=False,default=str)[:4000])


def verify(folder):
    from wi_channels import status_rows
    raw=json.loads((folder/'raw-baseline.json').read_text('utf-8'))
    preservation={}
    for name,hashes in raw['raw_hashes'].items():
        rows=db.rows('SELECT * FROM '+name+' WHERE id=ANY(%s)',(list(hashes),))
        changed=[r['id'] for r in rows if digest(r)!=hashes[r['id']]]
        preservation[name]={'original_count':len(hashes),'present':len(rows),'changed_ids':changed,
                            'all_original_values_preserved':len(rows)==len(hashes) and not changed}
    history=db.rows('SELECT id,payload FROM jobs WHERE id=ANY(%s)',([r['id'] for r in raw['original_history_jobs']],))
    original={r['id']:r['payload'] for r in raw['original_history_jobs']}
    checkpoints=len(history)==len(original) and all(r['payload']==original[r['id']] for r in history)
    rid=json.loads((folder/'run.json').read_text('utf-8'))['run_id']
    results={name:db.rows('SELECT * FROM '+name+' WHERE run_id=%s',(rid,)) for name in
        ('entity_assessments','verification_claims','verification_searches','verification_sources',
         'verification_evidence','verified_funding_events','quality_corrections','human_review_tasks')}
    from collections import Counter
    result={'observed_at':datetime.now(BJ).isoformat(),'run':db.one('SELECT * FROM quality_runs WHERE id=%s',(rid,)),
        'raw_preservation':preservation,'history_checkpoints_preserved':checkpoints,
        'results':results,'channels':status_rows(),
        'jobs':db.rows("SELECT id,kind,status,channel_id,blocked_state,network_attempts,error,result,created_at,updated_at FROM jobs WHERE payload->>'run_id'=%s ORDER BY created_at",(rid,))}
    from continue_channel_repair import write as preserve_write
    preserve_write(folder/'actual-quality-results.json',result)
    print(json.dumps({'run_id':rid,'run_status':result['run']['status'],'raw_preserved':preservation,
        'history_checkpoints_preserved':checkpoints,
        'entities':dict(Counter(r['identity_status'] for r in results['entity_assessments'])),
        'claims':dict(Counter(r['status'] for r in results['verification_claims'])),
        'searches':dict(Counter(r['status'] for r in results['verification_searches'])),
        'source_reads':dict(Counter(r['access_status'] for r in results['verification_sources'])),
        'jobs':dict(Counter(r['status'] for r in result['jobs']))},ensure_ascii=False,default=str))


def seed_revalidation(folder,record_ids=None):
    """Replay actual saved evidence in durable offline jobs, never re-request it."""
    import wi_verification as verification
    if not hasattr(verification,'validate_evidence') and 'revalidation_only' not in (ROOT/'wi_verification.py').read_text('utf-8'):
        raise RuntimeError('必须先部署离线证据重验模式')
    rid=json.loads((folder/'run.json').read_text('utf-8'))['run_id']
    prefix='quality-revalidate:'+rid+':'+verification.VERSION+':'
    added=[]
    with db.connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('seed-revalidation:'+rid,))
        if conn.execute("SELECT 1 FROM jobs WHERE payload->>'run_id'=%s AND status IN ('running','queued','retry_wait') LIMIT 1",(rid,)).fetchone():
            raise RuntimeError('先让已有质量任务结束，避免重复批次')
        claims=conn.execute('''SELECT record_type,raw_record_id,array_agg(id ORDER BY field) AS claim_ids
            FROM verification_claims WHERE run_id=%s GROUP BY record_type,raw_record_id''',(rid,)).fetchall()
        if record_ids:
            requested=set(record_ids)
            claims=[row for row in claims if row['raw_record_id'] in requested]
            if {row['raw_record_id'] for row in claims}!=requested:raise ValueError('存在不属于本轮的目标记录')
        for row in claims:
            payload={**row,'run_id':rid,'channel_id':'local_processing','revalidation_only':True,
                     'revalidation_version':verification.VERSION}
            job=conn.execute('''INSERT INTO jobs(id,kind,payload,dedupe_key,channel_id)
                VALUES(%s,%s,%s,%s,'local_processing') ON CONFLICT(dedupe_key) DO NOTHING RETURNING id''',
                (db.uid(),'quality_entity' if row['record_type']=='company' else 'quality_funding',
                 db.Jsonb(payload),prefix+row['record_type']+':'+row['raw_record_id'])).fetchone()
            if job:added.append(job['id'])
        if added:
            conn.execute("UPDATE quality_runs SET status='RUNNING',finished_at=NULL,parameters=parameters || %s WHERE id=%s",
                         (db.Jsonb({'revalidation_version':verification.VERSION,'revalidation_mode':'saved_evidence_only'}),rid))
    result={'run_id':rid,'agent_version':verification.VERSION,'queued_offline_jobs':len(added),
            'job_ids':added,'network_calls_from_seed':0,'raw_changes':0,'original_job_payloads_unchanged':True,
            'observed_at':datetime.now(BJ).isoformat()}
    from continue_channel_repair import write as preserve_write
    preserve_write(folder/('durable-revalidation-'+verification.VERSION+'.json'),result)
    verification.refresh_run(rid)
    print(json.dumps({k:v for k,v in result.items() if k!='job_ids'},ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('mode',choices=['audit','migrate','start','ingest','import-only','verify','reconcile','seed-revalidation'])
    parser.add_argument('--run-dir',type=Path);parser.add_argument('--manifest',default='tool-primary-evidence-1.json')
    parser.add_argument('--raw-record-id',action='append');args=parser.parse_args()
    if args.mode=='audit':audit()
    else:
        folder=args.run_dir.resolve()
        if not folder.is_relative_to((ROOT/'acceptance').resolve()) or not (folder/'raw-baseline.json').is_file():
            raise ValueError('必须使用已有完整原始数据基线的本轮目录')
        if args.mode in ('ingest','import-only'):ingest(folder,args.manifest,args.mode=='ingest')
        elif args.mode=='reconcile':
            from wi_verification import reconcile_run
            print(json.dumps(reconcile_run(json.loads((folder/'run.json').read_text('utf-8'))['run_id']),ensure_ascii=False))
        elif args.mode=='seed-revalidation':seed_revalidation(folder,args.raw_record_id)
        else:{'migrate':migrate,'start':start,'verify':verify}[args.mode](folder)

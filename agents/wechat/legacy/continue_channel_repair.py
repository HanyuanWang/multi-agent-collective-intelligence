"""Run the real persistent official fallback, preserving prior repair evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
import wi_db as db

BJ = timezone(timedelta(hours=8))


def write(path, value):
    text=json.dumps(value, ensure_ascii=False, indent=2, default=str)
    if path.exists():
        if path.read_text('utf-8')==text:return
        archive=path.parent/'observation-history'
        archive.mkdir(exist_ok=True)
        shutil.copy2(path,archive/(path.stem+'-'+datetime.now(BJ).strftime('%H%M%S%f')+path.suffix))
    path.write_text(text, encoding='utf-8')


def checkpoints():
    records = db.rows("SELECT id,kind,payload FROM jobs WHERE kind IN ('history_backfill','history_month','scope_incremental')")
    return {row['id']: {'kind': row['kind'], 'payload_sha256': hashlib.sha256(
        json.dumps(row['payload'], sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest(),
        'checkpoint': row['payload']} for row in records}


def observe():
    from wi_channels import status_rows, sanitize
    import wi_weread
    runtime = wi_weread._runtime()
    login = runtime.CredentialStore(runtime.DATA / 'credentials.json').status()
    return {
        'observed_at': datetime.now(BJ).isoformat(),
        'channels': status_rows(),
        'login': {key: login.get(key) for key in ('configured', 'web_ready', 'updated_at')},
        'weread_hold': wi_weread._read(wi_weread.STATE / 'request_pause.json'),
        'queue': db.rows('''SELECT kind,status,blocked_state,count(*) AS n FROM jobs
            GROUP BY kind,status,blocked_state ORDER BY kind,status'''),
        'claimable_jobs': db.one("""SELECT count(*) AS n FROM jobs WHERE status IN ('queued','retry_wait')
            AND NOT paused AND available_at<=now() AND attempts<max_attempts""")['n'],
        'unclaimable_exhausted_queued': db.rows("""SELECT id,kind,attempts,max_attempts,network_attempts FROM jobs
            WHERE status IN ('queued','retry_wait') AND NOT paused AND attempts>=max_attempts"""),
        'article_states': db.rows('''SELECT source_kind,integrity_status,count(*) AS n FROM articles
            WHERE duplicate_of IS NULL GROUP BY source_kind,integrity_status'''),
        'coverage': db.rows('SELECT status,count(*) AS n FROM history_coverage GROUP BY status'),
        'unprocessed_directory': db.rows('''SELECT acquisition_channel,content_status,processing_status,
            count(*) AS n FROM directory_articles WHERE processing_status NOT IN ('COMPLETED','UNRELATED')
            GROUP BY acquisition_channel,content_status,processing_status'''),
        'jobs_with_missing_articles': db.one('''SELECT count(*) AS n FROM directory_articles
            WHERE article_id IS NULL''')['n'],
        'source_configuration': db.rows('SELECT kind,enabled,count(*) AS n FROM sources GROUP BY kind,enabled'),
        'network_attempt_totals': db.rows('SELECT channel_id,sum(network_attempts) AS attempts FROM jobs GROUP BY channel_id'),
        'recent_error_evidence': sanitize(db.rows("""SELECT id,level,job_id,message,created_at FROM logs
            WHERE level IN ('error','warning') ORDER BY created_at DESC LIMIT 12""")),
        'frontend_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                            for p in (ROOT / 'web').iterdir() if p.is_file()},
    }


def baseline():
    folder = ROOT / 'acceptance' / ('channel-repair-followup-' + datetime.now(BJ).strftime('%Y%m%d-%H%M%S'))
    folder.mkdir(parents=True)
    write(folder / 'before.json', {'state': observe(), 'checkpoints': checkpoints()})
    print(json.dumps({'run_dir': str(folder), 'before_saved': True}, ensure_ascii=False))


def seed(folder):
    from wi_official_fallback import seed_snapshot_jobs
    from wi_channels import resume_eligible_jobs
    result = {'observed_at': datetime.now(BJ).isoformat(),
              'priority_seed': seed_snapshot_jobs(account_id='5cbeadadc32e59b9f53ddb5444a52972'),
              'seed': seed_snapshot_jobs(),
              'resume': resume_eligible_jobs(1000), 'wechat_rechecks_sent': 0}
    write(folder / 'actual-dispatch.json', result)
    print(json.dumps({'observed_at':result['observed_at'],
                      'priority_jobs':result['priority_seed']['queued'],
                      'other_snapshot_jobs':result['seed']['queued'],
                      'resumed_jobs':result['resume']['resumed'],
                      'wechat_rechecks_sent':0}, ensure_ascii=False, default=str))


def verify(folder):
    before = json.loads((folder / 'before.json').read_text('utf-8'))
    since = before['state']['observed_at']
    now_checkpoints = checkpoints()
    changed = [key for key, value in before['checkpoints'].items()
               if now_checkpoints.get(key, {}).get('payload_sha256') != value['payload_sha256']]
    jobs = db.rows('''SELECT id,kind,status,business_state,payload->>'directory_id' AS directory_id,
        payload->>'account_id' AS account_id,payload->>'offset' AS offset,payload->>'snapshot_sha256' AS snapshot_sha256,
        payload->>'snapshot_article_id' AS snapshot_article_id,channel_id,channel_scope,blocked_state,blocked_condition,
        resume_after,attempts,max_attempts,network_attempts,result,error,created_at,updated_at
        FROM jobs WHERE created_at>=%s ORDER BY created_at''', (since,))
    bodies = db.rows('''SELECT j.id AS job_id,j.network_attempts,j.status,j.result,a.id AS article_id,a.title,
        a.url,a.source_kind,a.published_at,a.integrity_status,a.version,a.analysis_allowed,
        length(a.document->>'markdown') AS characters,jsonb_array_length(a.document->'paragraphs') AS paragraphs,
        COALESCE(a.document->>'acquisition_method',a.document->'metadata'->>'provider') AS acquisition_method,
        a.document->'metadata' AS acquisition_metadata,
        a.collected_at,a.last_checked_at,d.id AS directory_id,d.account_id,d.temporal_class,
        d.acquisition_channel,d.storage_authorized,d.permission_reason,d.raw_metadata
        FROM jobs j JOIN articles a ON a.id=j.result->>'article_id'
        LEFT JOIN directory_articles d ON d.id=j.payload->>'directory_id'
        WHERE j.created_at>=%s AND j.kind IN ('acquire','document','extract','import') ORDER BY j.created_at''', (since,))
    for row in bodies:
        if not row['analysis_allowed']:
            continue
        document = db.one('SELECT document FROM articles WHERE id=%s', (row['article_id'],))
        write(folder / ('actual-body-' + row['article_id'] + '.json'), document['document'])
    result = {'state': observe(), 'original_checkpoint_count': len(before['checkpoints']),
              'original_checkpoint_payloads_unchanged': not changed, 'changed_checkpoint_ids': changed,
              'jobs_created_this_run': jobs, 'actual_body_results': bodies,
              'new_network_attempts_by_channel': db.rows('''SELECT channel_id,count(*) AS jobs,
                  sum(network_attempts) AS attempts FROM jobs WHERE created_at>=%s
                  GROUP BY channel_id''', (since,)),
              'actual_http_events': db.rows('''SELECT id,channel_id,host,state,evidence,created_at FROM channel_events
                  WHERE created_at>=%s AND evidence ? 'http_status' ORDER BY created_at''', (since,)),
              'all_network_attempts_at_cutoff': db.rows('''SELECT channel_id,sum(network_attempts) AS attempts
                  FROM jobs GROUP BY channel_id'''),
              'history_full_scope_complete': False, 'independent_quality_verified': False}
    write(folder / 'after.json', result)
    print(json.dumps({'run_dir': str(folder), 'checkpoint_count': len(before['checkpoints']),
        'checkpoints_unchanged': not changed, 'new_jobs': len(jobs),
        'new_body_receipts': len(bodies),
        'text_complete_receipts': sum(bool(r['analysis_allowed']) and r['result'].get('text_complete') is True for r in bodies),
        'fully_verified_receipts': sum(r['integrity_status'] == 'FULL_VERIFIED' for r in bodies),
        'new_unique_text_articles': len({r['article_id'] for r in bodies if r['analysis_allowed']
                                        and r['result'].get('text_complete') is True
                                        and r['collected_at']>=datetime.fromisoformat(since)}),
        'channels': [{k: c.get(k) for k in ('channel_id','state','used_today','remaining','retry_at')}
                     for c in result['state']['channels']]}, ensure_ascii=False, default=str))


def recover_local_discovery(folder):
    """After a verified backend stop, retain partially registered local pages.

    The saved candidate list, hashes, offset and body jobs are unchanged. All
    directory writes and body enqueue keys are idempotent on the next execution.
    No network job is touched and no new service quota is created.
    """
    rows=db.rows("""UPDATE jobs SET status='retry_wait',business_state='RUNNING',
        attempts=GREATEST(0,attempts-1),available_at=now(),worker_token=NULL,lease_until=NULL,
        error='后台修复重载：恢复已保存的本地候选名单和分页断点，未丢弃已入队正文',updated_at=now()
        WHERE status='running' AND kind='official_snapshot_discover' AND channel_id='local_processing'
        RETURNING id,payload,network_attempts""")
    write(folder / ('local-reload-checkpoints-'+datetime.now(BJ).strftime('%H%M%S')+'.json'),
          {'observed_at':datetime.now(BJ).isoformat(),'preserved_jobs':rows,'network_jobs_changed':False})
    print(json.dumps({'local_discovery_recovered':len(rows),'network_jobs_changed':False}))


def check_reload(folder):
    rows=db.rows("SELECT id,kind,channel_id,network_attempts FROM jobs WHERE status='running'")
    if any(row['kind']!='official_snapshot_discover' or row['channel_id']!='local_processing' for row in rows):
        raise RuntimeError('正在执行网络或非目录任务，保留当前服务并等待完成')
    print(json.dumps({'reload_safe_local_only':True,'running_jobs':rows},ensure_ascii=False))


def correct_catalogs(folder):
    from wi_recovery import revalidate_stored_indexes
    result=revalidate_stored_indexes()
    write(folder / 'catalog-integrity-corrections.json',result)
    print(json.dumps({'catalogs_corrected':len(result['corrected']),
                      'old_versions_preserved':result['old_versions_preserved'],'network_requests':0}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['baseline','seed','verify','recover-local-discovery','check-reload','correct-catalogs'])
    parser.add_argument('--run-dir', type=Path)
    args = parser.parse_args()
    if args.mode == 'baseline':
        baseline()
    else:
        folder = args.run_dir.resolve()
        if not folder.is_relative_to((ROOT / 'acceptance').resolve()) or not (folder / 'before.json').is_file():
            raise ValueError('必须使用本轮独立验收目录，保留原始证据')
        {'seed': seed, 'verify': verify, 'recover-local-discovery':recover_local_discovery,
         'check-reload':check_reload,'correct-catalogs':correct_catalogs}[args.mode](folder)

"""Back up and promote existing official-tail normalization without resuming jobs.

Only payload.priority changes. Running/locked/paused work and all checkpoints,
source records, errors, retry counts and due times remain untouched.
"""
import gzip,hashlib,io,json,os,uuid
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
from .storage_paths import stored_path
from psycopg.types.json import Jsonb
from . import store

ELIGIBLE=('queued','retry_wait','budget_wait')
PRIORITY='bulk_bootstrap'
TARGET_START='2024-11-03'
TARGET_END='2026-11-02'


def _backup(directory,document):
    directory=stored_path(directory).resolve();directory.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    path=directory/('official-tail-priority-before-'+stamp+'-'+uuid.uuid4().hex[:8]+'.json.gz')
    with path.open('xb') as raw:
        with gzip.GzipFile(fileobj=raw,mode='wb',compresslevel=1,mtime=0) as compressed:
            text=io.TextIOWrapper(compressed,encoding='utf-8')
            json.dump(document,text,ensure_ascii=False,separators=(',',':'),default=str)
            text.flush();text.detach()
        raw.flush();os.fsync(raw.fileno())
    sha=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1048576),b''):sha.update(block)
    # Read the complete gzip to verify its CRC before mutating any database row.
    uncompressed=0
    with gzip.open(path,'rb') as stream:
        for block in iter(lambda:stream.read(1048576),b''):uncompressed+=len(block)
    return {'path':str(path),'sha256':sha.hexdigest(),'compressed_bytes':path.stat().st_size,
            'uncompressed_bytes':uncompressed,'task_rows':len(document['task_rows'])}


def prioritize(campaign_id=None,backup_directory=None):
    report={'checked_at':store.timestamp(),'changed_tasks':0,'backup':None,'priority':PRIORITY,
      'states_cursors_retries_errors_due_times_preserved':True,'force_changed':False,'user_pauses_resumed':False}
    directory=backup_directory or store.ROOT/'data/acceptance/tail-priority-backups'
    with store.connection() as conn:
        conn.execute("SET LOCAL lock_timeout='2s'")
        conn.execute("SET LOCAL statement_timeout='30s'")
        lock=conn.execute('SELECT pg_try_advisory_xact_lock(1879002041) AS acquired').fetchone()
        if not lock['acquired']:raise RuntimeError('Another tail-priority backup transaction is active')
        campaign=conn.execute('''SELECT * FROM historical_campaigns WHERE (%s::text IS NULL OR id=%s)
          AND (%s::text IS NOT NULL OR (target_start=%s::date AND target_end=%s::date))
          ORDER BY created_at DESC LIMIT 1''',(campaign_id,campaign_id,campaign_id,TARGET_START,TARGET_END)).fetchone()
        if not campaign:raise ValueError('An existing historical campaign is required')
        snapshot_id=campaign['config'].get('bulk_bootstrap_asset')
        if not snapshot_id:raise ValueError('The campaign has no selected official snapshot/tail mapping')
        mapping=conn.execute('SELECT * FROM snapshot_oai_tails WHERE campaign_id=%s AND snapshot_id=%s ORDER BY category',
                             (campaign['id'],snapshot_id)).fetchall()
        tail_ids=[row['partition_id'] for row in mapping]
        if not tail_ids:raise ValueError('No mapped official tail partitions')
        partitions=conn.execute('SELECT * FROM historical_partitions WHERE id=ANY(%s) ORDER BY id',(tail_ids,)).fetchall()
        wanted=list(dict.fromkeys(campaign['config'].get('core',[])+campaign['config'].get('cross',[])+campaign['config'].get('science',[])))
        if wanted and set(wanted)!={row['category'] for row in mapping}:
            raise ValueError('Mapped official tail categories differ from the selected campaign')
        if len(partitions)!=len(tail_ids) or any(row['state']!='completed' or not row['pagination_complete'] or row['parse_failures'] for row in partitions):
            raise ValueError('All selected source-tail partitions must have clean completed pagination before promotion')
        tasks=conn.execute('''WITH affected AS (
          SELECT q.id FROM pipeline_queue q WHERE q.role='normalization' AND q.payload->>'partition_id'=ANY(%s)
          UNION SELECT q.id FROM harvest_pages p JOIN pipeline_queue q ON q.payload->>'page_id'=p.id
             AND q.role='normalization' WHERE p.partition_id=ANY(%s))
          SELECT q.* FROM affected a JOIN pipeline_queue q ON q.id=a.id WHERE q.state<>'completed' ORDER BY q.id''',
          (tail_ids,tail_ids)).fetchall()
        page_partitions={row['id']:row['partition_id'] for row in conn.execute('SELECT id,partition_id FROM harvest_pages WHERE partition_id=ANY(%s)',(tail_ids,))}
        job_ids=set(tail_ids)
        for task in tasks:
            job_ids.add(task['id'])
            for field in ('job_id','partition_id'):
                if isinstance(task['payload'].get(field),str):job_ids.add(task['payload'][field])
        jobs=conn.execute('SELECT * FROM research_jobs WHERE id=ANY(%s)',(sorted(job_ids),)).fetchall()
        paused={row['id'] for row in jobs if row['status'] in ('paused','cancelled') or row['requested_action'] in ('pause','cancel')}
        eligible=[];skip=Counter()
        for task in tasks:
            linked={task['id'],task['payload'].get('job_id'),task['payload'].get('partition_id'),page_partitions.get(task['payload'].get('page_id'))}
            if task['state']=='running':skip['running']+=1
            elif task['state'] not in ELIGIBLE:skip['state_not_eligible']+=1
            elif linked&paused:skip['paused_or_cancelled_job']+=1
            elif task['payload'].get('priority')==PRIORITY:skip['already_priority']+=1
            else:eligible.append(task['id'])
        report.update(campaign_id=campaign['id'],snapshot_id=snapshot_id,mapped_tail_partitions=len(mapping),
          observed_noncompleted_tasks=len(tasks),observed_states=dict(Counter(task['state'] for task in tasks)),skipped=dict(skip))
        if not eligible:return report
        locked=conn.execute('''SELECT * FROM pipeline_queue WHERE id=ANY(%s) AND state=ANY(%s)
          AND payload->>'priority' IS DISTINCT FROM %s ORDER BY id FOR UPDATE SKIP LOCKED''',
          (eligible,list(ELIGIBLE),PRIORITY)).fetchall()
        report['skipped']['locked_or_changed']=len(eligible)-len(locked)
        if not locked:return report
        pages=conn.execute('SELECT * FROM harvest_pages WHERE partition_id=ANY(%s) ORDER BY partition_id,acquired_at,id',(tail_ids,)).fetchall()
        backup=_backup(directory,{'schema_version':'official-tail-priority-backup-1','created_at':store.timestamp(),
          'operation':'Only merge payload.priority=bulk_bootstrap into the listed locked pending tasks',
          'campaign':campaign,'tail_mapping':mapping,'source_partitions':partitions,'source_harvest_pages':pages,
          'linked_research_jobs':jobs,'task_rows':locked,
          'boundary':'Complete original queue rows and source/checkpoint receipts. Source raw files remain at their original recorded paths.'})
        report['backup']=backup
        ids=[row['id'] for row in locked]
        changed=conn.execute('''UPDATE pipeline_queue SET payload=payload||%s WHERE id=ANY(%s)
          AND state=ANY(%s) RETURNING *''',(Jsonb({'priority':PRIORITY}),ids,list(ELIGIBLE))).fetchall()
        before={row['id']:row for row in locked};after={row['id']:row for row in changed}
        if set(before)!=set(after):raise RuntimeError('The locked task set changed; priority update rolled back')
        for qid,original in before.items():
            expected=dict(original,payload=dict(original['payload'],priority=PRIORITY))
            if expected!=after[qid]:raise RuntimeError('A field other than payload.priority changed; update rolled back')
        report['changed_tasks']=len(changed)
        report['changed_states']=dict(Counter(row['state'] for row in changed))
    return report

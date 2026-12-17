"""Durable, bounded research pipeline; one active worker per database."""
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from psycopg.types.json import Jsonb
from . import store

LOG = logging.getLogger(__name__)
_CLAIM_COUNTER = 0
# Durable queue identity establishes ownership even if an old legacy claim
# overwrote research_jobs.processing_role. A role string alone is insufficient.
NATIVE_TASK_EXCLUSION = """NOT EXISTS(SELECT 1 FROM pipeline_queue native_queue WHERE native_queue.id=j.id)
    AND NOT EXISTS(SELECT 1 FROM historical_partitions native_partition WHERE native_partition.id=j.id)"""


def native_owned(job_id):
    return bool(store.one("""SELECT EXISTS(SELECT 1 FROM pipeline_queue WHERE id=%s)
        OR EXISTS(SELECT 1 FROM historical_partitions WHERE id=%s) native_owned""",(job_id,job_id))['native_owned'])


def recover_legacy_running():
    # The legacy singleton proves ownership only of legacy jobs. Native workers
    # have independent advisory locks and retain their own status and actions.
    return store.one("""UPDATE research_jobs j SET status=CASE requested_action WHEN 'pause' THEN 'paused'
        WHEN 'cancel' THEN 'cancelled' ELSE 'queued' END,requested_action=NULL,updated_at=now()
        WHERE status='running' AND """+NATIVE_TASK_EXCLUSION+" RETURNING id")


def pulse_legacy_running():
    return store.one("UPDATE research_jobs j SET heartbeat=now() WHERE status='running' AND "+NATIVE_TASK_EXCLUSION+" RETURNING id")


def finish(job_id, status, error=None, delay=0):
    row = store.one('''UPDATE research_jobs SET status=%s,error=%s,requested_action=NULL,
        next_run_at=now()+(%s * interval '1 second'),updated_at=now() WHERE id=%s RETURNING scope''',
        (status, Jsonb(error) if error else None, delay, job_id))
    if row and row['scope'].get('monitor_id'):
        store.one('UPDATE monitor_runs SET status=%s WHERE id=%s RETURNING id', (status, job_id))


def _defer_provider_wait(job_id, error, delay):
    # Control actions can arrive while acquisition or checkpointing is active.
    # Resolve them atomically with deferral so a wait never erases a pause/cancel.
    controlled="requested_action IN ('pause','cancel') OR status IN ('paused','cancelled')"
    return store.one("""UPDATE research_jobs SET status=CASE
        WHEN requested_action='pause' THEN 'paused'
        WHEN requested_action='cancel' THEN 'cancelled'
        WHEN status IN ('paused','cancelled') THEN status ELSE 'retry_wait' END,
        error=CASE WHEN """+controlled+""" THEN error ELSE %s END,
        requested_action=CASE WHEN requested_action IN ('pause','cancel') THEN NULL ELSE requested_action END,
        next_run_at=CASE WHEN """+controlled+""" THEN next_run_at
            ELSE now()+(%s * interval '1 second') END,
        updated_at=now() WHERE id=%s RETURNING status""",(Jsonb(error),delay,job_id))


def claim(role='legacy'):
    global _CLAIM_COUNTER
    _CLAIM_COUNTER += 1
    # Reserve every fifth dispatch for already selected fulltext work. Large
    # organization baselines must not indefinitely starve a research question.
    deep_turn = _CLAIM_COUNTER % 5 == 0
    from .monitor_store import schedule_due
    schedule_due()
    role_filter={
       'incremental':"(scope ? 'monitor_id' OR mode='continuous') AND scope->>'provider' NOT LIKE 'github%%'",
       'github':"scope->>'provider' LIKE 'github%%'",
       'fulltext':"NOT(scope ? 'monitor_id') AND mode<>'continuous' AND scope->>'provider' NOT LIKE 'github%%'"
    }.get(role,'true')
    with store.connection() as conn:
        conn.execute("""UPDATE research_jobs j SET status='queued',next_run_at=now(),error=NULL
            WHERE status='paused' AND error->>'code'='budget_boundary' AND """+role_filter+"""
            AND NOT EXISTS(SELECT 1 FROM job_events e WHERE e.job_id=j.id AND e.status='pause' AND e.created_at>=j.updated_at) AND """+NATIVE_TASK_EXCLUSION)
        row = conn.execute("""SELECT j.* FROM research_jobs j WHERE status IN ('queued','retry_wait','scheduled')
            AND next_run_at<=now() AND """+role_filter+" AND "+NATIVE_TASK_EXCLUSION+""" ORDER BY CASE WHEN mode='on_demand' THEN 0
            WHEN scope ? 'monitor_id' THEN CASE WHEN %s THEN 2 ELSE 1 END
            WHEN mode='backfill' THEN CASE WHEN %s THEN 1 ELSE 2 END ELSE 3 END,
            next_run_at,created_at FOR UPDATE SKIP LOCKED LIMIT 1""", (deep_turn, deep_turn)).fetchone()
        if row:
            conn.execute("UPDATE research_jobs SET status='running',processing_role=%s,claimed_by=%s,started_at=COALESCE(started_at,now()),heartbeat=now(),updated_at=now() WHERE id=%s", (role,str(__import__('os').getpid()),row['id']))
        return row


def run_job(job, stop=None):
    if native_owned(job['id']):
        LOG.warning('Legacy runner refused native-owned research job %s',job['id'])
        return
    if job['scope'].get('monitor_id'):
        from .monitoring import run
        return run(job, stop or threading.Event())
    from . import acquisition, extraction
    stop = stop or threading.Event()
    job_id = job['id']
    cp = dict(job['checkpoint'])
    cp.setdefault('pending', [])
    cp.setdefault('processed', 0)
    cp.setdefault('failures', [])
    cursor = dict(job['cursor'])
    scope = job['scope']
    budget = job['budget']
    started = time.monotonic()
    count = 0
    store.event(job_id, job['stage'], 'running', '从持久检查点执行；不代表目标范围已经覆盖')
    while not stop.is_set():
        state = store.one('SELECT requested_action FROM research_jobs WHERE id=%s', (job_id,))
        if state['requested_action']:
            finish(job_id, 'paused' if state['requested_action'] == 'pause' else 'cancelled')
            return
        if count >= budget['max_items'] or time.monotonic() - started >= budget['max_seconds']:
            store.checkpoint(job_id, 'budget_boundary', cp, cursor)
            finish(job_id, 'paused', {'code': 'budget_boundary', 'message': '本批预算到达，检查点保留，恢复后继续；未宣称完成'})
            store.event(job_id, 'budget_boundary', 'paused', '暂停待续：本批预算已到达')
            return
        try:
            if not cp['pending']:
                if cp.get('partition_required'):
                    store.checkpoint(job_id, 'partition_required', cp, cursor)
                    finish(job_id, 'paused', {'code': 'search_partition_required', 'message': '搜索结果达到上游窗口边界，须缩小主题或按时间分区；不宣称已覆盖'})
                    return
                if cp.get('exhausted'):
                    status = 'completed_with_gaps' if cp['failures'] else 'completed'
                    store.one('UPDATE research_jobs SET last_success_at=now() WHERE id=%s RETURNING id', (job_id,))
                    if not cp.get('entry_checked'):
                        store.check_source(scope.get('source_id'), job_id, 'success', {'coverage': cp.get('coverage'), 'failures': cp['failures'], 'entry_only': True})
                    store.event(job_id, 'done', status, '已走完连接器本次返回的有限范围；不代表全网或完整白名单覆盖', {'coverage': cp.get('coverage'), 'failures': cp['failures']})
                    if job['mode'] == 'continuous':
                        cp = {'pending': [], 'processed': 0, 'failures': [], 'last_cycle': store.timestamp()}
                        store.checkpoint(job_id, 'discovery', cp, {})
                        finish(job_id, 'scheduled', delay=job['interval_seconds'] or 86400)
                    else:
                        store.checkpoint(job_id, 'done', cp, cursor)
                        finish(job_id, status)
                    return
                found = acquisition.discover(scope, cursor, limit=min(5, budget['max_items']))
                cp['pending'] = found.get('candidates', [])
                cp['exhausted'] = found.get('exhausted', False)
                cp['coverage'] = found.get('coverage', {})
                if cp['coverage'].get('needs_partition') and not found.get('cursor', {}).get('next_url'):
                    cp['partition_required'] = True
                cursor = found.get('cursor', cursor)
                store.checkpoint(job_id, 'acquisition', cp, cursor)
                store.event(job_id, 'discovery', 'page_saved', '候选页及下页游标已持久化', {'count': len(cp['pending']), 'coverage': cp['coverage']})
                # Avoid indefinite empty pages or nonadvancing cursors.
                if not cp['pending'] and not cp['exhausted']:
                    finish(job_id, 'paused', {'code': 'empty_page', 'message': '来源返回空页，保留游标待核查'})
                    return
                continue
            candidate = cp['pending'][0]
            if not cp.get('document'):
                document = acquisition.acquire(candidate)
                cp['document'] = document
                store.checkpoint(job_id, 'extraction', cp, cursor)
            if scope.get('entry_only'):
                document = cp.pop('document')
                details = {'entry_only': True, 'raw_sha256': document.get('raw_sha256'),
                           'raw_path': document.get('raw_path'), 'source_url': document.get('source_url'),
                           'links': document.get('links', []), 'coverage': document.get('coverage')}
                store.check_source(scope.get('source_id'), job_id, 'success', details)
                cp['entry_checked'] = True
                cp['processed'] += 1
                cp['pending'].pop(0)
                store.event(job_id, 'source_check', 'entry_readable', '入口已读取；不将导航页当作科研成果或全文分析',
                            {'source_id': scope.get('source_id'), 'links_found': len(details['links'])})
                store.checkpoint(job_id, 'source_check', cp, cursor)
                count += 1
                if not cp['pending'] and cp.get('exhausted'):
                    count = 0
                    started = time.monotonic()
                continue
            if not cp.get('extraction'):
                cp['extraction'] = extraction.extract(cp['document'])
                store.checkpoint(job_id, 'validation_and_ingestion', cp, cursor)
            if cp['document'].get('content_status') in ('metadata_only', 'parse_incomplete', 'repository_partial'):
                gap = {'url': candidate.get('url'), 'code': cp['document']['content_status'],
                       'message': '仅保存已取得内容；正文或代码覆盖不足，不能作为完整分析成功'}
                if gap not in cp['failures']:
                    cp['failures'].append(gap)
            result = store.ingest(cp['document'], cp['extraction'], job_id)
            if role_queue := __import__('os').getenv('RT_WORKER_ROLE'):
                from . import history
                with store.connection() as conn:
                    history.enqueue(conn,'linking','link_artifact','link:'+result['version_id'],
                                    {'artifact_id':result['artifact_id'],'version_id':result['version_id'],'job_id':job_id})
            else:
                from .monitor_store import connect_artifact
                connect_artifact(cp['document'], result, job)
            store.event(job_id, 'ingestion', 'saved', '原文、版本及可匹配引文已入库；提取为原文摘录，尚未深度模型分析', result)
            cp['last_result'] = result
            # Follow at most two repository clues; linked identities remain pending.
            if cp['document'].get('kind') == 'paper' and scope.get('follow_code', True):
                known = set(cp.get('linked_repositories', []))
                for link in cp['document'].get('links', []):
                    parts = urlsplit(link.get('url', ''))
                    match = re.match(r'^/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)', parts.path)
                    if parts.hostname != 'github.com' or not match or len(known) >= 2:
                        continue
                    target = 'https://github.com/' + match[1].removesuffix('.git')
                    if target in known:
                        continue
                    known.add(target)
                    cp['pending'].append({'url': target, 'kind': 'repository',
                                          'metadata': {'discovered_on': cp['document']['source_url'],
                                                       'official_status': 'pending_review', 'discovery': 'paper_explicit_link'}})
                cp['linked_repositories'] = sorted(known)
            cp['pending'].pop(0)
            cp['processed'] += 1
            for key in ('document', 'extraction', 'candidate_retry'):
                cp.pop(key, None)
            store.checkpoint(job_id, 'acquisition', cp, cursor)
            store.one('UPDATE research_jobs SET retry_count=0,error=NULL,last_success_at=now() WHERE id=%s RETURNING id', (job_id,))
            count += 1
            # Completion can be decided before the next budget check when this page is final.
            if not cp['pending'] and cp.get('exhausted'):
                count = 0
                started = time.monotonic()
        except Exception as exc:
            code = str(getattr(exc, 'code', type(exc).__name__))[:120]
            request_started = getattr(exc, 'request_started', None)
            source_wait = code == 'provider_busy' or (code == 'rate_limited' and request_started is False)
            if source_wait:
                from .provider_wait import provider_wait_delay
                stage = store.one('SELECT stage FROM research_jobs WHERE id=%s', (job_id,))['stage']
                error = {'code': code, 'attempt': cp.get('candidate_retry', 0), 'stage': stage,
                         'message': 'Shared source wait; no request started; checkpoint retained',
                         'request_started': False, 'retry_counted': False}
                delay = 15
                retry_after = getattr(exc, 'retry_after', None)
                if isinstance(retry_after, (int, float)):
                    delay = max(delay, retry_after)
                retry_at = getattr(exc, 'retry_at', None)
                if isinstance(retry_at, datetime):
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    delay = max(delay, (retry_at - datetime.now(timezone.utc)).total_seconds())
                delay = provider_wait_delay(exc, delay)
                store.checkpoint(job_id, stage, cp, cursor)
                deferred = _defer_provider_wait(job_id, error, delay)
                store.event(job_id, 'provider_wait', 'waiting', error['message'],
                            dict(error, control_status=deferred['status']))
                LOG.info('research job %s waiting for shared provider: %s', job_id, code)
                return
            retries = cp.get('candidate_retry', 0) + 1
            cp['candidate_retry'] = retries
            error = {'code': code, 'attempt': retries, 'stage': store.one('SELECT stage FROM research_jobs WHERE id=%s', (job_id,))['stage'],
                     'message': '本阶段失败；未标记为成功，检查点保留', 'request_started': request_started, 'retry_counted': True}
            store.check_source(scope.get('source_id'), job_id, 'failed', error)
            store.event(job_id, error['stage'], 'failed', error['message'], error)
            transient=code in {'provider_busy','rate_limited','network_error','dns_failed','http_500','http_502','http_503','http_504'}
            recurring=job['mode']=='continuous' and code not in {'unsafe_url','invalid_scope','unsupported_provider','unsafe_xml'}
            if retries >= 3 and not (transient or recurring):
                # No automatic discarding of failed candidates. Manual resume remains possible.
                store.checkpoint(job_id, error['stage'], cp, cursor)
                finish(job_id, 'dead_letter', error)
            else:
                store.checkpoint(job_id, error['stage'], cp, cursor)
                delay = min(86400, 30 * 2 ** min(12,retries))
                retry_at = getattr(exc, 'retry_at', None)
                if isinstance(retry_at, datetime):
                    delay = max(delay, int((retry_at - datetime.now(timezone.utc)).total_seconds()))
                retry_after = getattr(exc, 'retry_after', None)
                if isinstance(retry_after, (int, float)):
                    delay = max(delay, int(retry_after))
                store.one('UPDATE research_jobs SET retry_count=%s WHERE id=%s RETURNING id', (retries, job_id))
                finish(job_id, 'retry_wait', error, delay)
            LOG.warning('research job %s stage failed: %s', job_id, code)
            return
    store.checkpoint(job_id, 'interrupted', cp, cursor)
    finish(job_id, 'queued')


class Worker:
    def __init__(self):
        self.stop = threading.Event()
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self.loop, name='research-agent-worker', daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=3)

    def pulse(self):
        while not self.stop.wait(10):
            try:
                store.one("INSERT INTO worker_health(id,details) VALUES('main',%s) ON CONFLICT(id) DO UPDATE SET heartbeat=now(),details=excluded.details RETURNING id", (Jsonb({'state': 'alive'}),))
                pulse_legacy_running()
            except Exception:
                LOG.exception('worker heartbeat unavailable')

    def loop(self):
        try:
            with store.connection() as lock:
                lock.autocommit = True
                if not lock.execute('SELECT pg_try_advisory_lock(18780002) AS acquired').fetchone()['acquired']:
                    LOG.warning('Another research worker owns the database; this worker remains inactive')
                    return
                recover_legacy_running()
                store.one('UPDATE monitor_runs r SET status=j.status FROM research_jobs j WHERE r.id=j.id AND r.status<>j.status RETURNING r.id')
                pulse = threading.Thread(target=self.pulse, daemon=True)
                pulse.start()
                store.one("INSERT INTO worker_health(id,details) VALUES('main',%s) ON CONFLICT(id) DO UPDATE SET heartbeat=now(),details=excluded.details RETURNING id", (Jsonb({'state': 'started'}),))
                while not self.stop.is_set():
                    job = claim()
                    if job:
                        run_job(job, self.stop)
                    else:
                        self.stop.wait(1)
                lock.execute('SELECT pg_advisory_unlock(18780002)')
        except Exception:
            LOG.exception('Independent research worker stopped')

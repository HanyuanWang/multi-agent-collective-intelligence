"""Continuous metadata-first sweeps, independent of front-end and model calls."""
import re
import time
from urllib.parse import urlsplit

from psycopg.types.json import Jsonb
from . import acquisition, monitor_store as ms, store


def official_page(scope, cursor):
    """Bounded publications frontier; each budget keeps the unvisited frontier."""
    frontier = list(cursor.get('frontier', [scope['url']]))
    visited = list(cursor.get('visited', []))
    if not frontier:
        return {'candidates': [], 'cursor': cursor, 'exhausted': True, 'coverage': {'boundary': 'configured finite publications frontier'}}
    url = frontier.pop(0)
    response = acquisition.fetch(url, 12_000_000)
    parsed = acquisition.parse_html(response['body'], response['url'])
    candidates = []
    host = urlsplit(scope['url']).hostname
    max_pages = int(scope.get('publication_pages', 8))
    for link in parsed['links']:
        target, text = link['url'], link.get('text', '')
        parts = urlsplit(target)
        arxiv_id = acquisition._arxiv_id(target)
        repo = acquisition._repo_name(target)
        metadata = {'discovery': 'official_publication_link', 'discovered_on': url,
                    'source_id': scope.get('source_id'), 'identity_status': 'source_link_pending_review',
                    'link_text': text, 'link_locator': link.get('locator', {})}
        if arxiv_id:
            candidates.append({'url': target, 'kind': 'paper', 'title': text or arxiv_id,
                               'metadata': dict(metadata, arxiv_id=arxiv_id)})
        elif repo:
            candidates.append({'url': 'https://github.com/' + repo, 'kind': 'repository',
                               'title': text or repo, 'metadata': metadata})
        elif parts.hostname in ('huggingface.co', 'modelscope.cn'):
            candidates.append({'url': target, 'kind': 'model_or_dataset', 'title': text or target, 'metadata': metadata})
        elif parts.hostname == host and re.search(r'/research/[^/]+|/blog/[^/]+|/publications?/[^/]+|\.pdf$', parts.path, re.I):
            candidates.append({'url': target, 'kind': 'official_page', 'title': text or target, 'metadata': metadata})
        if parts.hostname == host and re.search(r'publications?|research|projects?|papers?', parts.path, re.I) and target not in frontier + visited + [url]:
            # The frontier itself is durable; never call this all institution history.
            if len(frontier) + len(visited) + 1 < max_pages:
                frontier.append(target)
    visited.append(url)
    candidates = list({candidate['url']: candidate for candidate in candidates}.values())
    snapshot = {'source_url': response['url'], 'raw_sha256': response['raw_sha256'], 'raw_path': response['raw_path'],
                'title': parsed['title'], 'links': parsed['links'], 'version': 'sha256:' + response['raw_sha256']}
    return {'candidates': candidates, 'cursor': {'frontier': frontier, 'visited': visited},
            'exhausted': not frontier, 'snapshot': snapshot,
            'coverage': {'endpoint': response['url'], 'pages_visited': len(visited), 'frontier_remaining': len(frontier),
                         'page_budget': max_pages, 'history_exhaustive': False,
                         'boundary': 'configured publications pages; dynamic/older/unlinked history may be omitted'}}


def run(job, stop):
    from .worker import finish
    scope = job['scope']
    cp = dict(job['checkpoint'])
    cursor = dict(job['cursor'])
    cp.setdefault('pages', 0)
    cp.setdefault('metadata_seen', 0)
    cp.setdefault('deep_jobs', [])
    cp.setdefault('retry', 0)
    started = time.monotonic()
    store.one("UPDATE monitor_runs SET status='running',started_at=COALESCE(started_at,now()) WHERE id=%s RETURNING id", (job['id'],))
    store.event(job['id'], 'metadata_discovery', 'running', '先保存全部匹配元数据；全文筛选在此之后执行')
    if cp.get('github_partition_children'):
        from .github_partitions import parent_status
        status=parent_status(cp['github_partition_children'])
        if status=='completed':
            cp['coverage']=dict(cp.get('coverage',{}),partition_tree_complete=True,partition_children=cp['github_partition_children'])
            ms.complete(job,cp)
        elif status=='needs_review':
            finish(job['id'],'paused',{'code':'partition_tree_unverifiable','children':cp['github_partition_children']})
        else:
            finish(job['id'],'retry_wait',{'code':'partition_children_pending'},60)
        return
    batch_pages = 0
    try:
        while not stop.is_set():
            action = store.one('SELECT requested_action FROM research_jobs WHERE id=%s', (job['id'],))['requested_action']
            if action:
                finish(job['id'], 'paused' if action == 'pause' else 'cancelled')
                return
            if batch_pages >= 4 or time.monotonic() - started >= job['budget'].get('max_seconds', 90):
                store.checkpoint(job['id'], 'automatic_continuation', cp, cursor)
                finish(job['id'], 'queued', delay=15)
                store.event(job['id'], 'automatic_continuation', 'queued', '本批预算到达，自动续跑；没有丢弃剩余元数据')
                return
            provider = scope['provider']
            previous_cursor = dict(cursor)
            if provider in ('arxiv_rss', 'arxiv_api'):
                from .arxiv_monitor import discover
                found = discover(scope, cursor, limit=50)
            elif provider in ('github_repository', 'github_organization'):
                from . import github_monitor
                if provider == 'github_repository':
                    found = github_monitor.check_repository(scope, cursor, limit=100)
                else:
                    found = github_monitor.discover_organization(scope, cursor, limit=100)
            elif provider == 'github_search':
                from . import github_monitor
                found = github_monitor.discover_search(scope, cursor, limit=50)
            elif provider == 'official_publications':
                found = official_page(scope, cursor)
            else:
                raise ValueError('Unsupported monitor provider')
            if provider == 'github_repository' and found.get('exhausted') and found.get('snapshot'):
                repo = found['snapshot']
                found['candidates'] = [{'url': repo['source_url'], 'title': repo['full_name'], 'kind': 'repository',
                    'metadata': {k: repo.get(k) for k in ('repository_id','commit_sha','description','created_at','pushed_at','archived','license','official_status')}}]
            saved = ms.save_page(job, found)
            if provider == 'github_organization' and scope.get('watch_discovered_repositories'):
                for item in saved:
                    candidate = item['candidate']
                    ms.register(candidate['title'] + ' 仓库动态', 'github_repository',
                                {'url': candidate['url'], 'max_documents': 2,
                                 'organization_evidence': scope.get('organization_evidence', {}),
                                 'discovered_from': job['id']}, 86400, scope.get('source_id'))
            policy = scope.get('fulltext_policy', {})
            if policy.get('enabled'):
                remaining = max(0, int(policy.get('max_per_cycle', 3)) - len(cp['deep_jobs']))
                cp['deep_jobs'] += ms.queue_deep(job, saved, remaining)
            snapshot = found.get('snapshot')
            if snapshot and (scope['provider'] != 'github_repository' or found.get('exhausted')):
                subject = 'github:' + str(snapshot.get('repository_id') or snapshot.get('repo_id')) if provider == 'github_repository' else 'official:' + ms.digest(snapshot['source_url'])
                prior = store.one('SELECT * FROM monitor_snapshots WHERE subject_key=%s ORDER BY last_seen_at DESC LIMIT 1', (subject,))
                if provider == 'github_repository':
                    from .github_monitor import compare_snapshots
                    changes = compare_snapshots(prior['data'] if prior else None, snapshot)
                elif not prior:
                    changes = [{'event_type': 'initial_observation', 'payload': {'note': 'initial baseline, not a detected change'},
                                'evidence': {'quote': snapshot['raw_sha256'], 'locator': {'field': 'raw_sha256'}}}]
                elif prior['data'].get('raw_sha256') != snapshot.get('raw_sha256'):
                    previous_links = {link['url'] for link in prior['data'].get('links', [])}
                    new_links = [link for link in snapshot.get('links', []) if link['url'] not in previous_links]
                    changes = [{'event_type': 'official_page_changed', 'payload': {'new_links': new_links, 'status': 'pending_technical_review'},
                                'version': snapshot['version'], 'evidence': {'quote': snapshot['raw_sha256'],
                                'locator': {'field': 'raw_sha256', 'raw_path': snapshot['raw_path']}}}]
                else:
                    changes = []
                ms.save_snapshot(job, subject, snapshot.get('source_url') or scope.get('url', ''), snapshot, changes)
            cp['pages'] += 1
            cp['metadata_seen'] += len(saved)
            cp['coverage'] = found.get('coverage', {})
            cp['retry'] = 0
            cursor = found.get('cursor', cursor)
            store.checkpoint(job['id'], 'metadata_persisted', cp, cursor)
            store.one('UPDATE monitor_runs SET pages=%s,metadata_seen=%s,coverage=%s WHERE id=%s RETURNING id',
                      (cp['pages'], cp['metadata_seen'], Jsonb(cp['coverage']), job['id']))
            store.event(job['id'], 'metadata_persisted', 'page_saved', '全部候选元数据已保存，非每日精选摘要',
                        {'count': len(saved), 'cursor': cursor, 'coverage': cp['coverage'], 'deep_jobs': cp['deep_jobs']})
            if found.get('exhausted'):
                ms.complete(job, cp)
                store.event(job['id'], 'done', 'completed', '完成本次配置范围；来源范围与缺口见覆盖记录', cp['coverage'])
                return
            if cp['coverage'].get('needs_partition'):
                if provider=='github_search':
                    from .github_partitions import split_search
                    split_search(job,cp,found)
                    store.checkpoint(job['id'],'automatic_search_partitions',cp,cursor)
                    finish(job['id'],'retry_wait',{'code':'partition_children_pending','message':'上游搜索窗口已自动分区，等待子查询；未宣称完成'},60)
                else:
                    finish(job['id'], 'paused', {'code': 'needs_partition', 'message': '上游搜索窗口不完整；未宣称完成'})
                return
            if not saved and cursor == previous_cursor:
                raise ValueError('nonadvancing_cursor')
            batch_pages += 1
        store.checkpoint(job['id'], 'interrupted', cp, cursor)
        finish(job['id'], 'queued')
    except Exception as exc:
        code = getattr(exc, 'code', type(exc).__name__)
        request_started = getattr(exc, 'request_started', None)
        unstarted_wait = code == 'provider_busy' or request_started is False
        # A shared lock/cooldown did not contact the source. Repeated waits must
        # not inflate source-failure retry counts or create eight-hour backoffs.
        if not unstarted_wait:
            cp['retry'] += 1
        error = {'code': code, 'message': str(exc)[:500], 'attempt': cp['retry'],
                 'request_started': False if unstarted_wait else request_started,
                 'retry_counted': not unstarted_wait}
        stage = 'monitor_wait' if unstarted_wait else 'monitor_failed'
        store.checkpoint(job['id'], stage, cp, cursor)
        store.event(job['id'], stage, 'waiting' if unstarted_wait else 'failed',
                    '共享上游等待；未发请求，元数据与游标保留' if unstarted_wait else '来源失败，元数据与游标保留', error)
        if not unstarted_wait:
            store.check_source(scope.get('source_id'), job['id'], 'failed', error)
        store.one('UPDATE monitor_subscriptions SET last_error=%s WHERE id=%s RETURNING id', (Jsonb(error), scope['monitor_id']))
        upstream_delay = int(getattr(exc, 'retry_after', 0) or 0)
        delay = max(15, upstream_delay) if unstarted_wait else max(min(86400, 30 * 2 ** min(cp['retry'], 10)), upstream_delay)
        finish(job['id'], 'retry_wait', error, delay)

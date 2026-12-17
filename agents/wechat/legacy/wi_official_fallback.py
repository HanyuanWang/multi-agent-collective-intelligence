"""Discover institution articles from existing lawful public snapshots, offline.

The immutable candidate list lives in the first durable job; continuation jobs
only advance an offset into that list. This module never makes a network call,
changes a frozen WeChat identity, enables a source, or asserts history coverage.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

import wi_db as db
import wi_scope as scope
from wi_acquisition import canonical_url, AcquisitionError

BATCH_SIZE = 20
ARTICLE_PATH = re.compile(r'/(?:articles?|posts?|news|insights?|research|blogs?|press|stories|ideas|perspectives)/[^/]+|/\d{4}/\d{1,2}/\d{1,2}/[^/]+', re.I)
DIRECTORY_PART = re.compile(r'/(?:category|categories|tags?|archives?|authors?|topics?|pages?(?:[-_]?\d+)?|search|feed|subscribe|subscription|about|contact|team|privacy|terms|login|signup|register|careers|jobs)(?:/|$)', re.I)
INDEX_NAMES = {'all', 'index', 'portfolio', 'insights', 'podcasts', 'category', 'categories', 'archive', 'archives', 'press', 'news', 'research', 'articles', 'stories', 'blog', 'blogs', 'events', 'reports'}
NON_ARTICLE_RESOURCE_PATHS = {
    'microsoft.com': re.compile(r'/research/(?:lab|people|person|group|research-area|project|publication|video|quarterly-brief|theme|product|collaboration)(?:/|$)', re.I),
    'hai.stanford.edu': re.compile(r'^/(?:research/)?(?:fellowship-programs|grant-programs|become-hai-affiliated-faculty)(?:/|$)', re.I),
}


def _digest(value):
    if isinstance(value, bytes):return hashlib.sha256(value).hexdigest()
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _host(url):
    try:return (urlsplit(url).hostname or '').lower().removeprefix('www.')
    except (ValueError, TypeError):return ''


def _origin(url):
    p=urlsplit(url)
    if p.scheme not in ('https', 'http') or not p.hostname or p.username or p.password or p.port not in (None, 80, 443):
        raise ValueError('官网快照链接必须是无凭据的公开标准端口 HTTP(S) URL')
    return p.scheme, p.hostname.lower(), p.port or (443 if p.scheme=='https' else 80)


def _trusted_page(url, member):
    hosts={_host(row.get('url','')) for row in member.get('snapshot',{}).get('original_rows',[]) if row.get('url')}
    return bool(_host(url) and _host(url) in hosts)


def _article_path(url):
    p=urlsplit(url);path=unquote(p.path).lower().rstrip('/')
    if p.query or DIRECTORY_PART.search(path) or not ARTICLE_PATH.search(path):return False
    resource_pattern=NON_ARTICLE_RESOURCE_PATHS.get(_host(url))
    if resource_pattern and resource_pattern.search(path):return False
    final=path.rsplit('/',1)[-1]
    return final not in INDEX_NAMES and not re.search(r'\.(?:pdf|xml|rss|json|jpg|jpeg|png|svg|mp4|zip)$',final)


def is_article_candidate(url):
    """Pure pre-network guard for queued candidates from older snapshots."""
    try:
        canonical=canonical_url(url)
        _origin(canonical)
        return _article_path(canonical)
    except (ValueError,TypeError,AcquisitionError):
        return False


def _url_date_hint(url, bounds):
    match=re.search(r'/(\d{4})/(\d{1,2})/(\d{1,2})(?:/|$)',urlsplit(url).path)
    if not match:return None, 'UNKNOWN'
    try:hint=date(*map(int,match.groups()))
    except ValueError:return None, 'UNKNOWN'
    if not bounds:return hint.isoformat(),'UNKNOWN'
    start=scope.parse_timestamp(bounds.get('historical_start'))
    end=scope.parse_timestamp(bounds.get('historical_end'))
    if not start or not end:return hint.isoformat(),'UNKNOWN'
    # A URL date is a scheduling hint, never the article's publication timestamp.
    state='OUTSIDE_WINDOW_CANDIDATE' if hint<start.date() else 'INCREMENTAL_CANDIDATE' if hint>=end.date() else 'INSIDE_WINDOW_CANDIDATE'
    return hint.isoformat(),state


def parse_snapshot_links(html, page_url, member, bounds=None):
    """Same-origin single-article candidates; unknown dates remain unknown."""
    if not _trusted_page(page_url,member):return []
    origin=_origin(page_url);page=canonical_url(page_url)
    soup=BeautifulSoup(html,'html.parser');entries={}
    for anchor in soup.select('a[href]'):
        try:
            url=canonical_url(urljoin(page_url,anchor['href']))
            if _origin(url)!=origin or url==page or not _article_path(url):continue
        except (ValueError,TypeError,AcquisitionError):continue
        label=anchor.get_text(' ',strip=True) or anchor.get('title') or anchor.get('aria-label') or ''
        if url in entries:
            if not entries[url]['title'] and label:entries[url]['title']=str(label)[:1000]
            continue
        hint,window=_url_date_hint(url,bounds)
        entries[url]={'url':url,'title':str(label)[:1000],'published_at':None,
            'url_date_hint':hint,'historical_window_hint':window,
            'date_basis':'url_path_hint' if hint else 'unknown','date_provisional':True,
            'source_kind':'official','observed_on':page_url,
            'wechat_correspondence':'NOT_ESTABLISHED','publication_time_verified':False}
    return list(entries.values())


def _known_articles():
    result={}
    for row in db.rows("SELECT id,url,version,published_at,integrity_status,analysis_allowed,document FROM articles WHERE source_kind='official' AND duplicate_of IS NULL"):
        try:result[canonical_url(row['url'])]=row
        except (ValueError,AcquisitionError):continue
    for row in db.rows("SELECT a.id,x.url,a.version,a.published_at,a.integrity_status,a.analysis_allowed,a.document FROM article_aliases x JOIN articles a ON a.id=x.article_id WHERE a.source_kind='official' AND a.duplicate_of IS NULL"):
        try:result[canonical_url(row['url'])]=row
        except (ValueError,AcquisitionError):continue
    return result


def _snapshot_sources(version):
    """Use only persisted, hash-checked identity evidence or permitted article DOM."""
    rows=db.rows('''SELECT o.id,o.member_id AS account_id,o.actual_url AS url,o.raw_evidence_path,o.raw_evidence_hash
        FROM source_identity_observations o WHERE o.scope_version=%s AND o.request_sent
        AND o.raw_evidence_path<>'' AND o.basis->>'http_status'='200' ORDER BY o.observed_at DESC''',(version,))
    allowed_root=(db.ROOT/'runtime'/'identity').resolve()
    for row in rows:
        path=Path(row['raw_evidence_path']).resolve()
        if not path.is_relative_to(allowed_root) or not path.is_file():continue
        raw=path.read_bytes()
        if len(raw)>12*1024*1024 or _digest(raw)!=row['raw_evidence_hash']:continue
        yield {**row,'html':raw.decode('utf-8',errors='replace'),'sha256':_digest(raw),'kind':'identity_snapshot'}
    # A saved directory body may expose links absent from the homepage snapshot.
    for row in db.rows("SELECT id,url,document FROM articles WHERE source_kind='official' AND NOT analysis_allowed AND duplicate_of IS NULL"):
        doc=row['document']
        if not doc.get('html') or doc.get('metadata',{}).get('content_storage_allowed') is not True:continue
        yield {'id':row['id'],'url':row['url'],'html':doc['html'],'sha256':_digest(doc['html'].encode()),
               'kind':'article_snapshot','account_id':None}


def seed_snapshot_jobs(scope_version=None, account_id=None):
    frozen=scope.current_scope() if scope_version is None else db.one('SELECT * FROM scope_versions WHERE version_id=%s',(scope_version,))
    if not frozen:return {'queued':0,'job_ids':[],'network_requests':0}
    version=frozen['version_id'];members=scope.scope_rows(version)
    if account_id:members=[m for m in members if m['id']==account_id]
    by_id={m['id']:m for m in members}
    known=_known_articles();jobs=[];new=0
    for snapshot in _snapshot_sources(version):
        eligible=[by_id[snapshot['account_id']]] if snapshot['account_id'] in by_id else [m for m in members if _trusted_page(snapshot['url'],m)]
        for member in eligible:
            key='official-snapshot:'+version+':'+member['id']+':'+snapshot['sha256']
            previous=db.one('SELECT id FROM jobs WHERE dedupe_key=%s',(key,))
            if previous:continue
            entries=parse_snapshot_links(snapshot['html'],snapshot['url'],member,frozen)
            if not entries:continue
            for entry in entries:
                old=known.get(entry['url'])
                entry['known_article_id']=old['id'] if old else None
                entry['known_text_complete']=bool(old and old['analysis_allowed'])
            # The entire list is retained; fresh bodies with useful date hints
            # run first, while old URL-date hints are explicitly deferred.
            entries.sort(key=lambda e:(e['historical_window_hint']=='OUTSIDE_WINDOW_CANDIDATE',e['known_text_complete'],e['historical_window_hint']!='INSIDE_WINDOW_CANDIDATE',e['url']))
            source=db.one('SELECT store_content FROM sources WHERE id=%s',(member.get('source_id'),)) if member.get('source_id') else None
            storage=bool(source and source['store_content'])
            payload={'account_id':member['id'],'scope_version':version,'channel_id':'local_processing','offset':0,
                'candidates':entries,'candidate_list_sha256':_digest(entries),'storage_authorized':storage,
                'snapshot':{k:snapshot[k] for k in ('id','url','sha256','kind')},
                'permission_reason':'冻结白名单机构官网已保存公开快照；遵守实际robots和访问控制，仅供用户本地研究；不推断微信原文及再分发权'}
            job=db.enqueue('official_snapshot_discover',payload,key,member.get('source_id'))
            jobs.append(job['id']);new+=1
    return {'queued':new,'job_ids':jobs,'network_requests':0,'directory_complete':False}


def run_snapshot_job(job):
    payload=job['payload'];member=db.one('SELECT * FROM scope_members WHERE id=%s',(payload.get('account_id'),))
    if not member or member['scope_version']!=payload.get('scope_version'):raise ValueError('官网快照任务与冻结主体范围不匹配')
    root_job=job
    if payload.get('snapshot_job_id'):
        root_job=db.one("SELECT * FROM jobs WHERE id=%s AND kind='official_snapshot_discover'",(payload['snapshot_job_id'],))
        if not root_job or root_job['payload'].get('account_id')!=member['id'] or root_job['payload'].get('scope_version')!=member['scope_version']:
            raise ValueError('官网快照续页必须引用同一主体和范围的原候选快照')
    original=root_job['payload'];entries=original.get('candidates',[])
    if not isinstance(entries,list) or _digest(entries)!=original.get('candidate_list_sha256'):
        raise ValueError('官网候选快照已变化；保留断点并停止，未静默重建候选列表')
    snapshot=original['snapshot'];page_url=snapshot['url'];origin=_origin(page_url)
    if not _trusted_page(page_url,member):raise ValueError('官网快照域名不在原冻结白名单中')
    offset=max(0,int(payload.get('offset',0)));page=entries[offset:offset+BATCH_SIZE]
    batch=scope.record_batch(member['id'],'official_snapshot',{'snapshot':snapshot,'offset':offset},
        {'articles':page,'request_sent':False,'directory_complete':False},cursor_in={'offset':offset},
        cursor_out={'offset':offset+len(page)},status='PARTIAL',
        end_basis='saved_snapshot_links_ended_not_official_publication_history_complete' if offset+len(page)>=len(entries) else '',
        details={'source_kind':'official','network_requests':0,'candidate_list_sha256':original['candidate_list_sha256'],
            'wechat_correspondence':'NOT_ESTABLISHED','directory_complete':False})
    known=_known_articles();jobs=[];directory_ids=[];reused=0;deferred=0;skipped=0;rejected=[]
    for entry in page:
        url=canonical_url(entry['url'])
        if _origin(url)!=origin:
            raise ValueError('候选快照包含越界域名；未发起网络请求')
        if not is_article_candidate(url):
            # Keep immutable old candidate lists and their original SHA. New
            # structural rules may reject a navigation URL without starving the
            # remaining real articles in the same saved page.
            rejected.append({'url':url,'reason':'NAVIGATION_OR_DIRECTORY','basis':'single_article_path_guard'})
            continue
        old=known.get(url);storage=original.get('storage_authorized') is True
        directory=scope.record_directory_entry(member['id'],{**entry,
            'acquisition_channel':'official_snapshot','storage_authorized':storage,
            'permission_reason':original.get('permission_reason',''),
            'article_id':old['id'] if old and old['analysis_allowed'] else None,
            'content_status':old['integrity_status'] if old and old['analysis_allowed'] else 'TITLE_ONLY',
            'relevance':'PENDING','relevance_reason':'官网单篇链接只是目录线索，必须取得实际正文；不推断对应微信公众号原文',
            'snapshot_provenance':snapshot},batch['id'],member['scope_version'])
        directory_ids.append(directory['id'])
        if old and old['analysis_allowed']:
            from wi_processing import record_processing
            record_processing(old,{'payload':{'directory_id':directory['id']}})
            reused+=1
            continue
        if old and old['document'].get('integrity_checks',{}).get('not_directory_page') is False:skipped+=1;continue
        if entry.get('historical_window_hint')=='OUTSIDE_WINDOW_CANDIDATE':deferred+=1;continue
        if not storage:deferred+=1;continue
        acquisition={'url':url,'source_kind':'official','store_content':True,'allow_model':False,
            'account_id':member['id'],'scope_version':member['scope_version'],'directory_id':directory['id'],
            'channel_id':'official_articles','observed_on':page_url,'snapshot_provenance':snapshot,
            'permission_reason':original.get('permission_reason',''),'storage_authorized':True,
            'wechat_correspondence':'NOT_ESTABLISHED'}
        # One ordinary body task per institution+URL, independent of how many
        # snapshots observed it. Existing paused tasks keep their checkpoints.
        key='official-snapshot-body:'+member['scope_version']+':'+member['id']+':'+_digest(url)
        item=db.enqueue('acquire',acquisition,key,member.get('source_id'));jobs.append(item['id'])
    result={'delivery_status':'PARTIAL','channel_id':'local_processing','request_sent':False,'network_requests':0,
        'account_id':member['id'],'scope_version':member['scope_version'],'batch_id':batch['id'],
        'directory_ids':directory_ids,'body_job_ids':jobs,'existing_text_reused':reused,
        'deferred_outside_window_or_permission':deferred,'known_directory_skipped':skipped,
        'rejected_candidates':rejected,
        'directory_complete':False,'checkpoint':{'offset':offset+len(page),'candidate_total':len(entries),
            'candidate_list_sha256':original['candidate_list_sha256'],'snapshot_sha256':snapshot['sha256']}}
    if rejected:
        db.one('UPDATE directory_batches SET details=details || %s WHERE id=%s RETURNING id',
            (db.Jsonb({'rejected_candidates':rejected,'rejected_count':len(rejected),'candidate_snapshot_unchanged':True}),batch['id']))
    if offset+len(page)<len(entries):
        continuation={'account_id':member['id'],'scope_version':member['scope_version'],'channel_id':'local_processing',
            'snapshot_job_id':root_job['id'],'offset':offset+len(page)}
        key='official-snapshot-page:'+root_job['id']+':'+str(continuation['offset'])
        result['continuation_job_id']=db.enqueue('official_snapshot_discover',continuation,key,member.get('source_id'))['id']
    return result


def seed_catalog_refresh_jobs(interval_hours=12):
    """Persist bounded ordinary refresh work for already known catalog pages.

    Source enable switches remain untouched. Refreshes consume the independent
    official budget and honor robots/access holds when the normal worker runs.
    """
    frozen=scope.current_scope()
    if not frozen:return {'queued':0,'job_ids':[]}
    now=datetime.now(timezone.utc);seconds=max(12,int(interval_hours))*3600
    period=int(now.timestamp())//seconds;members=scope.scope_rows(frozen['version_id'])
    jobs=[];seen=set()
    rows=db.rows("SELECT id,url,last_checked_at,document FROM articles WHERE source_kind='official' AND NOT analysis_allowed AND duplicate_of IS NULL")
    for row in rows:
        doc=row['document']
        if not doc.get('html') or doc.get('metadata',{}).get('content_storage_allowed') is not True:continue
        if doc.get('integrity_checks',{}).get('not_directory_page') is not False:continue
        checked=row['last_checked_at']
        if checked and (now-checked).total_seconds()<seconds:continue
        for member in members:
            if not _trusted_page(row['url'],member):continue
            source=db.one('SELECT store_content FROM sources WHERE id=%s',(member.get('source_id'),)) if member.get('source_id') else None
            if not source or not source['store_content']:continue
            url=canonical_url(row['url'])
            if url in seen:continue
            seen.add(url)
            key='official-catalog-refresh:'+_digest(url)+':'+str(period)
            if db.one('SELECT id FROM jobs WHERE dedupe_key=%s',(key,)):continue
            payload={'url':url,'source_kind':'official','store_content':True,'allow_model':False,
                'account_id':member['id'],'scope_version':member['scope_version'],'channel_id':'official_articles',
                'official_catalog_refresh':True,'prior_snapshot_article_id':row['id'],
                'wechat_correspondence':'NOT_ESTABLISHED','storage_authorized':True,
                'permission_reason':'用户要求持续采集；按原已保存机构官网目录每12小时普通刷新，遵守官网robots和独立通道访问限制'}
            jobs.append(db.enqueue('acquire',payload,key,member.get('source_id'))['id'])
    return {'queued':len(jobs),'job_ids':jobs,'interval_hours':seconds//3600,'directory_complete':False}

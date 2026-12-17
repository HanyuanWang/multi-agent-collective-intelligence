"""Immutable, evidence-preserving source scope and two-year directory ledger.

Names are never promoted to official account identities. Existing account IDs
are historical evidence; unresolved brand/account relations remain visible.
Directory balance is an accounting invariant, not a discovery-completeness claim.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

import wi_db as db
from psycopg.types.json import Jsonb

BEIJING = timezone(timedelta(hours=8))
HISTORICAL_START = datetime(2024, 11, 3, tzinfo=BEIJING)
HISTORICAL_END = datetime(2026, 11, 3, tzinfo=BEIJING)
INCREMENTAL_START = HISTORICAL_END
REQUIREMENT_SHA256 = '0adccf8682950b1b6d3d821a5993337d701148121ef2067c8fc9fa6a440c93cb'
PRIORITY_ORDER = {'P0': 0, 'P1': 1, 'P2': 2}
REQUIRED_GROUPS = {
    '国内投资机构': ('红杉中国', 'IDG资本', '启明创投', '经纬创投', '高榕创投', '源码资本', '五源资本',
                  '真格基金', '顺为资本', '峰瑞资本', '绿洲资本', '锦秋基金', '金沙江创投', '光速光合',
                  '蓝驰创投', '线性资本', '百度风投', '奇绩创坛', '创新工场', '北极光创投'),
    '中文产业媒体': ('机器之心', '量子位', '新智元', 'Founder Park', '极客公园', '晚点', '智东西',
                  '甲子光年', 'AI科技评论', 'InfoQ AI', '36氪', 'WaytoAGI'),
    '融资及研究补充来源': ('投资界', '投中网', '创业邦', '财联社创投通', 'IT桔子', '清科研究', '动脉网'),
}
# These normalize explicitly named *subjects*, not WeChat account identities.
SUBJECT_ALIASES = {
    '红杉中国（HongShan）': '红杉中国', 'IDG Capital': 'IDG资本',
    '金沙江创投 GSR Ventures': '金沙江创投', '光速光合 / Lightspeed China': '光速光合',
    '晚点 LatePost': '晚点', '36氪 AI': '36氪',
}
# An alias match is a candidate relation only. An independent official-domain
# link and the account's recorded identity basis are required for stronger status.
ACCOUNT_SUBJECT_CANDIDATES = {'锦秋集': '锦秋基金', '晚点LatePost': '晚点'}
RELEVANCE = {'RELATED', 'UNRELATED', 'PENDING'}
COVERAGE_STATES = {'UNPROCESSED', 'TOTAL_UNKNOWN', 'PARTIAL', 'RESTRICTED', 'VERIFIABLE_COMPLETE'}


def _hash(value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _host(url):
    try:
        host = urlsplit(url or '').hostname or ''
        return host[4:] if host.startswith('www.') else host
    except ValueError:
        return ''


def parse_timestamp(value):
    """Preserve unknown timestamps; never use collection time as publication."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, (float, int)) or str(value).isdigit():
        number = float(value)
        if number > 100_000_000_000:
            number /= 1000
        try:
            return datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    else:
        try:
            result = datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
        except (ValueError, TypeError):
            return None
    # Unzoned provider timestamps are ambiguous. Do not assume their timezone.
    return result if result.tzinfo else None


def temporal_class(published_at, start=HISTORICAL_START, end=HISTORICAL_END):
    value = parse_timestamp(published_at)
    if value is None:
        return 'UNKNOWN'
    if value < start:
        return 'OUTSIDE'
    return 'HISTORICAL' if value < end else 'INCREMENTAL'


def month_windows(start=HISTORICAL_START, end=HISTORICAL_END):
    """Natural-month intersections include both partial boundary months."""
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        raise ValueError('覆盖窗口必须是有时区的非空区间')
    start, end = start.astimezone(BEIJING), end.astimezone(BEIJING)
    current = datetime(start.year, start.month, 1, tzinfo=BEIJING)
    result = []
    while current < end:
        following = datetime(current.year + (current.month == 12), current.month % 12 + 1, 1, tzinfo=BEIJING)
        result.append({'month': current.strftime('%Y-%m'), 'range_start': max(start, current),
                       'range_end': min(end, following)})
        current = following
    return result


def article_identity(article):
    """Separate pushed subarticles by __biz/mid/idx, never by title or text."""
    url = article.get('url') or article.get('source_url') or ''
    try:
        parsed = urlsplit(url)
        query = parse_qs(parsed.query)
        if parsed.hostname == 'mp.weixin.qq.com' and all(query.get(k) for k in ('__biz', 'mid', 'idx')):
            return 'wx:' + _hash('|'.join(query[k][0] for k in ('__biz', 'mid', 'idx')))
    except (TypeError, ValueError):
        pass
    review_id = str(article.get('review_id') or '')
    if review_id:
        return 'review:' + _hash(review_id)
    if url:
        from wi_acquisition import canonical_url
        return 'url:' + _hash(canonical_url(url))
    # Provider IDs, if available, are explicit observations rather than invented
    # account identities. A title alone cannot establish an article identity.
    provider_id = article.get('provider_article_id') or article.get('article_key')
    if provider_id:
        return 'provider:' + _hash(str(provider_id))
    raise ValueError('目录项需要原文链接、review_id或供应商文章标识；标题不能作为去重依据')


def build_members(original, accounts, sources=()):
    """Pure mapping builder, retaining every original row and required subject."""
    subjects = {}
    required = {name: group for group, names in REQUIRED_GROUPS.items() for name in names}
    for original_row in original:
        name = SUBJECT_ALIASES.get(original_row['name'], original_row['name'])
        item = subjects.setdefault(name, {'subject': name, 'original_rows': [], 'required_group': required.get(name, '')})
        item['original_rows'].append(original_row)
    for name, group in required.items():
        subjects.setdefault(name, {'subject': name, 'original_rows': [], 'required_group': group})
    grouped_accounts = {}
    for account in accounts:
        name = ACCOUNT_SUBJECT_CANDIDATES.get(account['name'], account['name'])
        # No fuzzy matching, search guess, or website-brand == account assumption.
        grouped_accounts.setdefault(name, []).append(account)
        subjects.setdefault(name, {'subject': name, 'original_rows': [], 'required_group': required.get(name, '')})
    by_registry = {row.get('registry_key'): row for row in sources}
    by_url = {row.get('url'): row for row in sources if row.get('url')}
    result = []
    for subject, item in subjects.items():
        originals = item['original_rows']
        existing = grouped_accounts.get(subject) or [None]
        group = item['required_group'] or (originals[0].get('category') if originals else '既有公众号来源')
        priority = min((row.get('priority', 'P1') for row in originals), key=lambda p: PRIORITY_ORDER.get(p, 9), default='P1')
        for account in existing:
            stable = (account or {}).get('book_id', '')
            if stable and not re.fullmatch(r'MP_WXS_\d{3,24}', str(stable)):
                stable = ''
            account_name = account['name'] if account else ''
            recorded = by_registry.get('account:' + account_name) if account else None
            if not recorded:
                recorded = next((by_url[row['url']] for row in originals if row.get('url') in by_url), None)
            official_url = (account or {}).get('official_website') or next((row['url'] for row in originals if row.get('url')), '')
            # A matching recorded website plus explicit historical identity basis
            # is stronger historical evidence, still not fresh official validation.
            matching_domain = bool(account and _host(account.get('official_website')) and any(
                _host(row.get('url')) == _host(account.get('official_website')) for row in originals))
            identity_basis = (account or {}).get('identity_verification', '')
            if stable and identity_basis and matching_domain:
                identity_status = 'HISTORICAL_EVIDENCE'
                blocking = '历史身份依据待本轮复核；两年目录完整性尚未取得独立依据'
            elif stable and identity_basis:
                identity_status = 'ACCOUNT_ID_KNOWN_OFFICIAL_RELATION_PENDING'
                blocking = '公众号稳定标识有历史记录，但与目标主体的官方归属仍待确认'
            elif stable:
                identity_status = 'ACCOUNT_ID_KNOWN_IDENTITY_PENDING'
                blocking = '已有公众号标识，但官方身份依据待补齐'
            else:
                identity_status = 'OFFICIAL_SUPPLEMENT' if official_url and originals else 'UNCONFIRMED'
                blocking = '仅登记官网补充来源，实际公众号身份未确认' if official_url and originals else '目标公众号名称、稳定标识与官方身份依据均待确认'
            capabilities = (recorded or {}).get('capabilities') or {}
            aliases = sorted({row['name'] for row in originals if row['name'] != subject} |
                             ({account_name} if account_name and account_name != subject else set()))
            result.append({
                'member_key': _hash(subject + '|' + (stable or 'unconfirmed')),
                'subject': subject, 'subject_group': group, 'account_name': account_name,
                'stable_id': stable, 'aliases': aliases, 'source_id': (recorded or {}).get('id'),
                'priority': priority, 'applicability': 'account_target' if stable else 'official_supplement' if official_url and originals else 'identity_pending',
                'identity_status': identity_status,
                'identity_evidence': {'recorded_basis': identity_basis, 'official_website_recorded': (account or {}).get('official_website', ''),
                                      'matching_official_domain': matching_domain, 'current_official_identity_verified': False,
                                      'mapping_basis': 'explicit_configured_alias_candidate' if account_name in ACCOUNT_SUBJECT_CANDIDATES else 'exact_recorded_name' if account else 'unresolved'},
                'official_url': official_url, 'collection_channel': 'weread_authorized' if stable else 'official_supplement' if official_url else 'unconfigured',
                'permissions': {'reported_access': [row.get('access') for row in originals],
                                'account_session': 'user_authorized_connection' if stable else 'not_configured',
                                'content_storage': 'requires_article_level_permission', 'paid_data_purchased': False},
                'history_capability': 'TOTAL_UNKNOWN', 'fulltext_capability': capabilities.get('full_text', 'UNTESTED'),
                'blocking_reason': blocking,
                'snapshot': {'original_rows': originals, 'required_subject': bool(item['required_group']),
                             'account_record': account or {}, 'source_registry_snapshot': recorded or {},
                             'scope_inclusion': 'P0和P1均在交付范围；优先级不构成豁免'},
            })
    return sorted(result, key=lambda row: (PRIORITY_ORDER.get(row['priority'], 9), row['subject'], row['stable_id']))


def _load_inputs():
    base = db.ROOT.parent / 'integrations/ai_info_agent'
    registry = json.loads((base / 'registry/original-20260826/sources.json').read_text('utf-8'))
    archive = base / 'registry/original-20260826' / registry['provenance']['archive']
    if hashlib.sha256(archive.read_bytes()).hexdigest() != registry['provenance']['sha256']:
        raise ValueError('原始来源白名单归档指纹不一致，停止冻结范围')
    accounts = json.loads((base / 'config/wechat_accounts.json').read_text('utf-8'))['accounts']
    return registry, accounts


def current_scope():
    """A restart cannot move an existing task's window or silently expand it."""
    return db.one("SELECT * FROM scope_versions WHERE version_kind='FROZEN' ORDER BY frozen_at LIMIT 1")


def freeze_scope():
    with db.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('wi:freeze-original-scope'))")
        existing = conn.execute("SELECT * FROM scope_versions WHERE version_kind='FROZEN' ORDER BY frozen_at LIMIT 1").fetchone()
        if existing:
            return existing
        registry, accounts = _load_inputs()
        sources = conn.execute('SELECT * FROM sources').fetchall()
        members = build_members(registry['sources'], accounts, sources)
        manifest = {'registry_provenance': registry['provenance'], 'original_sources': registry['sources'],
                    'account_records': accounts, 'required_groups': REQUIRED_GROUPS,
                    'original_count': len(registry['sources']), 'members': members}
        # Operational timestamps inside sources must not change scope identity.
        scope_hash = _hash({'original': registry, 'accounts': accounts, 'required_groups': REQUIRED_GROUPS,
                            'start': HISTORICAL_START.isoformat(), 'end': HISTORICAL_END.isoformat(),
                            'requirement_sha256': REQUIREMENT_SHA256})
        version = 'scope-20261103-' + scope_hash[:12]
        row = conn.execute('''INSERT INTO scope_versions(version_id,scope_hash,version_kind,historical_start,
            historical_end,incremental_start,registry_sha256,requirement_sha256,rules,source_manifest)
            VALUES(%s,%s,'FROZEN',%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
            (version,scope_hash,HISTORICAL_START,HISTORICAL_END,INCREMENTAL_START,registry['provenance']['sha256'],
             REQUIREMENT_SHA256,Jsonb({'industry_boundary':'all_investment_and_industry_research',
             'title_keyword_required':False,'negative_title_only_relevance_allowed':False,
             'topic_exclusions':[],'incremental_overlap_hours':72,'daily_check_required':True,
             'completion_requires_independent_directory_evidence':True}),Jsonb(json.loads(json.dumps(manifest,default=str))))).fetchone()
        _insert_members(conn, version, members)
        return row


def _insert_members(conn, version, members):
    windows = month_windows()
    for member in members:
        member_id = _hash(version + '|' + member['member_key'])[:32]
        conn.execute('''INSERT INTO scope_members(id,scope_version,member_key,subject,subject_group,
            account_name,stable_id,aliases,source_id,priority,applicability,identity_status,identity_evidence,
            official_url,collection_channel,permissions,history_capability,fulltext_capability,blocking_reason,snapshot)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (member_id,version,member['member_key'],member['subject'],member['subject_group'],member['account_name'],
             member['stable_id'],Jsonb(member['aliases']),member['source_id'],member['priority'],member['applicability'],
             member['identity_status'],Jsonb(member['identity_evidence']),member['official_url'],member['collection_channel'],
             Jsonb(member['permissions']),member['history_capability'],member['fulltext_capability'],member['blocking_reason'],
             Jsonb(json.loads(json.dumps(member['snapshot'],default=str)))))
        with conn.cursor() as cursor:
            cursor.executemany('''INSERT INTO history_coverage(id,scope_version,account_id,month,range_start,range_end,
                status,blocking_reason) VALUES(%s,%s,%s,%s,%s,%s,'UNPROCESSED',%s)''',
                [(_hash(member_id+'|'+window['month'])[:32],version,member_id,window['month'],window['range_start'],
                  window['range_end'],member['blocking_reason']) for window in windows])


def freeze_extension(members, parent_version=None, reason='新增范围；不回写原范围完成率'):
    """New discoveries enter an explicit extension; original members remain frozen."""
    parent = parent_version or current_scope()['version_id']
    if not members:
        raise ValueError('增补范围不能为空')
    fingerprint = _hash({'parent':parent,'members':members,'reason':reason})
    version='extension-20261103-'+fingerprint[:12]
    with db.connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('scope-extension:'+fingerprint,))
        existing=conn.execute('SELECT * FROM scope_versions WHERE scope_hash=%s',(fingerprint,)).fetchone()
        if existing:return existing
        previous=conn.execute('SELECT * FROM scope_versions WHERE version_id=%s',(parent,)).fetchone()
        if not previous:raise ValueError('父范围版本不存在')
        row=conn.execute('''INSERT INTO scope_versions(version_id,scope_hash,parent_version_id,version_kind,
            historical_start,historical_end,incremental_start,registry_sha256,requirement_sha256,rules,source_manifest)
            VALUES(%s,%s,%s,'EXTENSION',%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
            (version,fingerprint,parent,previous['historical_start'],previous['historical_end'],previous['incremental_start'],
             previous['registry_sha256'],previous['requirement_sha256'],Jsonb(previous['rules']),
             Jsonb({'members':members,'reason':reason}))).fetchone()
        _insert_members(conn,version,members)
        return row


def scope_rows(scope_version=None):
    scope = scope_version or current_scope()['version_id']
    return db.rows('SELECT * FROM scope_members WHERE scope_version=%s ORDER BY priority,subject,account_name',(scope,))


def coverage_rows(scope_version=None):
    scope = scope_version or current_scope()['version_id']
    return db.rows('''SELECT c.*,m.subject,m.account_name,m.stable_id,m.priority FROM history_coverage c
        JOIN scope_members m ON m.id=c.account_id WHERE c.scope_version=%s ORDER BY m.subject,c.month''',(scope,))


def record_batch(account_id, provider, request, response, cursor_in=None, cursor_out=None, end_basis='',
                 coverage_guarantee='unknown', raw_response_path='', status='PARTIAL', details=None):
    member=db.one('SELECT * FROM scope_members WHERE id=%s',(account_id,))
    if not member:raise ValueError('账号不属于已冻结范围')
    payload=json.loads(json.dumps(response,ensure_ascii=False,default=str))
    timestamps=[]
    if isinstance(response,dict):
        for article in response.get('articles',[]):
            stamp=parse_timestamp(article.get('published_at') or article.get('publish_at'))
            if stamp:timestamps.append(stamp)
    return db.one('''INSERT INTO directory_batches(id,scope_version,account_id,provider,query,cursor,next_cursor,
        response,raw_response_path,raw_hash,earliest_published_at,latest_published_at,end_basis,coverage_guarantee,status,details)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (db.uid(),member['scope_version'],account_id,provider,Jsonb(request),Jsonb(cursor_in),Jsonb(cursor_out),
         Jsonb(payload),raw_response_path,_hash(payload),min(timestamps) if timestamps else None,
         max(timestamps) if timestamps else None,end_basis,coverage_guarantee,status,Jsonb(details or {})))


def record_directory_entry(account_id, article_data, batch_id=None, scope_version=None):
    member=db.one('SELECT * FROM scope_members WHERE id=%s',(account_id,))
    if not member or (scope_version and scope_version!=member['scope_version']):
        raise ValueError('账号与冻结范围不匹配')
    version=member['scope_version']
    bounds=db.one('SELECT * FROM scope_versions WHERE version_id=%s',(version,))
    key=article_identity(article_data)
    published=parse_timestamp(article_data.get('published_at') or article_data.get('publish_at'))
    classification=temporal_class(published,bounds['historical_start'],bounds['historical_end'])
    relevance=article_data.get('relevance','PENDING')
    reason=article_data.get('relevance_reason') or '只有目录信息，尚待正文判定'
    evidence=article_data.get('relevance_evidence') or {}
    if relevance not in RELEVANCE:raise ValueError('无效相关性状态')
    if relevance=='UNRELATED' and not (evidence.get('fulltext_reviewed') and evidence.get('rule_version') and reason):
        raise ValueError('不得仅凭标题或摘要排除文章；不相关判定需要全文、规则版本及依据')
    with db.connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('directory-account:'+account_id,))
        if batch_id and not conn.execute('SELECT id FROM directory_batches WHERE id=%s AND account_id=%s',(batch_id,account_id)).fetchone():
            raise ValueError('目录批次与账号不匹配')
        # Listing often knows only a review ID; body acquisition later resolves
        # the permanent URL. Enrich that entry rather than count a new article.
        review_id=article_data.get('review_id','')
        previous=conn.execute('''SELECT article_key FROM directory_articles WHERE account_id=%s
            AND (article_key=%s OR (%s<>'' AND review_id=%s)) ORDER BY first_discovered_at LIMIT 1''',
            (account_id,key,review_id,review_id)).fetchone()
        if previous:key=previous['article_key']
        row=conn.execute('''INSERT INTO directory_articles(id,scope_version,account_id,article_key,review_id,url,
            title,publisher,author,published_at,provider_visible_at,temporal_class,relevance,relevance_reason,
            relevance_evidence,article_id,batch_id,content_status,processing_status,analysis_scope,acquisition_channel,
            storage_authorized,permission_reason,raw_metadata)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(account_id,article_key) DO UPDATE SET last_seen_at=now(),
            url=CASE WHEN EXCLUDED.url<>'' THEN EXCLUDED.url ELSE directory_articles.url END,
            title=CASE WHEN EXCLUDED.title<>'' THEN EXCLUDED.title ELSE directory_articles.title END,
            review_id=CASE WHEN EXCLUDED.review_id<>'' THEN EXCLUDED.review_id ELSE directory_articles.review_id END,
            published_at=COALESCE(directory_articles.published_at,EXCLUDED.published_at),
            temporal_class=CASE WHEN directory_articles.temporal_class='UNKNOWN' THEN EXCLUDED.temporal_class ELSE directory_articles.temporal_class END,
            provider_visible_at=COALESCE(directory_articles.provider_visible_at,EXCLUDED.provider_visible_at),
            batch_id=COALESCE(EXCLUDED.batch_id,directory_articles.batch_id) RETURNING *''',
            (db.uid(),version,account_id,key,article_data.get('review_id',''),article_data.get('url') or article_data.get('source_url',''),
             article_data.get('title',''),article_data.get('publisher',''),article_data.get('author',''),published,
             parse_timestamp(article_data.get('provider_visible_at')),classification,relevance,reason,Jsonb(evidence),
             article_data.get('article_id'),batch_id,article_data.get('content_status','TITLE_ONLY'),
             article_data.get('processing_status','PENDING'),article_data.get('analysis_scope',''),
             article_data.get('acquisition_channel',''),article_data.get('storage_authorized'),article_data.get('permission_reason',''),
             Jsonb(json.loads(json.dumps(article_data,default=str))))).fetchone()
        conn.execute('INSERT INTO directory_article_observations(id,directory_article_id,batch_id,metadata) VALUES(%s,%s,%s,%s)',
                     (db.uid(),row['id'],batch_id,Jsonb(json.loads(json.dumps(article_data,default=str)))))
        if published and classification=='HISTORICAL':
            month=published.astimezone(BEIJING).strftime('%Y-%m')
            conn.execute('''UPDATE history_coverage SET discovered_count=(SELECT count(*) FROM directory_articles
                WHERE account_id=%s AND published_at>=history_coverage.range_start AND published_at<history_coverage.range_end),
                status=CASE WHEN status IN ('UNPROCESSED','TOTAL_UNKNOWN') THEN 'PARTIAL' ELSE status END,
                updated_at=now() WHERE account_id=%s AND month=%s''',(account_id,account_id,month))
        return row


def set_month_coverage(account_id, month, status, proof=None, blocking_reason='', published_total=None):
    if status not in COVERAGE_STATES:raise ValueError('无效历史目录状态')
    proof=proof or {}
    if status=='VERIFIABLE_COMPLETE':
        # Zero results, encountering one old item or exhausting search pages are
        # insufficient. Freeze the independent guarantee, interval and cross-check.
        required=('independent_directory_evidence','pagination_end_evidence','crosscheck_evidence','interval_coverage')
        if not all(proof.get(key) for key in required) or proof.get('provider_guarantees_complete') is not True:
            raise ValueError('月度完整性需要独立目录、分页结束、交叉核对与区间覆盖依据')
        if published_total is None or published_total<0:
            raise ValueError('完整目录需要有依据的发布总量，允许经独立核实为零')
        coverage=db.one('SELECT * FROM history_coverage WHERE account_id=%s AND month=%s',(account_id,month))
        if not coverage:raise ValueError('此月份不在冻结窗口内')
        interval=proof.get('interval_coverage')
        if not isinstance(interval,dict):raise ValueError('必须明确完整目录证据的起止时刻')
        start=parse_timestamp(interval.get('start'));end=parse_timestamp(interval.get('end'))
        if not start or not end or start>coverage['range_start'] or end<coverage['range_end']:
            raise ValueError('独立目录证据没有完整覆盖本月目标区间')
        if published_total<coverage['discovered_count']:
            raise ValueError('发布总量小于已发现文章数，不能确认完整性')
    return db.one('''UPDATE history_coverage SET status=%s,proof=%s,blocking_reason=%s,published_total=%s,
        checked_at=now(),updated_at=now() WHERE account_id=%s AND month=%s RETURNING *''',
        (status,Jsonb(proof),blocking_reason,published_total,account_id,month))


def directory_balance(scope_version=None):
    version=scope_version or current_scope()['version_id']
    result=db.one('''SELECT count(*) AS discovered,count(*) FILTER(WHERE relevance='RELATED') AS related,
        count(*) FILTER(WHERE relevance='UNRELATED') AS unrelated,count(*) FILTER(WHERE relevance='PENDING') AS pending
        FROM directory_articles WHERE scope_version=%s''',(version,))
    result['balanced']=result['discovered']==result['related']+result['unrelated']+result['pending']
    result['proves_directory_completeness']=False
    return result

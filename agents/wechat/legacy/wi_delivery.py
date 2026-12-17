"""Snapshot-consistent, evidence-first delivery exports for a frozen source scope.

An export is a progress delivery. It never converts unknown publication totals,
provider pagination or unreviewed model/rule outputs into completeness claims.
No provider credentials, environment values or login artifacts are exported.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit
from zipfile import ZipFile, ZIP_DEFLATED
import math
from threading import Lock
from time import monotonic

import wi_db as db

ROOT = Path(__file__).resolve().parent
SHANGHAI = timezone(timedelta(hours=8))
HISTORY_START = datetime(2024, 11, 3, tzinfo=SHANGHAI)
HISTORY_END = datetime(2026, 11, 3, tzinfo=SHANGHAI)
TEXT_STATES = {'FULL_VERIFIED', 'TEXT_COMPLETE_ASSETS_PARTIAL'}
SECRET_KEYS = re.compile(r'^(?:password|passwd|secret|authorization|cookie|cookies|access_?token|refresh_?token|api_?key|api_?token|credential(?:s)?|skey|wxaccesstoken|guesttoken|wrticket|wrwrpa|database_url|wi_database_url)$', re.I)
LABELS = {'UNPROCESSED':'尚未处理','TOTAL_UNKNOWN':'总量未知','PARTIAL':'已知部分覆盖',
          'RESTRICTED':'访问受限','VERIFIABLE_COMPLETE':'完整性有依据','RELATED':'相关',
          'UNRELATED':'不相关','PENDING':'待判定','COMPLETED':'已完成','BLOCKED':'阻塞',
          'PAUSED_BUDGET':'预算暂停','FAILED':'失败','RUNNING':'运行中'}


def timestamp(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=SHANGHAI)
    if not value:
        return None
    try:
        if isinstance(value, (int,float)) or str(value).isdigit():
            return datetime.fromtimestamp(float(value),timezone.utc)
        result=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return result if result.tzinfo else None
    except (ValueError,TypeError,OverflowError):
        return None


def window_for(value, cutoff=None):
    dt=timestamp(value)
    if not dt:return 'DATE_UNKNOWN'
    if HISTORY_START<=dt<HISTORY_END:return 'HISTORICAL'
    if HISTORY_END<=dt and (not cutoff or dt<=timestamp(cutoff)):return 'INCREMENTAL'
    return 'OUTSIDE_WINDOW'


def clean_text(value):
    text=str(value)
    text=re.sub(r'(?i)\b(?:postgresql|postgres)://[^\s"\']+', '[数据库连接已隐藏]',text)
    text=re.sub(r'(?i)Bearer\s+[A-Za-z0-9_.~+/-]+','Bearer [已隐藏]',text)
    text=re.sub(r'(?i)((?:access_?token|refresh_?token|api_?key|password|skey|cookie|authorization)\s*[=:]\s*)[^\s&;,"\']+',r'\1[已隐藏]',text)
    # Token-like query values must not survive inside exception URLs.
    text=re.sub(r'(?i)([?&](?:access_?token|refresh_?token|api_?key|token|password|skey)=)[^&\s"\']+',r'\1[已隐藏]',text)
    return text


def sanitize(value):
    if isinstance(value,dict):
        return {str(k):('[已隐藏]' if SECRET_KEYS.fullmatch(str(k)) else sanitize(v)) for k,v in value.items()}
    if isinstance(value,(list,tuple)):
        return [sanitize(v) for v in value]
    if isinstance(value,datetime):return value.isoformat()
    if isinstance(value,Path):return str(value)
    if isinstance(value,str):return clean_text(value)
    return value


def _table(conn,name):
    # Names are internal constants, never request input.
    present=conn.execute('SELECT to_regclass(%s) AS name',(name,)).fetchone()
    return conn.execute('SELECT * FROM '+name).fetchall() if present and present['name'] else []


def read_snapshot():
    """Use one real PostgreSQL MVCC snapshot and the database clock cutoff."""
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        cutoff=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at']
        names=('scope_versions','scope_members','history_coverage','directory_articles','directory_batches',
               'articles','article_versions','facts','extraction_runs','sources','jobs','logs',
               'article_aliases','funding_events','people','monitor_runs','article_processing','source_relationships',
               'quality_batches','quality_reviews','source_identity_observations','daily_runs','incremental_runs','collection_runs',
               'collection_channels','channel_host_holds','channel_budget_counters','channel_budget_imports','channel_events')
        result={name:_table(conn,name) for name in names}
        result['cutoff_at']=cutoff
        result['database_schema']=db.SCHEMA
    try:
        import wi_weread
        result['weread_status']=wi_weread.status()
    except Exception:result['weread_status']={'ready':False,'diagnostic':'授权渠道状态未取得'}
    return result


# Page summaries do not need archival HTML, all queue payloads or export logs.
# Keep the complete read_snapshot() above for immutable export packages.
REPORT_SECTIONS=('overview','scope','coverage','directory','exceptions')
_REPORT_TTL_SECONDS=15.0
_REPORT_LOCK=Lock()
_REPORT_CACHE=None


def read_report_snapshot():
    """Read the same metric inputs in one MVCC snapshot, without export payloads."""
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        cutoff=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at']
        names={r['tablename'] for r in conn.execute('SELECT tablename FROM pg_tables WHERE schemaname=%s',(db.SCHEMA,))}
        ordinary=('scope_versions','scope_members','history_coverage','directory_articles',
                  'sources','monitor_runs','article_processing','source_relationships',
                  'quality_batches','quality_reviews','source_identity_observations',
                  'collection_channels','channel_host_holds')
        result={name:conn.execute('SELECT * FROM '+name).fetchall() if name in names else [] for name in ordinary}
        queries={
            'articles':"""SELECT id,identity_key,url,title,source_kind,publisher,published_at,
                integrity_status,version,collected_at,duplicate_of,
                (SELECT COALESCE(jsonb_object_agg(key,value),'{}'::jsonb)
                 FROM jsonb_each(document) WHERE key IN ('provider','metadata','paragraphs')) AS document FROM articles""",
            'article_versions':"""SELECT v.article_id,v.version,
                CASE WHEN v.document='{}'::jsonb THEN v.document ELSE
                  jsonb_build_object('_delivery_document_present',true) || CASE WHEN v.document ? 'paragraphs'
                    THEN jsonb_build_object('paragraphs',v.document->'paragraphs') ELSE '{}'::jsonb END END AS document
                FROM article_versions v WHERE EXISTS(SELECT 1 FROM facts f JOIN articles a
                    ON a.id=f.article_id AND a.version=f.article_version AND a.duplicate_of IS NULL
                    WHERE f.active AND f.article_id=v.article_id AND f.article_version=v.version)""",
            'facts':"""SELECT id,article_id,article_version,active,paragraph_id,quote,
                evidence_group,extracted_at FROM facts""",
            'extraction_runs':'SELECT article_id,article_version FROM extraction_runs',
            'logs':"""SELECT DISTINCT date_trunc('day',created_at AT TIME ZONE 'Asia/Shanghai')
                AT TIME ZONE 'Asia/Shanghai' AS created_at FROM logs WHERE created_at IS NOT NULL""",
        }
        result.update({name:conn.execute(query).fetchall() if name in names else [] for name,query in queries.items()})
        result.update(cutoff_at=cutoff,database_schema=db.SCHEMA)
    try:
        import wi_weread
        result['weread_status']=wi_weread.status()
    except Exception:result['weread_status']={'ready':False,'diagnostic':'授权渠道状态未取得'}
    return result


def _page_report(section):
    """One short-lived, timestamped snapshot for simultaneous delivery-page reads."""
    global _REPORT_CACHE
    # Serialize cache misses: a timed-out client must not spawn another compiler.
    with _REPORT_LOCK:
        key=(db.SCHEMA,db._dsn)
        if _REPORT_CACHE is None or _REPORT_CACHE[0]!=key or monotonic()>=_REPORT_CACHE[1]:
            report=compile_snapshot(read_report_snapshot(),sections=REPORT_SECTIONS)
            _REPORT_CACHE=(key,monotonic()+_REPORT_TTL_SECONDS,report)
        return _REPORT_CACHE[2][section]


def _scope_id(row):return row.get('version_id') or row.get('scope_version') or row.get('id')


def _latest_scope(data):
    rows=[r for r in data.get('scope_versions',[]) if r.get('version_kind','FROZEN')=='FROZEN']
    return max(rows,key=lambda r:str(r.get('created_at') or r.get('frozen_at') or _scope_id(r)),default={})


def _member_rows(data,version):
    return [r for r in data.get('scope_members',[]) if str(r.get('scope_version') or r.get('version_id'))==str(version)]


def _stable_from_article(article):
    doc=article.get('document') or {}
    meta=doc.get('metadata') or {}
    if meta.get('weread_book_id'):return str(meta['weread_book_id'])
    try:
        biz=parse_qs(urlsplit(article.get('url','')).query).get('__biz',[''])[0]
        decoded=base64.b64decode(biz+'='*((-len(biz))%4)).decode('ascii')
        return 'MP_WXS_'+decoded if decoded.isdigit() else ''
    except (ValueError,UnicodeError):return ''


def _relevance(value):
    key=str(value or 'PENDING').upper()
    return {'相关':'RELATED','不相关':'UNRELATED','待判定':'PENDING','CONFIRMED_RELATED':'RELATED',
            'CONFIRMED_UNRELATED':'UNRELATED','UNDECIDED':'PENDING'}.get(key,key if key in ('RELATED','UNRELATED','PENDING') else 'PENDING')


def _ratio(numerator,denominator,known=True):
    return {'numerator':numerator,'denominator':denominator if known else None,
            'value':numerator/denominator if known and denominator else None,
            'status':'MEASURED_KNOWN_SUBSET' if known and denominator else 'NOT_VERIFIED'}


def _wilson(correct,total):
    if not total:return None
    z=1.959963984540054;p=correct/total
    center=(p+z*z/(2*total))/(1+z*z/total)
    half=z*math.sqrt(p*(1-p)/total+z*z/(4*total*total))/(1+z*z/total)
    return {'lower':max(0,center-half),'upper':min(1,center+half),'level':.95,'method':'Wilson'}


def quality_summary(data,version):
    batches={str(b['id']):b for b in data.get('quality_batches',[]) if str(b.get('scope_version'))==str(version)}
    reviews=[r for r in data.get('quality_reviews',[]) if str(r.get('batch_id')) in batches and r.get('independent') is True]
    checked=sum(int(r.get('checked_facts') or 0) for r in reviews)
    supported=sum(int(r.get('supported_correct') or 0) for r in reviews)
    targets=sum(int(r.get('annotated_target_facts') or 0) for r in reviews)
    recalled=sum(int(r.get('correctly_extracted') or 0) for r in reviews)
    severe=sum(len(r.get('severe_errors') or []) for r in reviews)
    return {'status':'BLOCKED_SEVERE_ERRORS' if severe else 'PENDING_INDEPENDENT_REVIEW',
            'precision_target':.98,'fact_recall_target':.95,'relevance_recall_target':.95,
            'sample_size':len({r.get('directory_id') for r in reviews}),'checked_facts':checked,'annotated_target_facts':targets,
            'precision':supported/checked if checked else None,'recall':recalled/targets if targets else None,
            'confidence_interval':{'precision':_wilson(supported,checked),'fact_recall':_wilson(recalled,targets)} if reviews else None,
            'severe_errors':severe,'relevance_recall':None,
            'reason':'仅报告独立人工复核记录；样本分层、排除文章召回和验收方确认尚待完成，不能仅凭工程测试或模型自评分通过'}


def continuous_summary(data,version,members,cutoff):
    """Only completed per-account incremental observations count, never logs."""
    today=timestamp(cutoff).astimezone(SHANGHAI).date()
    completed=defaultdict(set)
    for row in data.get('monitor_runs',[]):
        if str(row.get('scope_version'))!=str(version):continue
        if str(row.get('run_kind','')).lower() not in ('incremental','scope_incremental'):continue
        if row.get('business_state')!='COMPLETED' or not row.get('ended_at'):continue
        day=str(row.get('day_bj') or '')[:10]
        if day and day<today.isoformat():completed[day].add(str(row.get('scope_member_id')))
    known={str(m['id']) for m in members if m.get('stable_id')}
    all_resolved=bool(members) and len(known)==len(members)
    subset_days=0
    for days_back in range(1,8):
        day=(today-timedelta(days=days_back)).isoformat()
        if known and known<=completed.get(day,set()):subset_days+=1
        else:break
    observed=sorted({timestamp(r.get('created_at')).astimezone(SHANGHAI).date().isoformat() for r in data.get('logs',[]) if timestamp(r.get('created_at'))})
    return {'status':'PENDING_7_NATURAL_DAYS','required_days':7,'observed_log_dates':observed,
        'verified_consecutive_days':subset_days if all_resolved else 0,'known_account_subset_days':subset_days,
        'scope_accounts_all_resolved':all_resolved,
        'reason':'仅逐账号已完成的增量观察可计入已结束自然日；身份未解决主体、上游索引延迟与24小时处理SLA仍需分别验收，心跳不计数'}


def compile_snapshot(data,*,sections=None):
    """Pure ledger/metric compiler, used by both APIs and immutable exports."""
    cutoff=data.get('cutoff_at') or datetime.now(timezone.utc)
    scope=_latest_scope(data); version=_scope_id(scope)
    members=_member_rows(data,version) if version else []
    member_ids={str(r['id']) for r in members}
    member_by_id={}
    for member in members:member_by_id.setdefault(str(member['id']),member)
    identity_observations=[r for r in data.get('source_identity_observations',[]) if str(r.get('scope_version'))==str(version) and str(r.get('member_id')) in member_ids]
    latest_identity={}
    for observation in sorted(identity_observations,key=lambda r:str(r.get('observed_at') or '')):
        latest_identity[str(observation['member_id'])]=observation
    sources={str(r['id']):r for r in data.get('sources',[])}
    article_map={str(r['id']):r for r in data.get('articles',[])}
    current_articles={aid:r for aid,r in article_map.items() if not r.get('duplicate_of')}
    by_stable=defaultdict(list)
    for member in members:
        if member.get('stable_id'):by_stable[str(member['stable_id'])].append(member)
    current_facts=[f for f in data.get('facts',[]) if f.get('active',True) and str(f.get('article_id')) in current_articles
                   and int(f.get('article_version',1))==int(current_articles[str(f['article_id'])].get('version',1))]
    facts_by_article=defaultdict(list)
    for fact in current_facts:facts_by_article[str(fact['article_id'])].append(fact)
    extraction_keys={(str(r['article_id']),int(r.get('article_version',1))) for r in data.get('extraction_runs',[])}
    processing={(str(r['article_id']),int(r.get('article_version',1))):r for r in data.get('article_processing',[])
                if str(r.get('scope_version'))==str(version)}
    complete_templates={key for key,row in processing.items() if row.get('execution_status')=='COMPLETED' and row.get('template_status')=='COMPLETED' and not row.get('evidence_invalid')}
    directory=[]; associated=set()
    for item in data.get('directory_articles',[]):
        if str(item.get('account_id') or item.get('scope_member_id')) not in member_ids:continue
        row=dict(item); aid=str(row.get('article_id') or '')
        article=article_map.get(aid)
        if article and article.get('duplicate_of'):
            article=article_map.get(str(article['duplicate_of']),article);aid=str(article['id'])
        if article:associated.add(aid)
        member=member_by_id.get(str(row.get('account_id') or row.get('scope_member_id')),{})
        row.update(account_id=member.get('id'),subject=member.get('subject',''),stable_id=member.get('stable_id',''),
                   article_id=aid or None,scope_version=version,
                   title=row.get('title') or (article or {}).get('title',''),
                   url=row.get('url') or row.get('source_url') or (article or {}).get('url',''),
                   published_at=row.get('published_at') or (article or {}).get('published_at'),
                   relevance=_relevance(row.get('relevance')),
                   relevance_reason=row.get('relevance_reason') or row.get('relevance_basis') or row.get('decision_reason') or '尚未完成全文相关性判定',
                   integrity_status=(article or {}).get('integrity_status',row.get('content_status') or row.get('integrity_status','TITLE_ONLY')),
                   content_storage_allowed=(article or {}).get('document',{}).get('metadata',{}).get('content_storage_allowed',row.get('storage_authorized')),
                   source_kind=(article or {}).get('source_kind','wechat'),
                   provider=(article or {}).get('document',{}).get('provider',''),
                   first_discovered_at=row.get('first_discovered_at') or row.get('discovered_at') or row.get('created_at'),
                   collected_at=(article or {}).get('collected_at'),
                   supplier_visible_at=row.get('provider_visible_at'),
                   article_version=(article or {}).get('version'),
                   structured=(aid,int((article or {}).get('version',1))) in complete_templates,
                   extraction_executed=(aid,int((article or {}).get('version',1))) in extraction_keys,
                   template_status=processing.get((aid,int((article or {}).get('version',1))),{}).get('template_status','UNPROCESSED'),
                   fact_count=len(facts_by_article.get(aid,[])),
                   scope_membership='FROZEN_SCOPE')
        row['window']=window_for(row['published_at'],cutoff)
        directory.append(row)
    # Existing corpus remains visible, but unmatched originals cannot boost the
    # frozen-scope completion denominator. Assign only via a stable account id.
    for aid,article in current_articles.items():
        if aid in associated:continue
        stable=_stable_from_article(article); matches=by_stable.get(stable,[])
        member=matches[0] if matches else {}
        meta=article.get('document',{}).get('metadata',{})
        directory.append({'id':'article:'+aid,'account_id':member.get('id'),'subject':member.get('subject',''),
            'stable_id':stable,'scope_version':version,'article_key':article.get('identity_key') or aid,
            'article_id':aid,'title':article.get('title',''),'url':article.get('url',''),
            'published_at':article.get('published_at'),'window':window_for(article.get('published_at'),cutoff),
            'relevance':'PENDING','relevance_reason':'已有正文尚未关联已保存的相关性判定',
            'integrity_status':article.get('integrity_status','PARSE_FAILED'),'source_kind':article.get('source_kind',''),
            'provider':article.get('document',{}).get('provider') or meta.get('provider',''),
            'content_storage_allowed':meta.get('content_storage_allowed'),
            'first_discovered_at':article.get('collected_at'),'collected_at':article.get('collected_at'),
            'article_version':article.get('version'),
            'structured':(aid,int(article.get('version',1))) in complete_templates,
            'extraction_executed':(aid,int(article.get('version',1))) in extraction_keys,
            'template_status':processing.get((aid,int(article.get('version',1))),{}).get('template_status','UNPROCESSED'),
            'fact_count':len(facts_by_article.get(aid,[])),
            'scope_membership':'FROZEN_SCOPE' if member else 'UNMATCHED_SUPPLEMENT'})
    # An identical directory article cannot be counted twice just because it
    # belongs to two synonymous institutional registry rows.
    unique={}
    for row in directory:
        key=(row.get('stable_id') or row.get('account_id') or 'unmapped',row.get('article_key') or row.get('article_id') or row.get('url'))
        if key not in unique:unique[key]=row
        elif not unique[key].get('article_id') and row.get('article_id'):unique[key]=row
    directory=list(unique.values())
    coverage=[dict(r) for r in data.get('history_coverage',[]) if str(r.get('account_id')) in member_ids]
    exceptions=[]
    for member in members:
        snap=member.get('snapshot') or {}; source=sources.get(str(member.get('source_id')), {})
        if not member.get('stable_id'):
            exceptions.append({'kind':'ACCOUNT_IDENTITY','account_id':member['id'],'subject':member.get('subject'),
                'scope_version':version,'status':'BLOCKED','reason':member.get('blocking_reason') or member.get('blocked_reason') or member.get('blocker') or '未确认公众号稳定标识；主体仍在冻结范围中','article_id':None})
        if source.get('last_error'):
            exceptions.append({'kind':'SOURCE_ACCESS','account_id':member['id'],'subject':member.get('subject'),
                'scope_version':version,'status':'BLOCKED','reason':source['last_error'],'article_id':None})
    channel=data.get('weread_status') or {}
    if channel.get('paused') or channel.get('requests_paused') and not channel.get('ready'):
        for member in members:
            if not member.get('stable_id'):continue
            exceptions.append({'kind':'CHANNEL_ACCESS','account_id':member['id'],'subject':member.get('subject'),
                'scope_version':version,'status':'BLOCKED','reason':channel.get('diagnostic') or '微信读书通道要求本人验证，所有请求已暂停；不绕过访问控制','article_id':None})
    for transport in data.get('collection_channels',[]):
        if transport.get('state') in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED','UNCONFIGURED'):
            exceptions.append({'kind':'CHANNEL_STATE','scope_version':version,'channel_id':transport['channel_id'],
                'status':transport['state'],'reason':transport.get('reason',''),
                'next_allowed_condition':transport.get('next_allowed_condition',''),'retry_at':transport.get('retry_at')})
    for host_hold in data.get('channel_host_holds',[]):
        if host_hold.get('state') in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):
            exceptions.append({'kind':'CHANNEL_HOST_STATE','scope_version':version,'channel_id':host_hold['channel_id'],
                'host':host_hold['host'],'status':host_hold['state'],'reason':host_hold.get('reason',''),
                'next_allowed_condition':host_hold.get('next_allowed_condition',''),'retry_at':host_hold.get('retry_at')})
    for row in coverage:
        if row.get('status')!='VERIFIABLE_COMPLETE':
            member=member_by_id.get(str(row['account_id']),{})
            exceptions.append({'kind':'HISTORY_COVERAGE','account_id':row['account_id'],'subject':member.get('subject'),
                'month':row.get('month'),'scope_version':version,'status':row.get('status') or 'TOTAL_UNKNOWN',
                'reason':row.get('blocking_reason') or row.get('blocked_reason') or row.get('reason') or '历史目录总量与完整性尚未验证','article_id':None})
    for row in directory:
        if row.get('content_storage_allowed') is not True and row.get('article_id'):
            exceptions.append({'kind':'STORAGE_PERMISSION','account_id':row.get('account_id'),'subject':row.get('subject'),
                'article_id':row.get('article_id'),'url':row.get('url'),'scope_version':version,'status':'BLOCKED',
                'reason':'没有可审计的正文保存/交付授权记录，导出包仅保留元数据与证据；不按可合法获取子集成功计数'})
        if row['window']=='DATE_UNKNOWN':
            exceptions.append({'kind':'PUBLICATION_DATE','account_id':row.get('account_id'),'subject':row.get('subject'),
                'article_id':row.get('article_id'),'url':row.get('url'),'scope_version':version,'status':'PARTIAL','reason':'原始发布时间未知，不能用采集时间代替归入历史窗口'})
        if row['scope_membership']!='FROZEN_SCOPE':continue
        if row['relevance']=='PENDING':
            exceptions.append({'kind':'RELEVANCE','account_id':row.get('account_id'),'subject':row.get('subject'),
                'article_id':row.get('article_id'),'url':row.get('url'),'scope_version':version,'status':'PARTIAL','reason':row['relevance_reason']})
        if row['relevance']!='UNRELATED' and row['integrity_status']!='FULL_VERIFIED':
            exceptions.append({'kind':'FULLTEXT_OR_ASSETS','account_id':row.get('account_id'),'subject':row.get('subject'),
                'article_id':row.get('article_id'),'url':row.get('url'),'scope_version':version,'status':row['integrity_status'],
                'reason':'正文已取得，但图片/附件尚未全部核验' if row['integrity_status']=='TEXT_COMPLETE_ASSETS_PARTIAL' else '尚未取得并核验完整内容'})
        if row['relevance']=='RELATED' and row['integrity_status'] in TEXT_STATES and not row['structured']:
            exceptions.append({'kind':'EXTRACTION','account_id':row.get('account_id'),'subject':row.get('subject'),
                'article_id':row.get('article_id'),'url':row.get('url'),'scope_version':version,'status':'PARTIAL','reason':'可分析正文尚无该版本的提取执行记录'})
    in_scope=[r for r in directory if r['scope_membership']=='FROZEN_SCOPE' and r['window'] in ('HISTORICAL','INCREMENTAL')]
    ledger=Counter(r['relevance'] for r in in_scope)
    related=[r for r in in_scope if r['relevance']=='RELATED']
    legal=[r for r in related if r.get('content_storage_allowed') is True]
    original=[r for r in related if r.get('source_kind')=='wechat' and r['integrity_status']=='FULL_VERIFIED']
    original_text=[r for r in related if r.get('source_kind')=='wechat' and r['integrity_status'] in TEXT_STATES]
    # Official complements require an explicit mapping; same names or hash
    # similarity alone do not prove the WeChat article's original relationship.
    complements=[]
    for row in related:
        art=article_map.get(str(row.get('article_id')),{})
        relationship=art.get('document',{}).get('metadata',{}).get('wechat_correspondence') or {}
        if row.get('source_kind')=='official' and row['integrity_status'] in TEXT_STATES and relationship.get('verified') and relationship.get('wechat_url'):
            complements.append(row)
    usable={r.get('article_id') or r.get('article_key') for r in original_text+complements}
    matched_relations=[]
    related_by_id={}
    for row in related:related_by_id.setdefault(str(row.get('id')),row)
    for relation in data.get('source_relationships',[]):
        if relation.get('relationship') not in ('official_sync','official_reprint','same_article','issuer_reprint') or not relation.get('evidence') or not relation.get('verified_by'):continue
        target=related_by_id.get(str(relation.get('wechat_directory_id')))
        alternate=article_map.get(str(relation.get('alternate_article_id')), {})
        if target and alternate.get('source_kind')=='official' and alternate.get('integrity_status') in TEXT_STATES:
            usable.add(target.get('article_id') or target.get('article_key'))
            matched_relations.append(relation)
    structured=[r for r in related if r['integrity_status'] in TEXT_STATES and r['structured']]
    evidence=[]; delivered_facts=[]
    directory_by_article={str(r['article_id']):r for r in directory if r.get('article_id')}
    versions={(str(r['article_id']),int(r['version'])):r for r in data.get('article_versions',[])}
    paragraphs_by_version={}
    for fact in current_facts:
        aid=str(fact['article_id']); ar=article_map[aid]; manifest=directory_by_article.get(aid,{})
        version_key=(aid,int(fact['article_version']))
        if version_key not in paragraphs_by_version:
            doc=versions.get(version_key,{}).get('document') or ar.get('document',{})
            indexed={}
            for paragraph in doc.get('paragraphs',[]):indexed.setdefault(str(paragraph.get('id')),paragraph)
            paragraphs_by_version[version_key]=indexed
        paragraph=paragraphs_by_version[version_key].get(str(fact.get('paragraph_id')))
        valid=bool(paragraph and fact.get('quote') and fact['quote'] in paragraph.get('text',''))
        ev_id='ev-'+str(fact['id'])
        ev={'evidence_id':ev_id,'fact_id':fact['id'],'article_id':aid,'article_version':fact['article_version'],
            'source_url':ar.get('url'),'paragraph_id':fact.get('paragraph_id'),'quote':fact.get('quote'),
            'quote_matches_version':valid,'published_at':ar.get('published_at'),'collected_at':ar.get('collected_at'),
            'extracted_at':fact.get('extracted_at'),'publisher':ar.get('publisher'),
            'dependency_group':fact.get('evidence_group'),'independent_verification':False,
            'scope_version':version,'window':manifest.get('window','DATE_UNKNOWN'),
            'scope_membership':manifest.get('scope_membership','UNMATCHED_SUPPLEMENT')}
        evidence.append(ev)
        processing_row=processing.get((aid,int(fact['article_version'])),{})
        delivered_facts.append({**fact,'evidence_ids':[ev_id],'window':ev['window'],'scope_membership':ev['scope_membership'],
                                'template_status':processing_row.get('template_status','UNPROCESSED'),
                                'field_states':processing_row.get('field_states',{}),
                                'extraction_scope':'TEXT_ONLY_ASSETS_PENDING' if ar.get('integrity_status')=='TEXT_COMPLETE_ASSETS_PARTIAL' else 'VERIFIED_DOCUMENT'})
        if not valid:exceptions.append({'kind':'EVIDENCE','article_id':aid,'fact_id':fact['id'],'status':'BLOCKED','reason':'引句与对应版本段落不匹配，阻断该事实验收'})
    scoped_evidence=[r for r in evidence if r['scope_membership']=='FROZEN_SCOPE' and r['window'] in ('HISTORICAL','INCREMENTAL')]
    valid_evidence=sum(r['quote_matches_version'] for r in scoped_evidence)
    scope_rows=[]; account_summary=[]
    scope_by_account=defaultdict(list);coverage_by_account=defaultdict(list)
    for row in in_scope:scope_by_account[str(row.get('account_id'))].append(row)
    for row in coverage:coverage_by_account[str(row.get('account_id'))].append(row)
    gaps_by_account=Counter(str(e.get('account_id')) for e in exceptions)
    for member in members:
        source=sources.get(str(member.get('source_id')),{}); snap=member.get('snapshot') or {}
        observation=latest_identity.get(str(member['id']),{})
        scope_rows.append({**member,'scope_version':version,'target_start':HISTORY_START.isoformat(),'target_end_exclusive':HISTORY_END.isoformat(),
            'incremental_start':HISTORY_END.isoformat(),'name':member.get('account_name') or snap.get('account_name') or source.get('account_name',''),
            'aliases':member.get('aliases') or snap.get('aliases') or [],'identity_evidence':member.get('identity_evidence') or snap.get('identity_evidence') or source.get('identity_evidence',{}),
            'priority':member.get('priority') or snap.get('priority') or source.get('original_fields',{}).get('priority',''),
            'channel':member.get('collection_channel') or member.get('channel') or source.get('kind',''),'permissions':member.get('permissions') or snap.get('permissions') or source.get('capabilities',{}).get('authorization','待核对'),
            'history_capability':member.get('history_capability') or source.get('capabilities',{}).get('history','待验证'),
            'fulltext_capability':member.get('fulltext_capability') or source.get('capabilities',{}).get('full_text','待验证'),
            'blocker':member.get('blocking_reason') or member.get('blocked_reason') or member.get('blocker') or source.get('last_error',''),
            'latest_observation_state':observation.get('state','UNPROCESSED'),
            'latest_observation_at':observation.get('observed_at'),
            'latest_observation_basis':observation.get('basis',{})})
        rows=scope_by_account[str(member['id'])]
        monthly=coverage_by_account[str(member['id'])]
        counts=Counter(r['relevance'] for r in rows)
        account_summary.append({'account_id':member['id'],'subject':member.get('subject'), 'stable_id':member.get('stable_id'),
            'window_start':HISTORY_START.isoformat(),'window_end_exclusive':HISTORY_END.isoformat(),
            'directory_confidence':'VERIFIABLE_COMPLETE' if monthly and all(r.get('status')=='VERIFIABLE_COMPLETE' for r in monthly) else 'TOTAL_UNKNOWN',
            'months':len(monthly),'verified_months':sum(r.get('status')=='VERIFIABLE_COMPLETE' for r in monthly),
            'discovered':len(rows),'related':counts['RELATED'],'unrelated':counts['UNRELATED'],'pending':counts['PENDING'],
            'text_complete':sum(r['integrity_status'] in TEXT_STATES for r in rows),
            'full_verified':sum(r['integrity_status']=='FULL_VERIFIED' for r in rows),
            'structured':sum(r['structured'] for r in rows),
            'extraction_executed':sum(r.get('extraction_executed',False) for r in rows),
            'gaps':gaps_by_account[str(member['id'])]})
    metrics={'directory_discovery_rate':_ratio(len(in_scope),None,False),
        'wechat_original_fulltext':_ratio(len(original),len(related)),
        'wechat_text_complete_assets_pending':_ratio(len(original_text),len(related)),
        'content_available_with_verified_official_complements':_ratio(len(usable),len(related)),
        'authorized_subset_text_processing':_ratio(sum(r['integrity_status'] in TEXT_STATES and r['structured'] for r in legal),len(legal)),
        'all_known_related_structured':_ratio(len(structured),len(related)),
        'evidence_coverage':_ratio(valid_evidence,len(scoped_evidence))}
    overview={'status':'PARTIAL','status_label':'部分交付','scope_version':version,'cutoff_at':cutoff,
        'history_start':HISTORY_START.isoformat(),'history_end_exclusive':HISTORY_END.isoformat(),
        'incremental_start':HISTORY_END.isoformat(),'scope_frozen':bool(scope),
        'stats':{'subjects':len(members),'mapped_accounts':len({m['stable_id'] for m in members if m.get('stable_id')}),
            'unresolved_subjects':sum(not m.get('stable_id') for m in members),'account_months':len(coverage),
            'verified_account_months':sum(r.get('status')=='VERIFIABLE_COMPLETE' for r in coverage),
            'directory_articles':len(in_scope),'related':ledger['RELATED'],'unrelated':ledger['UNRELATED'],'pending_relevance':ledger['PENDING'],
            'historical_articles':sum(r['window']=='HISTORICAL' for r in in_scope),'incremental_articles':sum(r['window']=='INCREMENTAL' for r in in_scope),
            'known_fulltext':sum(r['integrity_status'] in TEXT_STATES for r in in_scope),'fully_verified':sum(r['integrity_status']=='FULL_VERIFIED' for r in in_scope),
            'current_facts':sum(f['scope_membership']=='FROZEN_SCOPE' and f['window'] in ('HISTORICAL','INCREMENTAL') for f in delivered_facts),
            'supplementary_facts':sum(f['scope_membership']!='FROZEN_SCOPE' or f['window'] not in ('HISTORICAL','INCREMENTAL') for f in delivered_facts),'exceptions':len(exceptions)},
        'ledger':{'discovered':len(in_scope),'related':ledger['RELATED'],'unrelated':ledger['UNRELATED'],'pending':ledger['PENDING'],
                  'balanced':len(in_scope)==sum(ledger.values()),'proves_publication_completeness':False},
        'metrics':metrics,'accounts':account_summary,'channel_status':channel,'collection_channels':data.get('collection_channels',[]),'verified_official_relationships':len(matched_relations),
        'identity_observations':{'total':len(identity_observations),'latest_member_count':len(latest_identity),
            'states':dict(Counter(r.get('state','UNKNOWN') for r in latest_identity.values())),
            'frozen_identity_modified':False,'candidate_links_count_as_wechat_coverage':False},
        'quality':quality_summary(data,version),
        'continuous_operation':continuous_summary(data,version,members,cutoff),
        'limitations':['历史目录实际发布总量未知，不计算全量发现率','正文与图片附件核验分别统计','未解决身份、权限或目录缺口保留在全范围台账']}
    values={'overview':overview,'scope':scope_rows,'coverage':coverage,'directory':directory,
            'exceptions':exceptions,'facts':delivered_facts,'evidence':evidence,'identity_observations':identity_observations}
    if sections is not None:
        return {key:sanitize(values[key]) for key in sections}
    return {**{key:sanitize(value) for key,value in values.items()},'raw':data}


def overview():return _page_report('overview')
def scope_manifest():return _page_report('scope')
def history_coverage():return _page_report('coverage')
def article_manifest():return _page_report('directory')
def exceptions():return _page_report('exceptions')


def _json(path,value):path.write_text(json.dumps(sanitize(value),ensure_ascii=False,indent=2,default=str),encoding='utf-8')
def _jsonl(path,rows):path.write_text(''.join(json.dumps(sanitize(r),ensure_ascii=False,default=str)+'\n' for r in rows),encoding='utf-8')


def _csv(path,rows,columns):
    with path.open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=columns,extrasaction='ignore');writer.writeheader()
        for row in rows:
            safe=sanitize(row);out={}
            for k in columns:
                value=safe.get(k,'')
                value=json.dumps(value,ensure_ascii=False,default=str) if isinstance(value,(list,dict)) else str(value) if value is not None else ''
                # Exported CSV is safe to open in spreadsheet software.
                if value.startswith(('=','+','-','@','\t','\r')):value="'"+value
                out[k]=value
            writer.writerow(out)


def _metric_text(metric):
    if metric['denominator'] is None:return '总量未知，不能计算全量比例'
    if not metric['denominator']:return '分母为零，尚不可计算'
    return f"{metric['numerator']}/{metric['denominator']}（{metric['value']:.1%}，仅已知子集）"


def acceptance_report(compiled):
    o=compiled['overview'];s=o['stats'];lines=['# 近两年数据交付验收报告','',
        '**当前状态：部分交付。尚未达到冻结范围的完整交付标准。**','',
        f"范围版本：{o['scope_version'] or '尚未冻结'}。数据截止：{o['cutoff_at']}（实际数据库时钟）。",
        f"历史窗口：{o['history_start']}（含）至 {o['history_end_exclusive']}（不含）。增量从 {o['incremental_start']}（含）起。",'',
        '文章按原始发布时间归入窗口；事件时间保留原文披露年份，不以公告或采集时间替代。','',
        f"冻结主体 {s['subjects']}；已映射稳定账号 {s['mapped_accounts']}；身份待解决主体 {s['unresolved_subjects']}。",
        f"逐账号月区间 {s['account_months']}；有可验证完整性依据 {s['verified_account_months']}。历史总发布量未知。",'',
        f"官网身份独立观察 {o['identity_observations']['latest_member_count']} 个主体；状态分布 {json.dumps(o['identity_observations']['states'],ensure_ascii=False)}。官网链接仅作候选或既有身份佐证，不改写冻结账号标识，也不计为公众号全文覆盖。",'',
        '## 目录账目', '',
        f"范围内已发现 {s['directory_articles']} = 相关 {s['related']} + 不相关 {s['unrelated']} + 待判定 {s['pending_relevance']}。",
        f"账目平衡：{'通过' if o['ledger']['balanced'] else '未通过'}；该平衡仅证明已记录目录项未漏处理，不证明实际发布内容已全部发现。",'',
        '## 分开报告的覆盖指标','',
        '| 指标 | 实际结果 |','|---|---|']
    names={'directory_discovery_rate':'历史目录全量发现率','wechat_original_fulltext':'已确认相关：公众号原文整篇核验比例',
        'wechat_text_complete_assets_pending':'已确认相关：公众号正文可读比例（附件可待核）',
        'content_available_with_verified_official_complements':'加入有对应依据的官网同步正文后可用比例',
        'authorized_subset_text_processing':'明确有权保存的已知相关文章子集：正文和结构化处理成功率',
        'all_known_related_structured':'全部已知相关文章实际结构化覆盖','evidence_coverage':'当前事实可定位版本证据覆盖'}
    for key,value in o['metrics'].items():lines.append('| '+names[key]+' | '+_metric_text(value)+' |')
    lines += ['', '以上比例不是对实际发布总量的推断。官网正文只有明确对应证据才计入内容补充，不能计为微信公众号原文抓取成功。','',
        '## 质量与连续运行','',
        '关键字段准确率98%、事实召回率95%、相关文章筛选召回率95%：均待独立人工标注抽检。样本量0，准确率、召回率和置信区间未验证；没有模型自评分。',
        '连续7个自然日逐账号更新：待观察。所有日志、真实部署配置与检查点随包交付，但心跳和临时进程不等于七日验收。','',
        '## 账号—时间—可信程度—全文—结构化—缺口','',
        '| 主体 / 账号 | 历史目录可信程度 | 已发现 | 相关 / 待判定 | 正文可读 / 全部核验 | 已结构化 | 未解决项 |',
        '|---|---|---:|---:|---:|---:|---:|']
    for a in o['accounts']:
        subject=str(a.get('subject') or '').replace('|','／').replace('\n',' ')
        lines.append(f"| {subject} | {LABELS.get(a['directory_confidence'],a['directory_confidence'])}；{a['verified_months']}/{a['months']}个月有完整性依据 | {a['discovered']} | {a['related']} / {a['pending']} | {a['text_complete']} / {a['full_verified']} | {a['structured']} | {a['gaps']} |")
    lines += ['', '## 未通过项与恢复','',
        '未确认账号、逐月目录未知、访问或保存权限、待判定、全文/图表缺口、提取遗漏及证据错误分别列于 exceptions.csv。受限来源未从范围分母移除。',
        '数据库持久队列及分页游标在 deployment/queues.jsonl 和 deployment/directory_batches.jsonl。重启服务从持久检查点继续；预算暂停或访问受限不得改为完成。',
        '当前抽检及运行观察不足，不能宣布“近两年全量覆盖”。只有验收方书面同意缩小范围，才可新建范围版本；旧版本完成率不回写。','',
        '## 数据与查询依据','',
        '本包使用同一 PostgreSQL REPEATABLE READ 只读快照读取 scope_versions、scope_members、history_coverage、directory_articles、directory_batches、articles、article_versions、facts、extraction_runs、sources、jobs 与 logs。',
        '全部 CSV/JSONL 与 fulltext 版本来自该快照；敏感凭证不在本包。正文仅在有明确本地保存/交付授权记录且实际已保存时交付；权限未记录者列为待核对，不能计入明确授权子集。本包限用户本机研究，不声明再分发权。',
        '事实保留来源依赖组，相同转载不构成多份独立证据。可追溯与忠实提取不等于发布方陈述已独立证实。','']
    return '\n'.join(lines)


def _write_package(compiled,destination):
    destination.mkdir(parents=True,exist_ok=False)
    columns={'scope_manifest.csv':('scope', ['scope_version','id','subject','stable_id','name','aliases','identity_status','identity_evidence','priority','target_start','target_end_exclusive','incremental_start','channel','permissions','history_capability','fulltext_capability','blocker','latest_observation_state','latest_observation_at','latest_observation_basis','snapshot']),
             'history_coverage.csv':('coverage',['scope_version','account_id','month','range_start','range_end','status','discovered_count','published_total','proof','blocking_reason','updated_at']),
             'article_manifest.csv':('directory',['scope_version','id','account_id','subject','stable_id','article_key','article_id','title','url','published_at','window','scope_membership','relevance','relevance_reason','integrity_status','content_storage_allowed','source_kind','provider','first_discovered_at','supplier_visible_at','collected_at','article_version','structured','extraction_executed','template_status','fact_count','processing_status']),
             'exceptions.csv':('exceptions',['scope_version','kind','account_id','subject','month','article_id','fact_id','url','status','reason','channel_id','host','retry_at','next_allowed_condition'])}
    for name,(key,headers) in columns.items():_csv(destination/name,compiled[key],headers)
    _jsonl(destination/'company_facts.jsonl',[f for f in compiled['facts'] if f['track']=='startup'])
    _jsonl(destination/'industry_facts.jsonl',[f for f in compiled['facts'] if f['track']=='industry'])
    _jsonl(destination/'evidence.jsonl',compiled['evidence'])
    _jsonl(destination/'source_identity_observations.jsonl',compiled['identity_observations'])
    _json(destination/'metrics.json',compiled['overview'])
    (destination/'acceptance_report.md').write_text(acceptance_report(compiled),encoding='utf-8')
    raw=compiled['raw']; exported=[]
    article_by_id={str(a['id']):a for a in raw.get('articles',[])}
    permissions={str(r['article_id']):r.get('content_storage_allowed') for r in compiled['directory'] if r.get('article_id')}
    article_manifests={str(r['article_id']):r for r in compiled['directory'] if r.get('article_id')}
    for version in raw.get('article_versions',[]):
        article=article_by_id.get(str(version['article_id']),{})
        doc=version.get('document') or {}; meta=doc.get('metadata') or {}
        allowed=meta.get('content_storage_allowed',permissions.get(str(version['article_id'])))
        if allowed is not True:continue
        if not doc.get('markdown') and not doc.get('html'):continue
        aid=str(version['article_id']); v=int(version['version'])
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',aid):raise ValueError('导出文章标识无效')
        folder=destination/'fulltext'/aid/('v'+str(v));folder.mkdir(parents=True)
        if doc.get('html'):(folder/'article.html').write_text(doc['html'],encoding='utf-8')
        (folder/'article.md').write_text(doc.get('markdown',''),encoding='utf-8')
        _json(folder/'document.json',doc)
        scope_record=article_manifests.get(aid,{})
        _json(folder/'manifest.json',{'article_id':aid,'version':v,'scope_version':compiled['overview']['scope_version'],
              'window':scope_record.get('window') or window_for(doc.get('published_at'),compiled['overview']['cutoff_at']),
              'scope_membership':scope_record.get('scope_membership','ARCHIVAL_ALIAS_OR_SUPPLEMENT'),
              'duplicate_of':article.get('duplicate_of'),'content_hash':version.get('content_hash'),
              'source_url':article.get('url'),'author':doc.get('author'),'publisher':article.get('publisher'),
              'local_research_storage_allowed':True,'redistribution_rights_verified':False})
        _json(folder/'assets.json',doc.get('assets',[]));_json(folder/'tables.json',doc.get('tables',[]))
        # Remote URLs stay as explicit unresolved references. No silent remote
        # media downloads or invented chart verification happen during export.
        exported.append({'article_id':aid,'version':v,'source_url':article.get('url'),
                         'content_hash':version.get('content_hash'),'created_at':version.get('created_at'),
                         'integrity_status':doc.get('integrity_status'),'asset_downloads_verified':False,
                         'duplicate_of':article.get('duplicate_of')})
    (destination/'fulltext').mkdir(exist_ok=True)
    _json(destination/'fulltext/versions.json',exported)
    deployment=destination/'deployment';deployment.mkdir()
    _jsonl(deployment/'queues.jsonl',raw.get('jobs',[]))
    _jsonl(deployment/'run_logs.jsonl',raw.get('logs',[]))
    _jsonl(deployment/'directory_batches.jsonl',raw.get('directory_batches',[]))
    _jsonl(deployment/'extraction_runs.jsonl',raw.get('extraction_runs',[]))
    _jsonl(deployment/'sources.jsonl',raw.get('sources',[]))
    _jsonl(deployment/'monitor_runs.jsonl',raw.get('monitor_runs',[]))
    _jsonl(deployment/'article_processing.jsonl',raw.get('article_processing',[]))
    _jsonl(deployment/'quality_reviews.jsonl',raw.get('quality_reviews',[]))
    _jsonl(deployment/'source_identity_observations.jsonl',compiled['identity_observations'])
    for name in ('collection_channels','channel_host_holds','channel_budget_counters','channel_budget_imports','channel_events'):
        _jsonl(deployment/(name+'.jsonl'),raw.get(name,[]))
    identity_root=(ROOT/'runtime/identity').resolve()
    for observation in compiled['identity_observations']:
        raw_path=observation.get('raw_evidence_path')
        if not raw_path:continue
        evidence_path=Path(raw_path)
        if not evidence_path.is_absolute():evidence_path=ROOT/evidence_path
        evidence_path=evidence_path.resolve()
        if not evidence_path.is_relative_to(identity_root) or not evidence_path.is_file():continue
        evidence_bytes=evidence_path.read_bytes()
        if observation.get('raw_evidence_hash') and hashlib.sha256(evidence_bytes).hexdigest()!=observation['raw_evidence_hash']:continue
        target=deployment/'identity_evidence'/evidence_path.relative_to(identity_root)
        target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(evidence_bytes)
    _json(deployment/'database_snapshot.json',{'schema':raw.get('database_schema'),'scope_version':compiled['overview']['scope_version'],
          'cutoff_at':raw.get('cutoff_at'),'isolation':'REPEATABLE READ READ ONLY','table_counts':{k:len(v) for k,v in raw.items() if isinstance(v,list)}})
    deployment_file=ROOT/'runtime/deployment.json'
    if deployment_file.exists():
        try:_json(deployment/'deployment.json',json.loads(deployment_file.read_text('utf-8-sig')))
        except ValueError:_json(deployment/'deployment.json',{'status':'UNVERIFIED','reason':'部署状态记录无法解析'})
    else:_json(deployment/'deployment.json',{'status':'UNVERIFIED','reason':'尚无实际独立部署配置记录，不能仅以心跳宣称持续运行'})
    code=deployment/'source';code.mkdir()
    paths=[*ROOT.glob('*.py'),ROOT/'schema.sql',ROOT/'requirements.txt',ROOT/'README.md',ROOT/'.env.example',*ROOT.glob('*.ps1'),*ROOT.glob('*.cmd'),*ROOT.glob('migrations/*.sql'),*ROOT.glob('web/*'),*ROOT.glob('specifications/*.txt')]
    for path in paths:
        if not path.is_file():continue
        relative=path.relative_to(ROOT);target=code/relative;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(path.read_text('utf-8-sig'),encoding='utf-8')
    checks=[]
    for path in sorted(destination.rglob('*')):
        if path.is_file():checks.append({'path':path.relative_to(destination).as_posix(),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'bytes':path.stat().st_size})
    _json(destination/'checksums.json',checks)
    return destination


def create_package():
    compiled=compile_snapshot(read_snapshot())
    package_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder=ROOT/'deliveries'/package_id
    _write_package(compiled,folder)
    archive=folder.with_suffix('.zip')
    with ZipFile(archive,'w',ZIP_DEFLATED) as z:
        for path in sorted(folder.rglob('*')):
            if path.is_file():z.write(path,path.relative_to(folder).as_posix())
    return {'package_id':package_id,'path':str(folder),'zip_path':str(archive),
            'url':'/api/delivery/package/'+package_id,'status':'PARTIAL','cutoff_at':compiled['overview']['cutoff_at']}


def package_path(package_id):
    if not re.fullmatch(r'\d{8}T\d{12}Z',str(package_id)):raise ValueError('无效交付包标识')
    path=(ROOT/'deliveries'/(package_id+'.zip')).resolve()
    if not path.is_relative_to((ROOT/'deliveries').resolve()) or not path.is_file():raise FileNotFoundError('交付包不存在')
    return path

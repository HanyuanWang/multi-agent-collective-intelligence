"""Independent, persistent collection-channel guards; no access-control bypass.

Budgets count admitted logical requests, not articles and not every redirect.
The old shared counter is retained and reconciled once rather than reset.
"""
from __future__ import annotations
import hashlib
import json
import os
import re
import math
from contextvars import ContextVar
from contextlib import contextmanager
from datetime import datetime,timezone,timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit,urlunsplit,parse_qsl,urlencode
from psycopg.types.json import Jsonb
import wi_db as db

BJ=timezone(timedelta(hours=8))
STATES={'READY','UNKNOWN','AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED','UNCONFIGURED','DEGRADED'}
POLICIES={
 'weread':('微信读书授权会话','user_session','LOCAL_POLICY',600),
 'official_articles':('公开官网正文','public','LOCAL_POLICY',600),
 'official_identity':('官网来源与身份核对','public','LOCAL_POLICY',100),
 'public_wechat':('微信公开原文与搜索','public','LOCAL_POLICY',100),
 'public_rss':('公开 RSS','public','LOCAL_POLICY',100),
 'authorized_api':('授权公众号数据 API','provider_contract','PROVIDER_CONTRACT',0),
 'authorized_rss':('已授权订阅服务','configured_subscription','LOCAL_POLICY',1000),
 'verification_search':('公开联网核验检索','public_search','LOCAL_POLICY',200),
 'verification_reads':('核验来源实访','public','LOCAL_POLICY',400),
 'article_search':('文章优先公开检索','public_search','LOCAL_POLICY',200),
 'article_body':('公开转载与报道正文','public','LOCAL_POLICY',300),
 'manual_archive':('用户合法归档文件','user_supplied_local','UNMETERED',None),
 'local_processing':('已有正文处理与入库','local_only','UNMETERED',None),
}
PRIVATE_KEY=re.compile(r'token|cookie|password|authorization|secret|skey|ticket|api.?key|database_url|^(?:vid|uid)$',re.I)
CURRENT_JOB=ContextVar('collection_channel_job',default=None)
AUTHORIZATION_PROBE=ContextVar('collection_authorization_probe',default=None)
USER_VERIFICATION_PROBE=ContextVar('collection_user_verification_probe',default=None)
SAFE_METADATA_KEYS={'authorization_kind','authorization_confirmed','credentials_configured','credential_values_saved'}


def now():return datetime.now(timezone.utc)


def _time(value):
    if isinstance(value,datetime):return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if value:
        try:return datetime.fromisoformat(str(value).replace('Z','+00:00'))
        except ValueError:return None
    return None


def reset_at(moment=None):
    current=(moment or now()).astimezone(BJ)
    return (current+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)


def retry_deadline(value,moment=None):
    """Never invent a server deadline when Retry-After is absent/invalid."""
    moment=moment or now()
    if isinstance(value,(int,float)) or str(value or '').isdigit():
        try:
            seconds=float(value)
            if not math.isfinite(seconds) or seconds<0:return None
            return moment+timedelta(seconds=max(1,seconds))
        except (ValueError,OverflowError):return None
    if value:
        try:
            deadline=parsedate_to_datetime(str(value))
            if deadline.tzinfo is None:deadline=deadline.replace(tzinfo=timezone.utc)
            return max(deadline,moment+timedelta(seconds=1))
        except (TypeError,ValueError,OverflowError):pass
    return None


def sanitize(value):
    if isinstance(value,dict):return {str(k):sanitize(v) for k,v in value.items() if str(k) in SAFE_METADATA_KEYS or not PRIVATE_KEY.search(str(k))}
    if isinstance(value,(tuple,list)):return [sanitize(v) for v in value]
    if isinstance(value,datetime):return value.isoformat()
    if not isinstance(value,str):return value
    text=value
    for key in ('WI_AUTHORIZED_API_TOKEN','WI_WERSS_TOKEN','WI_MODEL_API_KEY'):
        secret=os.getenv(key,'')
        if len(secret)>=8:text=text.replace(secret,'[REDACTED]')
    text=re.sub(r'(?i)(Bearer\s+)[^\s\"\']+',r'\1[REDACTED]',text)
    text=re.sub(r'(?i)((?:access[_-]?token|refresh[_-]?token|api[_-]?key|skey|password|secret|token)\s*[=:]\s*)[^\s,;&\"\'}]+',r'\1[REDACTED]',text)
    return text[:8000]


def _host(value):
    if not value:return ''
    try:return (urlsplit(value if '://' in str(value) else 'https://'+str(value)).hostname or '').lower()
    except ValueError:return ''


class ChannelBlocked(RuntimeError):
    stop_requests=True
    def __init__(self,channel,state,reason='',retry_at=None,next_allowed_condition='',host='',admission_blocked=False):
        self.channel_id=self.channel=channel
        self.channel_state=self.state=state
        self.retry_at=retry_at
        self.next_allowed_condition=next_allowed_condition
        self.host=self.scope_key=_host(host)
        self.admission_blocked=admission_blocked
        self.business_state='PAUSED_BUDGET' if state=='QUOTA_EXHAUSTED' else 'BLOCKED'
        super().__init__(sanitize(reason or next_allowed_condition or state))


def _limits():
    try:configuration=json.loads((db.ROOT/'delivery_config.json').read_text('utf-8'))
    except (OSError,ValueError):configuration={}
    if not isinstance(configuration,dict):configuration={}
    settings=configuration.get('channel_budgets',{})
    if not isinstance(settings,dict):settings={}
    result={k:v[3] for k,v in POLICIES.items()}
    for key,value in settings.items():
        if key in result and result[key] is not None:
            candidate=value.get('daily_limit') if isinstance(value,dict) else value
            if candidate is not None:result[key]=max(0,int(candidate))
    # A dated local allowance expires at Beijing midnight without changing the
    # persistent default, used counters, or any authorization/rate-limit hold.
    dated=configuration.get('daily_channel_budgets',{})
    overrides=dated.get(now().astimezone(BJ).date().isoformat(),{}) if isinstance(dated,dict) else {}
    if isinstance(overrides,dict):
        for key,value in overrides.items():
            if key not in POLICIES or POLICIES[key][2]!='LOCAL_POLICY' or result.get(key) is None:continue
            candidate=value.get('daily_limit') if isinstance(value,dict) else value
            # PostgreSQL stores this as INTEGER; reject booleans, fractions,
            # non-finite numbers and values outside its nonnegative range.
            if type(candidate) is int and 0<=candidate<=2147483647:
                result[key]=candidate
    if os.getenv('WI_AUTHORIZED_API_DAILY_LIMIT') is not None:
        result['authorized_api']=max(0,int(os.environ['WI_AUTHORIZED_API_DAILY_LIMIT']))
    return result


def ensure_channels():
    limits=_limits()
    with db.connection() as conn:
        for key,(name,auth,origin,_) in POLICIES.items():
            conn.execute('''INSERT INTO collection_channels(channel_id,display_name,authorization_kind,quota_origin,daily_limit)
                VALUES(%s,%s,%s,%s,%s) ON CONFLICT(channel_id) DO UPDATE SET daily_limit=EXCLUDED.daily_limit''',
                         (key,name,auth,origin,limits[key]))


def _event(conn,channel,state,reason,evidence,retry_at=None,host=''):
    conn.execute('INSERT INTO channel_events(channel_id,host,state,reason,evidence,retry_at) VALUES(%s,%s,%s,%s,%s,%s)',
                 (channel,host,state,sanitize(reason),Jsonb(sanitize(evidence or {})),retry_at))


def _set(conn,channel,state,reason,evidence,retry_at,condition,host=''):
    if state not in STATES:raise ValueError('无效采集通道状态')
    evidence=sanitize(evidence or {})
    reason=sanitize(reason)
    if host:
        conn.execute('''INSERT INTO channel_host_holds(channel_id,host,state,reason,retry_at,next_allowed_condition,evidence)
            VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(channel_id,host) DO UPDATE SET state=EXCLUDED.state,
            reason=EXCLUDED.reason,retry_at=EXCLUDED.retry_at,next_allowed_condition=EXCLUDED.next_allowed_condition,
            evidence=EXCLUDED.evidence,probe_lease_until=NULL,updated_at=now()''',
            (channel,host,state,reason,retry_at,condition,Jsonb(evidence)))
    else:
        conn.execute('''UPDATE collection_channels SET state=%s,reason=%s,evidence=%s,retry_at=%s,
            next_allowed_condition=%s,probe_lease_until=NULL,updated_at=now() WHERE channel_id=%s''',
            (state,reason,Jsonb(evidence),retry_at,condition,channel))
    _event(conn,channel,state,reason,evidence,retry_at,host)
    probe=AUTHORIZATION_PROBE.get() or USER_VERIFICATION_PROBE.get()
    if probe and probe[0]==channel:
        if evidence.get('http_status') is not None or evidence.get('request_sent') is True:
            conn.execute('''INSERT INTO channel_authorization_probes(channel_id,revision_hash,outcome) VALUES(%s,%s,%s)
                ON CONFLICT(channel_id,revision_hash) DO UPDATE SET outcome=EXCLUDED.outcome''',
                (channel,probe[1],state))
        else:
            conn.execute('UPDATE channel_authorization_probes SET outcome=%s WHERE channel_id=%s AND revision_hash=%s',
                         (state,channel,probe[1]))


@contextmanager
def authorization_probe(channel,revision):
    """One explicit normal probe per changed provider configuration, no CAPTCHA bypass."""
    if channel not in ('authorized_api','authorized_rss') or not re.fullmatch(r'[a-f0-9]{64}',str(revision)):
        raise ValueError('仅授权提供方支持显式配置复验，必须使用不可逆配置版本摘要')
    token=AUTHORIZATION_PROBE.set((channel,str(revision)))
    try:yield
    finally:AUTHORIZATION_PROBE.reset(token)


@contextmanager
def user_verification_probe(channel,revision,user_attested=False):
    """A single normal WeRead recheck after explicit completed-verification attestation.

    The caller must retain its official CAPTCHA hold and exact authenticated
    endpoint. This context neither solves verification nor marks it successful.
    """
    if user_attested is not True:
        raise ValueError('准备验证不等于已经完成；仅本人明确完成后可进行一次普通复验')
    if channel!='weread' or not re.fullmatch(r'[a-f0-9]{64}',str(revision)):
        raise ValueError('微信读书本人验证复验需要独立的有效审计版本标识')
    token=USER_VERIFICATION_PROBE.set((channel,str(revision)))
    try:yield
    finally:USER_VERIFICATION_PROBE.reset(token)


def set_state(channel,state,reason='',evidence=None,retry_at=None,next_allowed_condition='',scope_key='',host=None):
    if channel not in POLICIES:raise ValueError('未知采集通道')
    ensure_channels()
    scoped=_host(host if host is not None else scope_key)
    with db.connection() as conn:
        _set(conn,channel,state,reason,evidence,_time(retry_at),next_allowed_condition,scoped)
    return {'channel_id':channel,'state':state,'reason':sanitize(reason),'retry_at':_time(retry_at),
            'next_allowed_condition':next_allowed_condition,'host':scoped}


def classify(http_status=None,platform_code=None,category='',quota_exhausted=False):
    if quota_exhausted or category in ('quota_exhausted','local_quota'):return 'QUOTA_EXHAUSTED'
    if platform_code==-2041 or category in ('verification_required','auth_expired','access_restricted','access_denied','not_configured'):
        return 'AUTH_REQUIRED'
    if http_status==429 or category=='rate_limited':return 'RATE_LIMITED'
    if http_status in (401,403):return 'AUTH_REQUIRED'
    if category and category!='ok':return 'DEGRADED'
    if http_status and 200<=http_status<300 and platform_code in (None,0,'0',''):
        return 'READY'
    return 'DEGRADED'


def record_http_result(channel,http_status=None,response_type='',platform_code=None,retry_after=None,
                       evidence=None,reason='',host=None,category='',quota_exhausted=False,observed_at=None):
    state=classify(http_status,platform_code,category,quota_exhausted)
    deadline=retry_deadline(retry_after,_time(observed_at) or now()) if state=='RATE_LIMITED' else None
    details={**(evidence or {}),'http_status':http_status,'platform_code':platform_code,
             'response_type':response_type,'category':category,'retry_after_present':retry_after is not None}
    condition=('按服务端 Retry-After 到期后单次复验，失败继续限流且受最大尝试次数约束' if deadline else
               '服务端未给出可用重试时间；需人工确认重试条件，禁止自动轮询') if state=='RATE_LIMITED' else (
               '本人完成官方验证或提供此通道合法有效授权后，必须实际复验成功' if state=='AUTH_REQUIRED' else
               '等待此通道额度重置或提供已授权额度证明；不得扩大付费预算' if state=='QUOTA_EXHAUSTED' else '')
    # A public host restriction does not suspend other official sites.
    scoped=_host(host) if channel in ('official_articles','official_identity','public_rss','public_wechat','verification_reads','article_body') else ''
    result=set_state(channel,state,reason or ('实际 HTTP 响应通过' if state=='READY' else '上游通道请求受限'),
                     details,deadline,condition,scope_key=scoped)
    if state=='READY' and scoped:
        with db.connection() as conn:
            current=conn.execute('SELECT * FROM collection_channels WHERE channel_id=%s FOR UPDATE',(channel,)).fetchone()
            if current['state'] in ('UNKNOWN','DEGRADED'):
                _set(conn,channel,'READY','至少一个公开来源经实际响应验证；其他域名限制独立保留',
                     {**details,'successful_host':scoped},None,'')
    return result


def bootstrap_legacy_budget(day=None):
    """Reconcile once, using a matching read-only baseline where available.

    Without exact proof, identity admission observations are attributable; the
    remainder is conservatively reserved against official articles, explicitly
    not reported as an exact HTTP count. Original runtime_state is never changed.
    """
    ensure_channels()
    day=day or now().astimezone(BJ).date()
    if isinstance(day,str):day=datetime.fromisoformat(day).date()
    key='public-request-budget:'+day.isoformat()
    start=datetime.combine(day,datetime.min.time(),BJ);end=start+timedelta(days=1)
    with db.connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('channel-budget-import:'+key,))
        if conn.execute('SELECT 1 FROM channel_budget_imports WHERE legacy_key=%s',(key,)).fetchone():return None
        old=conn.execute('SELECT value,updated_at FROM runtime_state WHERE key=%s',(key,)).fetchone()
        if not old:return None
        used=max(0,int(old['value'].get('used',0)))
        count=conn.execute('''SELECT count(*) AS n FROM source_identity_observations
            WHERE request_sent AND observed_at>=%s AND observed_at<%s''',(start,end)).fetchone()['n']
        identity=min(used,count)
        allocations={'official_identity':identity,'official_articles':used-identity,'weread':0}
        method='CONSERVATIVE_REMAINDER_RESERVATION'
        evidence={'legacy_key':key,'legacy_used':used,'legacy_last_updated_at':str(old['updated_at']),
                  'observed_identity_logical_requests':count,'actual_wire_http_count_known':False,
                  'unattributed_remainder_reserved_against':'official_articles','legacy_counter_untouched':True}
        path=db.ROOT/'acceptance/channel-repair/baseline.json'
        try:
            raw=path.read_bytes();baseline=json.loads(raw)
            if baseline['database']['schema']==db.SCHEMA and _time(baseline['observed_at']).astimezone(BJ).date()==day:
                rows=baseline['database']['job_states']
                official=sum(int(r['attempts']) for r in rows if r['kind']=='acquire' and
                             (r['status'] in ('partial','failed') or (r['status']=='completed' and r['business_state']=='COMPLETED')))
                measured_identity=sum(int(r['attempts']) for r in rows if r['kind']=='source_identity' and r['status'] in ('partial','blocked','failed'))
                if official+measured_identity==used and measured_identity==count:
                    allocations={'official_identity':measured_identity,'official_articles':official,'weread':0}
                    method='RECONCILED_ADMITTED_ATTEMPTS'
                    evidence.update(baseline_path=str(path),baseline_sha256=hashlib.sha256(raw).hexdigest(),
                                    baseline_cutoff=baseline['observed_at'],quota_rejected_claims_excluded=True,
                                    unclassified_remainder=0)
        except (OSError,ValueError,KeyError,TypeError):pass
        conn.execute('INSERT INTO channel_budget_imports(legacy_key,day_bj,legacy_used,allocations,method,evidence) VALUES(%s,%s,%s,%s,%s,%s)',
                     (key,day,used,Jsonb(allocations),method,Jsonb(evidence)))
        for channel,amount in allocations.items():
            policy=conn.execute('SELECT daily_limit FROM collection_channels WHERE channel_id=%s',(channel,)).fetchone()
            conn.execute('''INSERT INTO channel_budget_counters(channel_id,day_bj,used,daily_limit,carryover_used,metadata)
              VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(channel_id,day_bj) DO UPDATE SET
              used=channel_budget_counters.used+EXCLUDED.used,
              carryover_used=channel_budget_counters.carryover_used+EXCLUDED.carryover_used,
              metadata=channel_budget_counters.metadata || EXCLUDED.metadata,updated_at=now()''',
              (channel,day,amount,policy['daily_limit'],amount,Jsonb({'legacy_import':evidence,'method':method})))
        # The old identity host counters also charged denied reservations. Only
        # saved request_sent observations may migrate to a host's admitted usage.
        host_counts={}
        for observation in conn.execute('''SELECT request_url FROM source_identity_observations
                WHERE request_sent AND observed_at>=%s AND observed_at<%s''',(start,end)).fetchall():
            host=_host(observation['request_url'])
            if host:host_counts[host]=host_counts.get(host,0)+1
        for host,amount in host_counts.items():
            conn.execute('''INSERT INTO channel_host_budget_counters(channel_id,host,day_bj,used,daily_limit)
                VALUES('official_identity',%s,%s,%s,%s) ON CONFLICT(channel_id,host,day_bj) DO UPDATE SET
                used=channel_host_budget_counters.used+EXCLUDED.used,updated_at=now()''',
                (host,day,amount,max(0,int(os.getenv('WI_IDENTITY_HOST_DAILY_PAGE_BUDGET','24')))))
        return {'day_bj':day,'used':used,'allocations':allocations,'method':method,'evidence':evidence}


def _blocked(row,channel,host='',moment=None):
    if not row:return None
    state=row['state'];moment=moment or now()
    if state in ('READY','UNKNOWN','DEGRADED'):return None
    deadline=row.get('retry_at')
    if state=='QUOTA_EXHAUSTED' and row.get('evidence',{}).get('quota_origin')=='LOCAL_POLICY' and deadline and deadline<=moment:
        return None
    if state=='RATE_LIMITED' and deadline and deadline<=moment and not (row.get('probe_lease_until') and row['probe_lease_until']>moment):
        return None
    return ChannelBlocked(channel,state,row.get('reason',''),deadline,row.get('next_allowed_condition',''),host,admission_blocked=True)


def inherit_public_hold(channel,host):
    """A new local collection budget never overrides an existing source hold."""
    if channel!='article_body' or not host:return
    hostname=_host(host);bare=hostname.removeprefix('www.')
    rows=db.rows('''SELECT * FROM channel_host_holds WHERE channel_id IN
        ('official_articles','official_identity','public_wechat','public_rss','verification_reads')
        AND host=ANY(%s) AND state IN ('AUTH_REQUIRED','RATE_LIMITED') ORDER BY updated_at DESC''',
        ([hostname,bare,'www.'+bare],))
    for row in rows:
        error=_blocked(row,channel,hostname)
        if not error:continue
        set_state(channel,row['state'],'继承已记录的来源访问限制：'+row.get('reason',''),
            evidence={'inherited_from_channel':row['channel_id'],'original_observed_at':str(row['updated_at']),
                      'request_sent':False},retry_at=row.get('retry_at'),host=hostname,
            next_allowed_condition=row.get('next_allowed_condition','先解决此来源既有访问限制'))
        raise error


def consume_request(channel,host=None):
    if channel not in POLICIES:raise ValueError('未知采集通道')
    inherit_public_hold(channel,host)
    ensure_channels();bootstrap_legacy_budget()
    host=_host(host);moment=now();day=moment.astimezone(BJ).date();blocked=None;admitted=None;auth_probe=None
    with db.connection() as conn:
        policy=conn.execute('SELECT * FROM collection_channels WHERE channel_id=%s FOR UPDATE',(channel,)).fetchone()
        blocked=_blocked(policy,channel,moment=moment)
        requested_probe=AUTHORIZATION_PROBE.get() or USER_VERIFICATION_PROBE.get()
        if blocked and blocked.channel_state=='AUTH_REQUIRED' and requested_probe and requested_probe[0]==channel:
            used_probe=conn.execute('SELECT 1 FROM channel_authorization_probes WHERE channel_id=%s AND revision_hash=%s',requested_probe).fetchone()
            if not used_probe:
                blocked=None;auth_probe=requested_probe
        scoped=conn.execute('SELECT * FROM channel_host_holds WHERE channel_id=%s AND host=%s FOR UPDATE',(channel,host)).fetchone() if host else None
        blocked=blocked or _blocked(scoped,channel,host,moment)
        if not blocked and policy['daily_limit'] is None:
            admitted={'channel_id':channel,'metered':False,'used':None,'daily_limit':None,'day_bj':day}
        if not blocked and admitted is None:
            conn.execute('INSERT INTO channel_budget_counters(channel_id,day_bj,daily_limit) VALUES(%s,%s,%s) ON CONFLICT(channel_id,day_bj) DO NOTHING',
                         (channel,day,policy['daily_limit']))
            counter=conn.execute('SELECT * FROM channel_budget_counters WHERE channel_id=%s AND day_bj=%s FOR UPDATE',(channel,day)).fetchone()
            if counter['used']>=policy['daily_limit']:
                deadline=reset_at(moment);reason='此通道本地请求预算已耗尽；其他通道与本地处理不受影响'
                condition='北京时间 '+deadline.isoformat()+' 此通道本地日额度重置后恢复原检查点'
                _set(conn,channel,'QUOTA_EXHAUSTED',reason,{'quota_origin':'LOCAL_POLICY','used':counter['used'],'limit':policy['daily_limit'],'day_bj':day.isoformat()},deadline,condition)
                blocked=ChannelBlocked(channel,'QUOTA_EXHAUSTED',reason,deadline,condition,admission_blocked=True)
            elif channel=='official_identity' and host:
                host_limit=max(0,int(os.getenv('WI_IDENTITY_HOST_DAILY_PAGE_BUDGET','24')))
                conn.execute('''INSERT INTO channel_host_budget_counters(channel_id,host,day_bj,daily_limit)
                    VALUES(%s,%s,%s,%s) ON CONFLICT(channel_id,host,day_bj) DO NOTHING''',(channel,host,day,host_limit))
                local=conn.execute('SELECT * FROM channel_host_budget_counters WHERE channel_id=%s AND host=%s AND day_bj=%s FOR UPDATE',(channel,host,day)).fetchone()
                if local['used']>=host_limit:
                    deadline=reset_at(moment);condition='此官网本地身份核对页数次日重置；其他官网不受影响'
                    _set(conn,channel,'QUOTA_EXHAUSTED',condition,{'quota_origin':'LOCAL_POLICY','used':local['used'],'limit':host_limit},deadline,condition,host)
                    blocked=ChannelBlocked(channel,'QUOTA_EXHAUSTED',condition,deadline,condition,host,admission_blocked=True)
                else:
                    conn.execute('UPDATE channel_host_budget_counters SET used=used+1,updated_at=now() WHERE channel_id=%s AND host=%s AND day_bj=%s',(channel,host,day))
            if not blocked:
                if auth_probe:
                    conn.execute('INSERT INTO channel_authorization_probes(channel_id,revision_hash) VALUES(%s,%s)',auth_probe)
                conn.execute('UPDATE channel_budget_counters SET used=used+1,daily_limit=%s,updated_at=now() WHERE channel_id=%s AND day_bj=%s',(policy['daily_limit'],channel,day))
                admitted={'channel_id':channel,'metered':True,'used':counter['used']+1,'daily_limit':policy['daily_limit'],'day_bj':day}
                if CURRENT_JOB.get():
                    conn.execute('UPDATE jobs SET network_attempts=network_attempts+1 WHERE id=%s',(CURRENT_JOB.get(),))
                if policy['state']=='QUOTA_EXHAUSTED' and policy.get('evidence',{}).get('quota_origin')=='LOCAL_POLICY':
                    _set(conn,channel,'UNKNOWN','本地日额度已重置；等待真实请求结果',{'quota_origin':'LOCAL_POLICY'},None,'允许一次普通请求验证')
                if scoped and scoped['state']=='RATE_LIMITED':
                    conn.execute('UPDATE channel_host_holds SET probe_lease_until=%s WHERE channel_id=%s AND host=%s',(moment+timedelta(minutes=1),channel,host))
                if policy['state']=='RATE_LIMITED':
                    # A single provider probe is admitted; another stays held until its result.
                    conn.execute('UPDATE collection_channels SET probe_lease_until=%s WHERE channel_id=%s',(moment+timedelta(minutes=1),channel))
                if counter['used']+1>=policy['daily_limit']:
                    deadline=reset_at(moment)
                    _set(conn,channel,'QUOTA_EXHAUSTED','此通道本地额度已全部分配；当前已接纳请求可正常完成',
                         {'quota_origin':'LOCAL_POLICY','used':counter['used']+1,'limit':policy['daily_limit'],'day_bj':day.isoformat()},
                         deadline,'北京时间 '+deadline.isoformat()+' 重置后恢复原检查点')
    if blocked:raise blocked
    return admitted


def _verification_evidence(category=None):
    result={}
    for path in sorted((db.ROOT/'runtime/history').glob('*.json'),reverse=True):
        try:
            document=json.loads(path.read_text('utf-8'));diagnostic=document.get('diagnostic',{})
            if diagnostic.get('category') in ('verification_required','auth_expired','rate_limited') and (not category or diagnostic.get('category')==category):
                return {'path':str(path),'observed_at':document.get('observed_at'),
                        'http_status':diagnostic.get('http_status'),'platform_code':diagnostic.get('platform_code'),
                        'response_type':diagnostic.get('content_type'),'category':diagnostic.get('category'),
                        'retry_after_seconds':diagnostic.get('retry_after_seconds')}
        except (OSError,ValueError):pass
    return result


def sync_status():
    ensure_channels();bootstrap_legacy_budget()
    # Only locally imposed daily limits expire automatically. Provider quotas
    # and official authorization holds never inherit this local reset rule.
    moment=now()
    with db.connection() as conn:
        for row in conn.execute("SELECT * FROM collection_channels WHERE state='QUOTA_EXHAUSTED' AND retry_at<=%s FOR UPDATE",(moment,)).fetchall():
            if row['evidence'].get('quota_origin')=='LOCAL_POLICY':
                _set(conn,row['channel_id'],'UNKNOWN','本地日额度已到重置时间；等待实际响应验证',
                     {'quota_origin':'LOCAL_POLICY','previous_retry_at':str(row['retry_at'])},None,'按新日独立预算允许正常请求')
        for row in conn.execute("SELECT * FROM channel_host_holds WHERE state='QUOTA_EXHAUSTED' AND retry_at<=%s FOR UPDATE",(moment,)).fetchall():
            if row['evidence'].get('quota_origin')=='LOCAL_POLICY':
                _set(conn,row['channel_id'],'UNKNOWN','本地官网日额度已到重置时间；等待实际响应验证',
                     {'quota_origin':'LOCAL_POLICY','previous_retry_at':str(row['retry_at'])},None,'按新日独立预算允许正常请求',row['host'])
    import wi_weread
    value=wi_weread.status();category=value.get('local_pause_category') or value.get('legacy_pause_category')
    if value.get('local_pause_active') or value.get('login_required'):
        hold=wi_weread._read(wi_weread.STATE/'request_pause.json')
        diagnostic=hold.get('diagnostic') or {}
        evidence=({'observed_at':diagnostic.get('observed_at') or hold.get('observed_at'),
                   'http_status':diagnostic.get('http_status'),'platform_code':diagnostic.get('platform_code'),
                   'response_type':diagnostic.get('content_type'),'retry_after_seconds':diagnostic.get('retry_after_seconds')}
                  if diagnostic else _verification_evidence(category))
        evidence['category']=category or 'not_configured'
        state=classify(category=category or 'not_configured')
        deadline=(wi_weread._hold_retry_at(hold) or retry_deadline(evidence.get('retry_after_seconds'),_time(evidence.get('observed_at')) or moment)) if state=='RATE_LIMITED' else None
        existing=db.one('SELECT * FROM collection_channels WHERE channel_id=%s',('weread',))
        # Keep the actual original server condition/deadline, not now+RetryAfter on every poll.
        if state=='RATE_LIMITED' and existing and existing['state']==state:deadline=existing['retry_at']
        set_state('weread',state,wi_weread.CATEGORIES.get(category,'需要本人有效授权'),evidence,deadline,
                  '本人完成官方验证或登录后进行一次真实复验，成功后才恢复' if state=='AUTH_REQUIRED' else '遵守服务端 Retry-After；没有有效时间时不自动重试')
    elif value.get('ready'):
        previous=db.one('SELECT * FROM collection_channels WHERE channel_id=%s',('weread',))
        success_at=_time((value.get('last_success') or {}).get('observed_at'))
        if previous['state']=='READY' or (success_at and success_at>=previous['updated_at']):
            set_state('weread','READY','已有真实正常读取记录且本地授权通道未受限',{'last_success':value.get('last_success'),'history_route_reachable':value.get('history_route_reachable',False)})
    for channel,url_key,flag in (('authorized_api','WI_AUTHORIZED_API_URL','WI_AUTHORIZED_API_AUTHORIZED'),('authorized_rss','WI_WERSS_FEED_URL','WI_WERSS_AUTHORIZED')):
        authorized=os.getenv(flag,os.getenv('WI_PROVIDER_AUTHORIZED',''))=='1'
        if not authorized or not os.getenv(url_key):
            set_state(channel,'AUTH_REQUIRED','尚未配置此通道的合法授权和有效服务地址',
                      {'authorization_confirmed':authorized,'endpoint_configured':bool(os.getenv(url_key))},
                      next_allowed_condition='提供合法数据授权、对应服务地址和密钥；API还须明确已有合同调用额度，不自动购买或增加付费预算')
        else:
            previous=db.one('SELECT * FROM collection_channels WHERE channel_id=%s',(channel,))
            if previous['state']=='AUTH_REQUIRED' and previous['reason']=='尚未配置此通道的合法授权和有效服务地址':
                set_state(channel,'UNKNOWN','新配置具备声明授权，等待一次真实响应验证',
                          {'authorization_confirmed':True,'endpoint_configured':True})
    for channel in ('manual_archive','local_processing'):
        current=db.one('SELECT state FROM collection_channels WHERE channel_id=%s',(channel,))
        if current['state']!='READY':set_state(channel,'READY','本地处理不使用网络额度；文件权限与正文完整性仍须逐项验证',{'network_requests':0})
    return status_rows()


def status_rows():
    day=now().astimezone(BJ).date()
    rows=db.rows('''SELECT c.*,COALESCE(b.used,0) AS used_today,b.carryover_used,b.metadata AS budget_evidence
        FROM collection_channels c LEFT JOIN channel_budget_counters b ON b.channel_id=c.channel_id AND b.day_bj=%s
        ORDER BY c.channel_id''',(day,))
    scopes=db.rows('SELECT * FROM channel_host_holds ORDER BY channel_id,host')
    for row in rows:
        row['remaining']=None if row['daily_limit'] is None else max(0,row['daily_limit']-row['used_today'])
        row['scopes']=[s for s in scopes if s['channel_id']==row['channel_id']]
        row['budget_day_bj']=day.isoformat()
    return sanitize(rows)


def channel_for_job(job):
    kind=job.get('kind','');p=job.get('payload',{})
    if p.get('channel_id') in POLICIES:return p['channel_id']
    if kind in ('weread_list','weread_read','history_backfill','scope_incremental'):return 'weread'
    if kind=='source_identity':return 'official_identity'
    if kind=='article_search':return 'article_search'
    if kind=='acquire':return ('public_wechat' if p.get('source_kind')=='wechat' else
        'article_body' if p.get('source_kind') in ('public_republication','public_media') else 'official_articles')
    if kind in ('import','document','archive_import'):return 'manual_archive'
    if kind in ('extract','history_month'):return 'local_processing'
    if kind=='discover' and job.get('source_id'):
        source=db.one('SELECT kind,url FROM sources WHERE id=%s',(job['source_id'],))
        if source:
            # A WeChat discovery job only selects an adapter or queues public
            # search. Each real adapter performs its own admission and budget.
            return {'rss':'public_rss','authorized_api':'authorized_api','official':'official_articles','wechat':'local_processing'}.get(source['kind'],'official_articles')
    return 'local_processing'


def scope_for_job(job):
    channel=job.get('channel_id') or channel_for_job(job)
    return _host(job.get('payload',{}).get('url','')) if channel in ('official_articles','official_identity','public_wechat','public_rss','verification_reads','article_body') else ''


host_for_job=scope_for_job


def mark_job_blocked(job_id,error):
    # Admission refusal is not a failed network retry. Authorization/quota
    # interruptions also do not burn the next execution after conditions change.
    refund=bool(getattr(error,'admission_blocked',False) or error.channel_state in ('AUTH_REQUIRED','QUOTA_EXHAUSTED'))
    return db.one('''UPDATE jobs SET channel_id=%s,channel_scope=%s,blocked_state=%s,blocked_condition=%s,
        resume_after=%s,status=%s,business_state=%s,error=%s,lease_until=NULL,updated_at=now()
        ,attempts=CASE WHEN %s THEN GREATEST(0,attempts-1) ELSE attempts END
        WHERE id=%s RETURNING *''',(error.channel_id,error.host,error.channel_state,error.next_allowed_condition,
        error.retry_at,error.channel_state.lower(),error.business_state,str(error),refund,job_id))


def resume_eligible_jobs(limit=200):
    """No auth guessing, counter resets, payload edits or unbounded retry loops."""
    moment=now();resumed=[];probe_scopes=set();reservations={}
    with db.connection() as conn:
        candidates=conn.execute('''SELECT j.* FROM jobs j JOIN collection_channels c ON c.channel_id=j.channel_id
            LEFT JOIN channel_host_holds h ON h.channel_id=j.channel_id AND h.host=j.channel_scope
            WHERE j.blocked_state IN ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED')
            AND NOT j.paused AND j.status NOT IN ('queued','running','completed')
            AND (j.blocked_state<>'RATE_LIMITED' OR j.resume_after IS NULL OR j.resume_after<=now())
            AND (c.state IN ('READY','UNKNOWN','DEGRADED') OR
                 (c.state IN ('RATE_LIMITED','QUOTA_EXHAUSTED') AND c.retry_at<=now()))
            AND (h.state IS NULL OR h.state IN ('READY','UNKNOWN','DEGRADED') OR
                 (h.state IN ('RATE_LIMITED','QUOTA_EXHAUSTED') AND h.retry_at<=now()))
            AND (j.blocked_state<>'AUTH_REQUIRED' OR (c.state='READY' AND (h.state IS NULL OR h.state='READY')))
            ORDER BY j.created_at
            FOR UPDATE OF j SKIP LOCKED LIMIT %s''',(max(1,min(int(limit),1000)),)).fetchall()
        for job in candidates:
            channel=job['channel_id'];policy=conn.execute('SELECT * FROM collection_channels WHERE channel_id=%s',(channel,)).fetchone()
            if not policy:continue
            host=job['channel_scope']
            scoped=conn.execute('SELECT * FROM channel_host_holds WHERE channel_id=%s AND host=%s',(channel,host)).fetchone() if host else None
            blocked=_blocked(policy,channel,moment=moment) or _blocked(scoped,channel,host,moment)
            if blocked:continue
            state=job['blocked_state']
            if state=='AUTH_REQUIRED' and (policy['state']!='READY' or (scoped and scoped['state']!='READY')):continue
            budget=conn.execute('SELECT used FROM channel_budget_counters WHERE channel_id=%s AND day_bj=%s',(channel,moment.astimezone(BJ).date())).fetchone()
            if policy['daily_limit'] is not None and (budget or {}).get('used',0)+reservations.get(channel,0)>=policy['daily_limit']:continue
            if state=='RATE_LIMITED':
                group=(channel,host)
                if group in probe_scopes or job['network_attempts']>=job['max_attempts']:continue
                if policy['state'] not in ('READY','UNKNOWN','DEGRADED') and not(policy.get('retry_at') and policy['retry_at']<=moment):continue
                if scoped and scoped['state']!='READY' and not(scoped.get('retry_at') and scoped['retry_at']<=moment):continue
                probe_scopes.add(group)
            conn.execute('''UPDATE jobs SET status='queued',business_state='RUNNING',blocked_state='',blocked_condition='',
                attempts=LEAST(attempts,network_attempts,GREATEST(0,max_attempts-1)),
                resume_after=NULL,available_at=now(),worker_token=NULL,lease_until=NULL,updated_at=now()
                WHERE id=%s''',(job['id'],))
            resumed.append(job['id'])
            reservations[channel]=reservations.get(channel,0)+1
    return {'resumed':len(resumed),'job_ids':resumed,'payloads_preserved':True,'auth_requests_sent':0}

"""Independent lawful provider and local-archive work, without WeRead requests."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
from pathlib import Path
from urllib.parse import urlsplit,parse_qs

import wi_db as db
import wi_scope as scope
import wi_providers as providers

MAX_ARCHIVE_BYTES=20_000_000


def _member(account_id,version=None):
    member=db.one('SELECT * FROM scope_members WHERE id=%s',(account_id,))
    if not member or (version and member['scope_version']!=version):
        raise ValueError('备用通道账号必须属于指定的冻结范围')
    return member


def _stable(entry):
    if entry.get('account_stable_id'):return entry['account_stable_id']
    review=str(entry.get('review_id') or '')
    if review.startswith('MP_WXS_'):
        parts=review.split('_')
        if len(parts)>=3 and parts[2].isdigit():return '_'.join(parts[:3])
    biz=parse_qs(urlsplit(entry.get('url','')).query).get('__biz',[''])[0]
    try:
        decoded=base64.b64decode(biz+'='*((4-len(biz)%4)%4),validate=True).decode()
        return 'MP_WXS_'+decoded if decoded.isdigit() else ''
    except (ValueError,UnicodeError):return ''


def _identity_error(member,entry):
    observed=_stable(entry)
    expected=member.get('stable_id','')
    if not expected:
        return '冻结主体尚缺公众号身份映射，批次保留待核对，未按名称强行绑定'
    if expected and observed and observed!=expected:
        return '供应商返回的文章稳定标识属于其他公众号，未强行关联到本账号'
    if expected and not observed:
        return '提供方未返回可核对的公众号稳定标识，保留批次待核对，不按名称强行关联'
    return ''


def _raw_entries(filename,data):
    if len(data)>MAX_ARCHIVE_BYTES:raise ValueError('合法归档目录超过20MB，请按实际批次分文件导入，任务总量不受批次限制')
    suffix=Path(filename).suffix.lower()
    text=data.decode('utf-8-sig')
    if suffix=='.csv':rows=list(csv.DictReader(io.StringIO(text)))
    elif suffix in ('.jsonl','.ndjson'):
        rows=[json.loads(line) for line in text.splitlines() if line.strip()]
    elif suffix=='.json':
        payload=json.loads(text)
        rows=payload.get('articles') if isinstance(payload,dict) else payload
    else:raise ValueError('目录归档支持CSV、JSON或JSONL；正文文件使用既有HTML/Markdown/PDF导入')
    if not isinstance(rows,list):raise ValueError('合法目录归档需要 articles 数组或逐行文章记录')
    return rows


def _normalize_archive_entry(row):
    if not isinstance(row,dict):raise ValueError('目录项必须是对象')
    result=providers._entry(row)
    result['account_stable_id']=str(row.get('account_stable_id') or row.get('book_id') or '')
    provenance=row.get('archive_provenance')
    if isinstance(provenance,dict):
        result['archive_provenance']={k:str(provenance[k]) for k in
            ('original_article_path','original_article_sha256','original_summary_path','original_summary_sha256','original_acquisition_method') if provenance.get(k)}
    return result


def _body_document(entry,method,storage_authorized,permission_reason):
    from wi_acquisition import parse_document
    if entry.get('html'):
        # Parse the actual article DOM, then preserve how it was acquired.
        kind='wechat' if urlsplit(entry['url']).hostname=='mp.weixin.qq.com' else 'official'
        document=parse_document(entry['html'],entry['url'],source_kind=kind,format='html',title=entry.get('title',''))
    elif entry.get('markdown'):
        document=parse_document(entry['markdown'],entry['url'],source_kind='manual',format='markdown',title=entry.get('title',''))
    else:return None
    original_kind=document['source_kind']
    # Imported/bridge content does not pretend to be a new direct WeChat fetch.
    if method=='manual_authorized_archive':document['source_kind']='manual'
    document['title']=document.get('title') or entry.get('title','')
    document['publisher']=document.get('publisher') or entry.get('publisher','')
    document['author']=document.get('author') or entry.get('author','')
    document['published_at']=document.get('published_at') or entry.get('published_at')
    document['acquisition_method']=method
    document['allow_model']=False
    document.setdefault('metadata',{}).update(provider=method,original_source_kind=original_kind,
        content_storage_allowed=bool(storage_authorized),permission_reason=permission_reason,
        live_direct_wechat_fetch=False,privacy='local_only' if method=='manual_authorized_archive' else 'authorized_provider',
        provider_visible_at=entry.get('provider_visible_at'))
    if method in ('qovia','jason_cache'):
        document.update(source_kind='authorized_feed',integrity_status='PARTIAL_CONTENT',analysis_allowed=False)
        document['metadata'].update(body_complete=False,full_body_independently_checked=False,
            acquisition_source_type='AUTHORIZED_PROVIDER',record_type='ARTICLE')
    if entry.get('archive_provenance'):document['metadata']['archive_provenance']=entry['archive_provenance']
    if not storage_authorized:
        document.update(html='',markdown='',paragraphs=[],tables=[],assets=[],analysis_allowed=False,integrity_status='TITLE_ONLY')
    return document


def _queue_body(member,entry,directory,channel,storage_authorized,permission_reason):
    method='manual_authorized_archive' if channel=='manual_archive' else channel
    document=_body_document(entry,method,storage_authorized,permission_reason)
    payload={'account_id':member['id'],'scope_version':member['scope_version'],'directory_id':directory['id'],
             'channel_id':channel,'acquisition_method':method}
    if document is not None:
        payload['document']=document
        if channel in ('qovia','jason_cache'):payload['channel_id']='local_processing'
        return db.enqueue('document',payload,'fallback-document:'+channel+':'+directory['id']+':'+document.get('content_hash',''),member.get('source_id'))
    if not storage_authorized:
        db.one("UPDATE directory_articles SET processing_status='BLOCKED',permission_reason=%s WHERE id=%s RETURNING id",
               (permission_reason or '正文保存权限尚未确认；未以标题或摘要代替正文',directory['id']))
        return None
    # The public link route has its own independent authorization/risk/quota state.
    payload.update(url=entry['url'],source_kind='wechat' if urlsplit(entry['url']).hostname=='mp.weixin.qq.com' else 'official',store_content=True)
    payload['channel_id']='public_wechat' if payload['source_kind']=='wechat' else 'official_articles'
    return db.enqueue('acquire',payload,'fallback-url:'+directory['id'],member.get('source_id'))


def save_lead(member,entry,provider,batch,identity_reason,storage_authorized=False,permission_reason=''):
    """Persist an observed provider URL without inventing a search or account ID."""
    from wi_article_search import normalize_result
    from wi_channels import sanitize
    row=normalize_result({**entry,'snippet':entry.get('summary',''),
                          'account_name_hint':entry.get('publisher','')})
    if row is None:raise ValueError('提供方条目没有可保存的真实公开文章地址')
    metadata=sanitize({'record_type':row['record_type'],'identity_verified':False,
        'account_attribution_status':'UNVERIFIED','provider':provider,
        'candidate_account_id':member.get('id'),'candidate_scope_version':member.get('scope_version'),
        'observed_stable_id':_stable(entry),'expected_stable_id':member.get('stable_id',''),
        'identity_reason':identity_reason,'provider_batch_id':batch['id'],
        'content_storage_allowed':bool(storage_authorized),'permission_reason':permission_reason,
        'publisher':entry.get('publisher',''),'actual_search':False})
    evidence={'url':row['url'],'title':row['title'],'summary':row['snippet'],
              'published_at':str(row['published_at']) if row['published_at'] else None,**metadata}
    evidence_hash=hashlib.sha256(json.dumps(evidence,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    with db.connection() as conn:
        lead=conn.execute("""INSERT INTO article_leads(id,canonical_url,url,title,snippet,published_at,
            account_name_hint,account_id,attribution_status,source_kind,original_wechat_url,metadata)
            VALUES(%s,%s,%s,%s,%s,%s,%s,NULL,'UNVERIFIED',%s,%s,%s)
            ON CONFLICT(canonical_url) DO UPDATE SET last_seen_at=now()
            RETURNING *, (xmax=0) AS inserted""",(db.uid(),row['url'],row['url'],row['title'],row['snippet'],
            row['published_at'],row['account_name_hint'],row['source_kind'],row['original_wechat_url'],db.Jsonb(metadata))).fetchone()
        observation=conn.execute("""INSERT INTO article_provider_observations(id,lead_id,provider,batch_id,
            evidence_hash,identity_reason,metadata) VALUES(%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(evidence_hash) DO NOTHING RETURNING id""",
            (db.uid(),lead['id'],provider,batch['id'],evidence_hash,identity_reason,db.Jsonb(evidence))).fetchone()
        if observation is None:observation=conn.execute('SELECT id FROM article_provider_observations WHERE evidence_hash=%s',(evidence_hash,)).fetchone()
        metadata.update(provider_observation_id=observation['id'],provider_batch_id=batch['id'])
        conn.execute("""UPDATE article_leads SET metadata=metadata || %s,
            title=CASE WHEN title='' THEN %s ELSE title END,
            snippet=CASE WHEN snippet='' THEN %s ELSE snippet END WHERE id=%s""",
            (db.Jsonb({'provider_observation_id':observation['id'],'provider_batch_id':batch['id']}),
             row['title'],row['snippet'],lead['id']))
    db.enqueue('research_index',{'lead_id':lead['id'],'channel_id':'local_processing',
        'provider_observation_id':observation['id']},'research-provider-lead:'+lead['id']+':'+observation['id'])
    return {**lead,'provider_observation_id':observation['id'],'observed_metadata':metadata}


def _queue_unattributed_body(entry,lead,provider,storage_authorized,permission_reason):
    # Metadata-only permission never persists body bytes or schedules a fetch.
    if not storage_authorized:return None
    method='manual_authorized_archive' if provider=='manual_archive' else provider
    document=_body_document(entry,method,True,permission_reason)
    payload={'lead_id':lead['id'],'provider_observation_id':lead['provider_observation_id'],
        'acquisition_method':method,'account_attribution_status':'UNVERIFIED','allow_model':False}
    if document is not None:
        document.setdefault('metadata',{}).update({k:v for k,v in lead['observed_metadata'].items() if k!='record_type'})
        document['metadata']['record_type']='ARTICLE'
        document['metadata']['provider_observation_id']=lead['provider_observation_id']
        payload.update(document=document,channel_id='local_processing')
        return db.enqueue('document',payload,'provider-lead-document:'+provider+':'+lead['id']+':'+document.get('content_hash',''))
    kind='wechat' if urlsplit(entry['url']).hostname=='mp.weixin.qq.com' else 'official'
    payload.update(url=entry['url'],source_kind=kind,store_content=True,
        title=entry.get('title',''),published_at=entry.get('published_at'),publisher=entry.get('publisher',''),
        channel_id='public_wechat' if kind=='wechat' else 'official_articles')
    return db.enqueue('acquire',payload,'provider-lead-url:'+lead['id'])


def _save_entries(member,entries,provider,batch,storage_authorized,permission_reason):
    accepted=[];rejected=[];jobs=[];leads=[];unattributed=[];new_leads=0
    for index,raw in enumerate(entries):
        try:
            entry=_normalize_archive_entry(raw)
            problem=_identity_error(member,entry)
            if problem:
                lead=save_lead(member,entry,provider,batch,problem,storage_authorized,permission_reason)
                leads.append(lead['id']);new_leads+=int(bool(lead.get('inserted')))
                unattributed.append({'row':index+1,'lead_id':lead['id'],'reason':problem,
                    'provider_observation_id':lead['provider_observation_id']})
                item=_queue_unattributed_body(entry,lead,provider,storage_authorized,permission_reason)
                if item:jobs.append(item['id'])
                continue
            directory=scope.record_directory_entry(member['id'],{
                **{k:v for k,v in entry.items() if k not in ('html','markdown')},
                'acquisition_channel':provider,'storage_authorized':bool(storage_authorized),
                'permission_reason':permission_reason,'relevance':'PENDING',
                'relevance_reason':'需根据实际正文判定；标题、摘要和供应商索引不等于完整文章'},batch['id'],member['scope_version'])
            item=_queue_body(member,entry,directory,provider,storage_authorized,permission_reason)
            if item:jobs.append(item['id'])
            accepted.append(directory['id'])
        except (ValueError,TypeError,KeyError) as exc:
            # Preserve row number and error evidence; never log an untrusted row,
            # which may contain a provider's credential-bearing metadata.
            rejected.append({'row':index+1,'reason':str(exc)[:250]})
    if rejected or unattributed:
        db.one('UPDATE directory_batches SET details=details || %s WHERE id=%s RETURNING id',
               (db.Jsonb({'rejected_entries':rejected,'rejected_count':len(rejected),'unattributed_entries':unattributed}),batch['id']))
    return {'directory_ids':accepted,'lead_ids':leads,'new_article_leads':new_leads,'unattributed_entries':unattributed,'body_job_ids':jobs,'rejected_entries':rejected}


def import_directory_archive(account_id,filename,data,storage_authorized=False,permission_reason=''):
    """Import an actually supplied lawful archive, with no network/budget use."""
    if storage_authorized and not permission_reason.strip():
        raise ValueError('确认正文保存授权时需要保留权限依据及用途')
    member=_member(account_id)
    rows=_raw_entries(filename,data)
    # Public directory metadata is retained; embedded body stays only in local
    # document jobs, not in a batch that might later be treated as title index.
    normalized=[];format_errors=[]
    for index,row in enumerate(rows):
        try:normalized.append(_normalize_archive_entry(row))
        except (ValueError,TypeError,KeyError) as exc:format_errors.append({'row':index+1,'reason':str(exc)[:250]})
    public_rows=[{k:v for k,v in row.items() if k not in ('html','markdown')} for row in normalized]
    batch=scope.record_batch(member['id'],'manual_archive',
        {'filename':Path(filename).name,'file_sha256':hashlib.sha256(data).hexdigest(),'network_request':False},
        {'articles':public_rows,'format_errors':format_errors,'request_sent':False},
        status='PARTIAL',end_basis='supplied_file_ended_not_publication_history_complete',
        details={'directory_complete':False,'storage_authorized':bool(storage_authorized),'permission_reason':permission_reason})
    result=_save_entries(member,normalized,'manual_archive',batch,storage_authorized,permission_reason)
    result['rejected_entries']=format_errors+result['rejected_entries']
    return {'delivery_status':'PARTIAL','channel_id':'manual_archive','channel_state':'READY','batch_id':batch['id'],
            'scope_version':member['scope_version'],'account_id':member['id'],'discovered':len(result['directory_ids'])+len(result['lead_ids']),
            'directory_complete':False,'request_sent':False,'checkpoint':{'file_sha256':hashlib.sha256(data).hexdigest(),'rows':len(rows)},**result}


def run_fallback_job(job):
    """One independent provider page; successful cursors persist as follow-up jobs."""
    payload=job.get('payload',{})
    member=_member(payload.get('account_id'),payload.get('scope_version'))
    channel=payload.get('channel_id') or payload.get('provider') or 'authorized_api'
    if channel not in ('authorized_api','authorized_rss'):
        raise ValueError('备用任务需要明确的授权 API 或订阅通道')
    cursor=payload.get('cursor')
    try:
        page=providers.configured_page('rss' if channel=='authorized_rss' else 'authorized_api',
                 query=payload.get('query',''),account=member.get('account_name') or member['subject'],cursor=cursor)
    except providers.ProviderFailure as exc:
        batch=scope.record_batch(member['id'],channel,{'cursor':cursor},
            {'articles':[],'request_sent':exc.http_status is not None,'http_status':exc.http_status,
             'response_type':exc.response_type,'channel_state':exc.channel_state},
            cursor_in={'cursor':cursor},cursor_out={'cursor':cursor},status=exc.channel_state,
            details={'condition':str(exc),'directory_complete':False})
        return {'delivery_status':exc.business_state,'channel_id':channel,'channel_state':exc.channel_state,
                'reason':str(exc),'batch_id':batch['id'],'account_id':member['id'],
                'checkpoint':{'cursor':cursor},'directory_complete':False,'retry_at':exc.retry_at}
    entries=page['articles']
    public_rows=[{k:v for k,v in e.items() if k not in ('html','markdown')} for e in entries]
    batch=scope.record_batch(member['id'],channel,{'cursor':cursor,'account':member.get('account_name')},
        {'articles':public_rows,'request_sent':True,'directory_complete':False},
        cursor_in={'cursor':cursor},cursor_out={'cursor':page.get('next_cursor')},status='PARTIAL',
        end_basis='provider_page_end_without_independent_directory_guarantee' if not page.get('has_more') else '',
        details={'provider_scope':page.get('provider_scope'),'directory_complete':False})
    storage=payload.get('storage_authorized') is True
    reason=payload.get('permission_reason','')
    if storage and not reason:storage=False;reason='提供方已可读，但具体正文存储使用权限尚未确认'
    result=_save_entries(member,entries,channel,batch,storage,reason)
    if page.get('has_more'):
        continuation={**payload,'cursor':page['next_cursor']}
        run_id=payload.get('run_id') or job['id']
        continuation['run_id']=run_id
        key='fallback-page:'+channel+':'+run_id+':'+hashlib.sha256(str(page['next_cursor']).encode()).hexdigest()
        result['continuation_job_id']=db.enqueue('fallback_discover',continuation,key,member.get('source_id'))['id']
    return {'delivery_status':'PARTIAL','channel_id':channel,'channel_state':'READY','batch_id':batch['id'],
            'scope_version':member['scope_version'],'account_id':member['id'],'discovered':len(result['directory_ids'])+len(result['lead_ids']),
            'directory_complete':False,'checkpoint':{'cursor':page.get('next_cursor')},**result}

"""Article-first search: actual queries, immutable observations, unbound leads.

Bing public RSS is a bounded fallback, not a full history API. Operator web-tool
results can be imported with their actual tool reference and raw response hash.
The latter is explicitly not a headless deployment of Codex's search tool.
"""
from __future__ import annotations
import hashlib,json,re,sys
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.parse import urlsplit,urlencode,parse_qs,urlunsplit
from xml.etree import ElementTree as ET
from bs4 import BeautifulSoup
import wi_db as db
import wi_channels as channels
from wi_acquisition import canonical_url,fetch_public,is_directory_url
from wi_scope import parse_timestamp

VERSION='article-first-search-1.0'
BJ=timezone(timedelta(hours=8))
TOPICS=('AI Agent','RSI','自进化模型','自动化科研','AI for Science','大模型','推理模型','多模态',
        '具身智能','机器人','AI芯片','GPU','AI编译器','推理优化','AI Coding','金融AI','医疗AI','企业级AI应用','开源模型 Benchmark')
NEGATIVE=re.compile(r'字典|词典|拼音|笔顺|组词|汉语|释义|的意思|的解释|\bdictionary\b|\bdefinition\b',re.I)

def digest(value):
    if not isinstance(value,str):value=json.dumps(value,ensure_ascii=False,sort_keys=True,default=str)
    return hashlib.sha256(value.encode('utf-8')).hexdigest()
def jb(value):return db.Jsonb(json.loads(json.dumps(value,ensure_ascii=False,default=str)))


def _db_projection(value):
    """PostgreSQL text/JSONB cannot contain NUL; raw evidence is never edited."""
    if isinstance(value,str):return value.replace('\x00','\ufffd')
    if isinstance(value,list):return [_db_projection(v) for v in value]
    if isinstance(value,tuple):return tuple(_db_projection(v) for v in value)
    if isinstance(value,dict):
        projected={}
        for key,item in value.items():
            safe_key=_db_projection(key)
            if safe_key in projected:raise ValueError('NUL replacement causes ambiguous JSON keys; original evidence retained')
            projected[safe_key]=_db_projection(item)
        return projected
    return value


def _nul_count(value):
    if isinstance(value,str):return value.count('\x00')
    if isinstance(value,(list,tuple)):return sum(_nul_count(v) for v in value)
    if isinstance(value,dict):return sum(_nul_count(k)+_nul_count(v) for k,v in value.items())
    return 0


def _unsafe_nul_url(value):
    return isinstance(value,str) and ('\x00' in value or re.search(r'%00',value,re.I) is not None)


def _database_search_payload(payload,evidence_path,evidence_hash):
    projected=_db_projection(payload);count=_nul_count(payload)
    rejected=[]
    for index,item in enumerate(payload['results']):
        if isinstance(item,dict) and _unsafe_nul_url(item.get('url')):
            projected['results'][index]['url']=''
            projected['results'][index]['fetch_allowed']=False
            projected['results'][index]['url_rejected_reason']='NUL_OR_PERCENT_ENCODED_NUL'
            rejected.append(index)
    if count or rejected:
        original_raw=payload['proof'].get('raw_tool_text')
        db_raw=projected['proof'].get('raw_tool_text')
        projected['proof']['database_projection']={
            'version':'search-db-nul-projection-1.0','nul_replacement':'U+FFFD',
            'nul_codepoints_replaced':count,'original_evidence_path':str(evidence_path),
            'original_evidence_sha256':hashlib.sha256(Path(evidence_path).read_bytes()).hexdigest(),
            'original_payload_text_sha256':evidence_hash,'rejected_url_result_indexes':rejected,
            'raw_tool_text_original_sha256':digest(original_raw) if isinstance(original_raw,str) else None,
            'raw_tool_text_database_sha256':digest(db_raw) if isinstance(db_raw,str) else None,
            'original_raw_tool_sha256_preserved_for_idempotence':True,
            'results_database_sha256':digest(projected['results']),
            'unsafe_nul_url_policy':'reject_from_leads_and_requests; preserve_in_original_evidence'}
    return projected


def _original_tool_text(observation):
    """Recover original bytes only from the hash-bound, controlled payload file."""
    proof=observation['proof'];raw=proof.get('raw_tool_text','')
    if raw and digest(raw)==proof.get('raw_tool_sha256'):return raw
    projection=proof.get('database_projection') or {}
    if projection.get('version')!='search-db-nul-projection-1.0':raise ValueError('原工具输出哈希不符')
    path=Path(observation.get('raw_evidence_path') or '').resolve()
    if not path.is_relative_to((db.ROOT/'runtime'/'article-search').resolve()):raise ValueError('原始搜索证据路径不在受控目录')
    source_bytes=path.read_bytes();body=path.read_text('utf-8');source_hash=digest(body)
    if (source_hash!=observation.get('evidence_hash')
        or hashlib.sha256(source_bytes).hexdigest()!=projection.get('original_evidence_sha256')):
        raise ValueError('原始搜索证据文件哈希不符')
    saved=json.loads(body);original=saved.get('proof',{}).get('raw_tool_text','')
    if (not original or digest(original)!=proof.get('raw_tool_sha256')
        or _db_projection(saved.get('proof',{}).get('tool_ref_id'))!=proof.get('tool_ref_id')):
        raise ValueError('原始工具搜索回执身份或哈希不符')
    return original

def month_windows(start,end):
    start=parse_timestamp(start);end=parse_timestamp(end)
    if start is None or end is None or start>=end:raise ValueError('需要有时区且开始早于结束的回溯窗口')
    cursor=start.astimezone(BJ).replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    while cursor<end:
        after=cursor.replace(year=cursor.year+(cursor.month==12),month=cursor.month%12+1)
        yield max(start,cursor),min(end,after)
        cursor=after

def query_for(subject,start,end,path='B',strict_wechat=False):
    # Query dates are search hints, never an article's publication evidence.
    first=start.astimezone(BJ).date().isoformat();local_end=end.astimezone(BJ)
    last=(local_end.date()+timedelta(days=bool(local_end.hour or local_end.minute or local_end.second))).isoformat()
    base='"'+subject+'" '+('融资 创业 人工智能' if path=='C' else '公众号 人工智能')
    return base+' after:'+first+' before:'+last+(' site:mp.weixin.qq.com/s' if strict_wechat else '')

def create_campaign(window_start='2025-01-01T00:00:00+08:00',window_end=None,parameters=None):
    end=window_end or datetime.now(BJ).isoformat();start=parse_timestamp(window_start);end=parse_timestamp(end)
    if start is None or end is None or start>=end:raise ValueError('回溯窗口无效')
    return db.one('''INSERT INTO article_search_campaigns(id,window_start,window_end,parameters)
        VALUES(%s,%s,%s,%s) RETURNING *''',(db.uid(),start,end,jb(parameters or {'article_first':True,'identity_not_required':True})))

def ensure_shard(campaign_id,subject,start,end,*,path='B',account_id=None,provider='web_tool_bridge',query=None,cursor=None):
    if path not in ('A','B','C'):raise ValueError('未知搜索路径')
    query=query or query_for(subject,start,end,path)
    key=digest([campaign_id,subject,str(start),str(end),path,provider,query,cursor or {}])
    return db.one('''INSERT INTO article_search_shards(id,campaign_id,shard_key,path,source_subject,account_id,
      window_start,window_end,query,provider,cursor,status) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT(shard_key) DO UPDATE SET shard_key=EXCLUDED.shard_key RETURNING *''',
      (db.uid(),campaign_id,key,path,_db_projection(subject),account_id,start,end,_db_projection(query),_db_projection(provider),jb(_db_projection(cursor or {})),
       'NEEDS_OPERATOR_SEARCH' if provider=='web_tool_bridge' else 'QUEUED'))

def seed_campaign(campaign_id,*,provider='bing_public_rss',include_members=True,include_topics=True,include_companies=True,research_config=None):
    campaign=db.one('SELECT * FROM article_search_campaigns WHERE id=%s',(campaign_id,))
    if not campaign:raise ValueError('批次不存在')
    subjects=[]
    if include_members:
        subjects += [{'subject':r['account_name'] or r['subject'],'account_id':r['id'],
                      'path':'A' if r['stable_id'] else 'B'} for r in db.rows('SELECT * FROM scope_members ORDER BY id')]
    strategy_version=None
    if include_topics:
        from wi_research_search import balanced_topic_specs,build_query,VERSION as strategy_version
        config=research_config if research_config is not None else (campaign.get('parameters') or {}).get('research_search',{})
        subjects += [{'subject':spec['topic'],'path':'C','account_id':None,'research_spec':spec}
                     for spec in balanced_topic_specs(TOPICS,config)]
    if include_companies:
        subjects += [{'subject':r['canonical_name'],'path':'C','account_id':None} for r in db.rows(
            "SELECT DISTINCT canonical_name FROM verified_entities WHERE entity_type='Company' AND review_status='AGENT_VERIFIED'")]
    shards=[];jobs=[];track_counts={'startup':0,'industry':0}
    for subject in subjects:
        for start,end in month_windows(campaign['window_start'],campaign['window_end']):
            spec=subject.get('research_spec');extra={}
            if spec:
                extra={'query':build_query(topic=spec['topic'],track=spec['track'],start=start,end=end,dimension=spec['dimension']),
                       'cursor':{'research_strategy':spec}}
                track_counts[spec['track']]+=1
            shard=ensure_shard(campaign_id,subject['subject'],start,end,path=subject['path'],account_id=subject['account_id'],provider=provider,**extra)
            shards.append(shard['id'])
            if provider!='web_tool_bridge':
                payload={'shard_id':shard['id'],'channel_id':'article_search'}
                if spec:payload.update(research_track=spec['track'],research_strategy_version=strategy_version)
                jobs.append(db.enqueue('article_search',payload,'article-search:'+shard['id'])['id'])
    return {'campaign_id':campaign_id,'shards':len(shards),'jobs':len(jobs),'actual_searches_executed':0,
            'network_requests':0,'coverage_complete':False,'planned_track_counts':track_counts,
            'research_strategy_version':strategy_version,'note':'计划分片不是检索或文章成果'}


def normalize_result(item):
    if not isinstance(item,dict) or not item.get('url'):return None
    if _unsafe_nul_url(item['url']):return None
    try:url=canonical_url(item['url'])
    except Exception:return None
    host=(urlsplit(url).hostname or '').lower();path=urlsplit(url).path
    if host.endswith(('bing.com','google.com','sogou.com','baidu.com')):return None
    title=str(item.get('title') or '').strip();snippet=str(item.get('snippet') or item.get('description') or '').strip()
    if NEGATIVE.search(title):return None
    original=item.get('original_wechat_url') or ''
    if _unsafe_nul_url(original):original=''
    if original:
        try:
            original=canonical_url(original)
            if urlsplit(original).hostname!='mp.weixin.qq.com':original=''
        except Exception:original=''
    wechat=host=='mp.weixin.qq.com' and (path=='/s' or path.startswith('/s/'))
    if host=='mp.weixin.qq.com' and not wechat:return None
    if wechat:
        params=parse_qs(urlsplit(url).query)
        short_id=path.removeprefix('/s/') if path.startswith('/s/') else ''
        if not (re.fullmatch(r'[A-Za-z0-9_-]{8,128}',short_id)
                or (path=='/s' and all(params.get(k) for k in ('__biz','mid','idx','sn')))):return None
    # Public source citations sometimes retain HTTP; use the same article's
    # canonical TLS URL, while retaining the cited URL in the observation.
    if wechat and urlsplit(url).scheme=='http':
        p=urlsplit(url);url=urlunsplit(('https',p.netloc,p.path,p.query,''))
    kind='wechat' if wechat else str(item.get('source_kind') or 'public_republication')
    if kind not in ('wechat','official','public_republication','public_media'):kind='public_republication'
    directory=(is_directory_url(url) or path in ('','/')
        or re.search(r'^/(?:project|projects|company|companies|funding|accounts)(?:/|\.|$)',path,re.I)
        or host=='pitchhub.36kr.com' or 'wikipedia.org' in host or host.startswith('wiki.')
        or re.search(r'/(?:wiki|tags?|category|categories|ventures|sites|column|podcast|about|about-us|company-profile|portfolio|contact|team)(?:/|\.|$)',path,re.I)
        or re.search(r'/ir/\d+/finance\.html$',path,re.I)
        or re.fullmatch(r'/20\d{2}(?:/|%2[fF])\d{1,2}/?',path))
    news_shape=bool(wechat or re.search(r'/(?:p|articles?|news|insights?|blog|posts?|stories|press|view)(?:/|_)|/20\d{2}(?:/|-)\d|newsDetail|newDetail|/h-nd-|/nd\.jsp|/t/topic/|\.(?:s?html|php)$',path,re.I))
    from wi_research_search import classify_research_material
    material=classify_research_material(url,declared_type=item.get('research_material_type'))
    record_type=('DOCUMENT_LINK' if material else 'DISCOVERY_PAGE' if directory
                 else 'ARTICLE_LEAD' if news_shape else 'UNCLASSIFIED_PAGE')
    return _db_projection({'url':url,'canonical_url':url,'title':title,'snippet':snippet,
            'published_at':parse_timestamp(item.get('published_at')),'source_kind':kind,
            'original_wechat_url':url if wechat else original,
            'record_type':record_type,**(material or {}),
            'attribution_statement':str(item.get('attribution_statement') or ''),
            'publisher':str(item.get('publisher') or ''),'account_name_hint':str(item.get('account_name_hint') or '')})

def relevant_results(subject,results):
    selected=[]
    for item in results:
        row=normalize_result(item)
        if row is None:continue
        text=row['title']+' '+row['snippet']
        # Preserve exact subject terms; an account name in search input isn't
        # proof that an unrelated result was published by that account.
        pattern=r'(?<![A-Za-z0-9])'+re.escape(subject)+r'(?![A-Za-z0-9])'
        if re.search(pattern,text,re.I):selected.append(row)
    return selected

def save_search_results(shard,results,*,provider,proof,job_id=None,http_status=None,response_type=None,status='SEARCHED_PARTIAL',enqueue_bodies=True):
    reused=proof.get('execution_reused') is True
    if reused:
        prior=db.one('SELECT * FROM article_search_observations WHERE id=%s',(proof.get('source_observation_id'),))
        if (not prior or prior['evidence_hash']!=proof.get('source_observation_hash')
            or prior['shard_id']!=shard['id'] or not proof.get('parser_revision')):
            raise ValueError('重解析须引用同分片已有真实搜索回执及其哈希/解析版本')
    elif not proof.get('actual_search'):raise ValueError('不能把关键词计划或模拟结果当真实搜索')
    folder=db.ROOT/'runtime'/'article-search'/shard['campaign_id'];folder.mkdir(parents=True,exist_ok=True)
    payload={'query':shard['query'],'provider':provider,'results':results,'proof':proof,'http_status':http_status,
             'response_type':response_type,'observed_at':datetime.now(BJ).isoformat()}
    body=json.dumps(payload,ensure_ascii=False,indent=2,default=str);path=folder/(digest(body)+'.json')
    if path.exists():
        if path.read_text('utf-8')!=body:raise ValueError('Existing immutable search evidence does not match payload')
    else:path.write_text(body,encoding='utf-8',newline='\n')
    database_payload=_database_search_payload(payload,path,digest(body))
    observation=db.one('''INSERT INTO article_search_observations(id,shard_id,job_id,query,provider,http_status,
      response_type,status,results,raw_evidence_path,evidence_hash,proof) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
      (db.uid(),shard['id'],job_id,database_payload['query'],database_payload['provider'],http_status,
       database_payload['response_type'],_db_projection(status),jb(database_payload['results']),str(path),digest(body),jb(database_payload['proof'])))
    leads=[];queued=[]
    for item in results:
        row=normalize_result(item)
        if row is None:continue
        meta={'search_shard_id':shard['id'],'search_observation_id':observation['id'],
              'attribution_statement':row['attribution_statement'],'publisher':row['publisher'],
              'record_type':row['record_type'],'identity_verified':False}
        meta.update({k:row[k] for k in ('research_material_type','original_source_url','research_material_evidence') if k in row})
        if reused:meta.update(source_observation_id=proof['source_observation_id'],parser_revision=proof['parser_revision'])
        lead=db.one('''INSERT INTO article_leads(id,canonical_url,url,title,snippet,published_at,account_name_hint,
          account_id,source_kind,original_wechat_url,first_observation_id,last_observation_id,metadata)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
          ON CONFLICT(canonical_url) DO UPDATE SET last_observation_id=EXCLUDED.last_observation_id,last_seen_at=now()
          RETURNING *''',(db.uid(),row['url'],row['url'],row['title'],row['snippet'],row['published_at'],
          row['account_name_hint'] or _db_projection(shard['source_subject']),shard.get('account_id'),row['source_kind'],
          row['original_wechat_url'],observation['id'],observation['id'],jb(meta)))
        db.one('''INSERT INTO article_lead_observations(lead_id,observation_id,account_id,source_subject)
            VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING lead_id''',
            (lead['id'],observation['id'],shard.get('account_id'),_db_projection(shard['source_subject'])))
        if row['record_type']=='ARTICLE_LEAD':
            existing=db.one('SELECT * FROM articles WHERE url=%s AND duplicate_of IS NULL',(row['url'],))
            if not existing:
                document={'url':row['url'],'title':row['title'] or row['url'],'source_kind':row['source_kind'],
                  'publisher':row['publisher'],'published_at':str(row['published_at']) if row['published_at'] else None,
                  'summary':row['snippet'],'markdown':'','html':'','paragraphs':[],'assets':[],'links':[],
                  'integrity_status':'TITLE_ONLY','analysis_allowed':False,
                  'metadata':{**meta,'provider':provider,'content_storage_allowed':True,
                     'account_attribution_status':'PENDING','original_wechat_url':row['original_wechat_url'],
                     'search_snippet_is_not_body':True,'acquisition_method':'actual_public_search_result'}}
                existing=db.save_article(document,job_id)
            db.one('UPDATE article_leads SET article_id=%s WHERE id=%s RETURNING id',(existing['id'],lead['id']))
        # Unclassified dynamic publisher URLs remain leads until a real body
        # and publication structure are inspected; they are not counted as
        # discovered articles merely because their URL appeared in search.
        if enqueue_bodies and (row['record_type']=='UNCLASSIFIED_PAGE' or row.get('research_body_candidate') or (row['record_type']=='ARTICLE_LEAD' and not existing['analysis_allowed'])):
                job=db.enqueue('acquire',{'url':row['url'],'source_kind':row['source_kind'],'store_content':True,
                    'allow_model':False,'lead_id':lead['id'],'channel_id':'public_wechat' if row['source_kind']=='wechat' else 'article_body',
                    'original_wechat_url':row['original_wechat_url'],'attribution_statement':row['attribution_statement'],
                    'publisher':row['publisher'],'account_name_hint':row['account_name_hint'] or _db_projection(shard['source_subject']),
                    'search_title':row['title'],'search_snippet':row['snippet'],
                    'title':row['title'],'published_at':str(row['published_at']) if row['published_at'] else None,
                    'source_published_at':str(row['published_at']) if row['published_at'] else None,
                    'search_observation_id':observation['id'],'account_attribution_status':'PENDING',
                    **{k:row[k] for k in ('record_type','research_material_type','original_source_url','research_material_evidence') if k in row}},
                    'article-body:'+digest(row['url']))
                queued.append(job['id'])
        leads.append(lead['id'])
    db.one('''UPDATE article_search_shards SET status=%s,actual_search_count=actual_search_count+%s,
       saved_count=saved_count+%s,last_searched_at=CASE WHEN %s THEN now() ELSE last_searched_at END,
       updated_at=now(),last_error='' WHERE id=%s RETURNING id''',
       (status,0 if reused else 1,len(leads),not reused,shard['id']))
    return {'delivery_status':'PARTIAL','shard_id':shard['id'],'search_observation_id':observation['id'],
            'results':len(results),'saved_leads':len(leads),'lead_ids':leads,'body_jobs':queued,
            'directory_complete':False,'account_identity_required':False,'query':shard['query']}

def reparse_tool_observation(observation_id,corrections,parser_revision='mp-literal-url-boundary-1.1'):
    """Append corrected URL parses without claiming another search execution."""
    prior=db.one('SELECT * FROM article_search_observations WHERE id=%s',(observation_id,))
    if not prior or prior['proof'].get('method')!='operator_web_tool':raise ValueError('需要原工具搜索回执')
    raw=_original_tool_text(prior)
    shard=db.one('SELECT * FROM article_search_shards WHERE id=%s',(prior['shard_id'],))
    key=digest(corrections)
    old=db.one('''SELECT id FROM article_search_observations WHERE proof->>'source_observation_id'=%s
        AND proof->>'parser_revision'=%s AND proof->>'correction_set_hash'=%s LIMIT 1''',(observation_id,parser_revision,key))
    if old:return {'already_reparsed':True,'search_observation_id':old['id'],'actual_new_searches':0}
    results=[]
    for correction in corrections:
        lead=db.one('''SELECT l.* FROM article_leads l JOIN article_lead_observations o ON o.lead_id=l.id
            WHERE l.id=%s AND o.observation_id=%s''',(correction['prior_lead_id'],observation_id))
        url=correction['url'];normalized=normalize_result({'url':url})
        if (not lead or not normalized or normalized['source_kind']!='wechat' or normalize_result({'url':lead['url']})
            or not lead['url'].startswith(url) or url not in raw):raise ValueError('只允许对原拼接错误URL的真实字面前缀做规范化')
        results.append({'url':url,'title':'','source_kind':'wechat','publisher':'',
            'snippet':'由原工具公开引用URL字面前缀重解析；标题、日期、唯一账号及正文均待核实。',
            'attribution_statement':'原公开来源引用，完整原始工具输出及错误提取值保留于前一回执；不代表已确认账号或全文。'})
    return save_search_results(shard,results,provider=prior['provider'],status='REPARSED_SOURCE_EVIDENCE',
        proof={'actual_search':False,'execution_reused':True,'method':'saved_tool_output_reparse',
            'source_observation_id':prior['id'],'source_observation_hash':prior['evidence_hash'],
            'original_searched_at':prior['proof'].get('searched_at'),'parser_revision':parser_revision,
            'correction_set_hash':key,'corrections':corrections,'new_network_requests':0})

def run_search_job(job):
    shard=db.one('SELECT * FROM article_search_shards WHERE id=%s',(job['payload']['shard_id'],))
    if not shard:raise ValueError('缺少持久检索分片')
    if shard['provider']=='web_tool_bridge':
        db.one("UPDATE article_search_shards SET status='NEEDS_OPERATOR_SEARCH',last_error=%s WHERE id=%s RETURNING id",
               ('本机未配置可独立运行的对应搜索服务；需操作员实际工具搜索后导入',shard['id']))
        return {'delivery_status':'BLOCKED','shard_id':shard['id'],'request_sent':False,'reason':'NEEDS_OPERATOR_SEARCH'}
    if shard['provider']!='bing_public_rss':raise ValueError('未配置此搜索提供方')
    channels.consume_request('article_search',host='www.bing.com')
    parameters={'q':shard['query'],'format':'rss','mkt':'zh-CN','setlang':'zh-Hans'}
    url='https://www.bing.com/search?'+urlencode(parameters)
    raw=None
    try:
        raw=fetch_public(url,timeout=18,max_bytes=2000000)
        tree=ET.fromstring(raw['body'])
        if tree.tag.lower()!='rss':raise ValueError('公开搜索响应不是RSS目录')
        results=[{'title':item.findtext('title') or '','url':item.findtext('link') or '',
                  'snippet':BeautifulSoup(item.findtext('description') or '','html.parser').get_text(' ',strip=True),
                  'published_at':item.findtext('pubDate')} for item in tree.findall('.//item')]
        relevant=relevant_results(shard['source_subject'],results)
        status='SEARCHED_PARTIAL' if relevant else 'IRRELEVANT_RESULTS'
        result=save_search_results(shard,relevant,provider=shard['provider'],job_id=job['id'],
            http_status=raw['status_code'],response_type=raw['content_type'],status=status,
            proof={'actual_search':True,'request_sent':True,'requested_url':url,'response_url':raw['url'],
                   'raw_results':results,'raw_response_sha256':hashlib.sha256(raw['body']).hexdigest()})
        channels.record_http_result('article_search',raw['status_code'],raw['content_type'],
            category='' if relevant else 'parse_error',reason='实际结果已按完整主体筛选；搜索不等于目录全量覆盖',
            evidence={'shard_id':shard['id'],'result_count':len(results),'relevant_count':len(relevant),'request_sent':True})
        return result
    except channels.ChannelBlocked:raise
    except Exception as exc:
        code=getattr(exc,'status_code',None) or (raw or {}).get('status_code')
        response_type=getattr(exc,'content_type',None) or (raw or {}).get('content_type')
        save_search_results(shard,[],provider=shard['provider'],job_id=job['id'],http_status=code,
            response_type=response_type,status='SEARCH_FAILED',
            proof={'actual_search':True,'request_sent':bool(raw) or code is not None,'error':channels.sanitize(str(exc)),
                   'error_type':type(exc).__name__,'requested_url':url,
                   'failure_stage':'rss_parse_or_result_persistence' if raw else 'transport_or_access',
                   'raw_response_sha256':hashlib.sha256(raw['body']).hexdigest() if raw else None})
        if code in (401,403,429):
            outcome=channels.record_http_result('article_search',code,response_type or '',
                retry_after=getattr(exc,'retry_after',None),evidence={'shard_id':shard['id'],'request_sent':True})
            raise channels.ChannelBlocked('article_search',outcome['state'],str(exc),outcome.get('retry_at'),outcome.get('next_allowed_condition','')) from exc
        if raw:
            channels.record_http_result('article_search',code,response_type or '',category='parse_error',
                reason='已收到公开搜索响应，但解析或入库未完成；保留真实HTTP状态与失败阶段',
                evidence={'shard_id':shard['id'],'request_sent':True,'error_type':type(exc).__name__})
        raise

def import_tool_searches(campaign_id,manifest_path):
    path=Path(manifest_path).resolve()
    if not any(path.is_relative_to(root.resolve()) for root in (db.ROOT/'acceptance',db.ROOT/'runtime'/'article-search')):
        raise ValueError('工具结果必须位于本地受控证据目录')
    manifest=json.loads(path.read_text('utf-8-sig'));outcomes=[]
    for record in manifest.get('searches',[]):
        if record.get('provider') not in ('web__run','web_tool','web.run','mcp_search_service'):
            raise ValueError('缺少实际工具提供方')
        if not all(record.get(k) for k in ('query','tool_ref_id','searched_at','raw_tool_text','raw_tool_sha256')):
            raise ValueError('须保存query、真实tool引用、搜索时间、原始工具输出及哈希；不能只声明actual=true')
        if digest(record['raw_tool_text'])!=record['raw_tool_sha256']:raise ValueError('工具输出SHA不符')
        results=record.get('results',[])
        # Each saved hit must be present in the actual tool return. Explicit
        # empty results remain real observations, never fabricated articles.
        for hit in results:
            if hit.get('url','') not in record['raw_tool_text']:raise ValueError('结果URL不在原始工具输出')
        start=parse_timestamp(record['window_start']);end=parse_timestamp(record['window_end'])
        shard=ensure_shard(campaign_id,record['subject'],start,end,path=record.get('path','B'),
            account_id=record.get('account_id'),provider='web_tool_bridge',query=record['query'],cursor=record.get('cursor'))
        old=db.one('''SELECT id FROM article_search_observations WHERE shard_id=%s AND proof->>'tool_ref_id'=%s
            AND proof->>'raw_tool_sha256'=%s LIMIT 1''',(shard['id'],_db_projection(record['tool_ref_id']),record['raw_tool_sha256']))
        if old:
            outcomes.append({'already_imported':True,'search_observation_id':old['id']});continue
        outcomes.append(save_search_results(shard,results,provider=record['provider'],
            http_status=record.get('http_status'),response_type=record.get('response_type'),
            status='SEARCHED_PARTIAL' if results else 'NO_RESULTS',proof={'actual_search':True,'method':'operator_web_tool',
                'tool_ref_id':record['tool_ref_id'],'searched_at':record['searched_at'],
                'raw_tool_sha256':record['raw_tool_sha256'],'raw_tool_text':record['raw_tool_text'],
                'standalone_runtime_available':False,'request_sent':None}))
    return {'campaign_id':campaign_id,'searches_imported':len(outcomes),'outcomes':outcomes,
            'body_requests_from_import':0,'directory_complete':False}

"""Local-first reference retrieval; no network, model calls or data mutations.

BM25 ranks a bounded SQL recall pool. Quotes are checked against immutable
paragraphs. Source identity, body completeness and factual verification remain
separate. An index hit is never promoted to a factual conclusion.
"""
from __future__ import annotations
import hashlib,json,math,re,unicodedata
from collections import Counter
from contextlib import contextmanager
from datetime import date,datetime,timezone
from urllib.parse import urlsplit,parse_qs
import wi_db as db
# Use the industry's body/analyzer/revision precedence among valid current article
# versions. Choose before the quality gate: never revive an older quarantined body.
CURRENT="""WITH eligible_versions AS MATERIALIZED (
 SELECT r.id,r.identity_key,r.body_complete,r.analyzer_version,r.revision
 FROM research_documents r LEFT JOIN articles a ON a.id=r.source_article_id
 WHERE (r.source_article_id IS NULL OR (a.id IS NOT NULL AND a.duplicate_of IS NULL AND a.version=r.source_version))
 AND NOT (r.metadata_only AND r.source_article_id IS NULL AND EXISTS (
   SELECT 1 FROM article_aliases known JOIN research_documents represented ON represented.source_article_id=known.article_id
   WHERE known.url=r.url))),
 chosen AS MATERIALIZED (SELECT DISTINCT ON(identity_key) id FROM eligible_versions
 ORDER BY identity_key,body_complete DESC,COALESCE((regexp_match(analyzer_version,'([0-9]+)[.]([0-9]+)$'))::int[],ARRAY[0,0]) DESC,revision DESC),
 current AS (SELECT d.* FROM cq_active_documents d JOIN chosen ON chosen.id=d.id OFFSET 0) """
from wi_verification_policy import (PRIMARY_SOURCE_TYPES,PUBLIC_VALUE_KEYS,display_evidence,
                                    independently_corroborated,primary_support)
from wi_reference_topics import list_topics,resolve_topics,_contains
from wi_source_attribution import resolve_attribution,safe_url

VERSION='reference-retrieval-10'
from wi_reference_events import DATE_KINDS,DATE_RECALL_SQL,filter_requested,load_event_dates,matches_date,date_interval
from wi_reference_query import tokens as _query_tokens,query_hints,term_pattern
from wi_reference_index import terms as _index_tokens
MAX_CANDIDATES=240
LEVELS={'A':0,'B':1,'C':2,'D':3}

@contextmanager
def _read():
    with db.connection() as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        c.execute("SET LOCAL lock_timeout='2s'")
        c.execute("SET LOCAL statement_timeout='12s'")
        c.execute("SET LOCAL transaction_timeout='40s'")
        yield c

def _tokens(text):
    return _query_tokens(text)

def rank_candidates(rows,query,expanded,hints=None):
    """BM25 over this bounded recall pool, with explicit title/term overlap boosts."""
    hints=hints or query_hints(query)
    query_tokens=Counter(_tokens(query))
    for term in expanded:
        for token in _tokens(term):query_tokens[token]=max(query_tokens[token],0.25)
    documents=[Counter(_tokens(r.get('title','')+' '+r.get('search_excerpt',''))) for r in rows]
    sizes=[sum(d.values()) for d in documents];average=sum(sizes)/max(1,len(sizes));df=Counter()
    for doc in documents:df.update(doc.keys())
    ranked=[]
    for row,doc,size in zip(rows,documents,sizes):
        score=0.0
        for term,weight in query_tokens.items():
            frequency=doc.get(term,0)
            if not frequency:continue
            inverse=math.log(1+(len(documents)-df[term]+0.5)/(df[term]+0.5))
            score+=weight*inverse*frequency*2.2/(frequency+1.2*(0.65+0.35*size/max(average,1)))
        title_matches=[t for t in expanded if _contains(row.get('title',''),t)]
        body_matches=[t for t in expanded if _contains(row.get('search_excerpt',''),t)]
        literal_matches=[t for t in hints['literal_terms'] if _contains(row.get('title',''),t)]
        entity_matches=[t for t in hints['entity_terms'] if _contains(row.get('title','')+' '+row.get('search_excerpt',''),t)]
        number_matches=[n['value'] for n in hints['numeric_constraints'] if re.search(n['pattern'],row.get('title','')+' '+row.get('search_excerpt',''))]
        score+=3*len(title_matches)+0.2*len(body_matches)+8*len(literal_matches)+12*bool(entity_matches)+8*len(number_matches)
        if row.get('body_complete') and not row.get('metadata_only'):score*=1.15
        ranked.append({**row,'relevance_score':round(score,5),'relevance_explanation':{'method':'bounded_pool_bm25','title_terms':title_matches[:8],'body_terms':body_matches[:12],'literal_title_terms':literal_matches[:8],'entity_terms':entity_matches[:8],'numeric_values':number_matches,'pool_documents':len(rows)}})
    return sorted(ranked,key=lambda r:(-bool(r['relevance_explanation']['entity_terms']),-len(r['relevance_explanation']['numeric_values']),-r['relevance_score'],str(r['id'])))

def _pattern(terms):
    parts=[]
    for term in terms:
        term=str(term).strip()
        if not term or len(term)>160:continue
        escaped=re.escape(term)
        if re.fullmatch(r'[A-Za-z0-9_-]+',term):escaped=r'(?<![A-Za-z0-9])'+escaped+r'(?![A-Za-z0-9])'
        parts.append(escaped)
    return '|'.join(parts) or r'(?!)'

def _validate(req):
    req=dict(req);q=str(req.get('query') or '').strip()
    if not q or len(q)>1200 or '\x00' in q:raise ValueError('query必须为1至1200字的研究问题')
    req['query']=q;req['limit']=int(req.get('limit') or 20);req['offset']=int(req.get('offset') or 0)
    since=re.search(r'(20[0-9]{2})年(?:以来|起)|since\s+(20[0-9]{2})',q,re.I)
    if not req.get('start_date') and since:
        req['start_date']=(since.group(1) or since.group(2))+'-01-01'
        req['date_filter_origin']='literal_year_since_in_query'
    if not 1<=req['limit']<=20 or not 0<=req['offset']<=200:raise ValueError('limit为1至20，offset为0至200')
    req['min_evidence_level']=str(req.get('min_evidence_level') or 'D').upper()
    if req['min_evidence_level'] not in LEVELS:raise ValueError('证据等级只能A/B/C/D')
    req['sort_by']=req.get('sort_by') or 'relevance'
    if req['sort_by'] not in ('relevance','authority'):raise ValueError('sort_by只能relevance或authority')
    req['response_mode']=req.get('response_mode') or req.get('output_mode') or 'compact'
    if req['response_mode'] not in ('compact','evidence'):raise ValueError('搜索仅支持compact/evidence；全文请按article_id调用详情')
    for key in ('start_date','end_date','event_start_date','event_end_date'):
        if req.get(key):req[key]=date.fromisoformat(str(req[key])[:10]).isoformat()
    if req.get('start_date') and req.get('end_date') and req['start_date']>req['end_date']:raise ValueError('开始日期晚于结束日期')
    if req.get('event_start_date') and req.get('event_end_date') and req['event_start_date']>req['event_end_date']:raise ValueError('事件开始日期晚于事件结束日期')
    if req.get('event_date_kind') and req['event_date_kind'] not in DATE_KINDS:raise ValueError('不支持的事件日期类型')
    return req

def _candidate_sql(req,resolved,article_id=None):
    args=[];filters=["current.url ~ '^https?://'", "(a.id IS NULL OR (a.duplicate_of IS NULL AND a.version=current.source_version))",
       "NOT EXISTS(SELECT 1 FROM corpus_record_state qa WHERE qa.record_type='ARTICLE' AND qa.record_id=a.id AND qa.quality_status IN ('REMOVED','QUARANTINED'))"]
    if article_id:
        if article_id.startswith('research:'):
            filters.append('current.id=%s');args.append(article_id.split(':',1)[1])
        else:filters.append('current.source_article_id=%s');args.append(article_id)
    else:
        recall_terms=[t for t in resolved['terms'] if len(re.sub(r'[^A-Za-z0-9\u4e00-\u9fff]','',t))>=2][:20]
        if not recall_terms:raise ValueError('请提供至少2字的主题或实体名称，避免无选择性全库扫描')
        # Legacy index remains compatible; decimal exactness is enforced separately.
        term_sets=[_index_tokens(t) for t in recall_terms]
        filters.append('('+' OR '.join('search_index.terms @> %s::text[]' for _ in term_sets)+')')
        args.extend(term_sets)
        hints=resolved.get('query_hints') or query_hints(req['query'])
        for entity in hints['entities']:
            filters.append('(current.search_text ~* %s OR current.title ~* %s)')
            pattern='|'.join(term_pattern(n) for n in entity['names']);args.extend([pattern,pattern])
        for number in hints['numeric_constraints']:
            filters.append('(current.search_text ~* %s OR current.title ~* %s)')
            args.extend([number['pattern'],number['pattern']])
        if hints['numeric_constraints']:
            for group in hints.get('unit_groups',[]):
                filters.append('(current.search_text ~* %s OR current.title ~* %s)')
                pattern='|'.join(term_pattern(n) for n in group);args.extend([pattern,pattern])
    for key,op in (('start_date','>='),('end_date','<=')):
        if req.get(key):filters.append('substring(current.published_at,1,10)'+op+'%s');args.append(req[key])
    if filter_requested(req):filters.append(DATE_RECALL_SQL)
    if req.get('article_types'):
        filters.append("EXISTS(SELECT 1 FROM jsonb_array_elements(current.article_types) kind WHERE COALESCE(kind->>'code',kind->>'label',trim(both '\"' from kind::text))=ANY(%s))");args.append(req['article_types'])
    if req.get('require_original'):
        filters.append("current.url ~ '^https?://mp[.]weixin[.]qq[.]com/s([/?]|$)'")
    sql=CURRENT+"""SELECT current.id,current.source_article_id,current.source_version,current.source_lead_id,
      current.title,current.url,current.publisher,current.author,current.published_at,current.source_kind,
      current.metadata_only,current.body_complete,current.article_types,current.topics,current.technology_routes,
      current.record_type,current.created_at,current.source_hash,
      left(current.search_text,18000) search_excerpt,a.integrity_status article_integrity,a.analysis_allowed,
      a.collected_at,a.last_checked_at,a.content_hash
      FROM current """+('JOIN reference_term_index search_index ON search_index.document_id=current.id AND search_index.source_hash=current.source_hash ' if not article_id else '')+""" LEFT JOIN articles a ON a.id=current.source_article_id WHERE """+' AND '.join(filters)
    if not article_id:
        precision=(resolved.get('query_hints') or {}).get('precision_terms') or []
        if precision:
            pattern='|'.join(term_pattern(t) for t in precision)
            sql+=' ORDER BY (current.title ~* %s) DESC,(current.search_text ~* %s) DESC,';args.extend([pattern,pattern])
        else:sql+=' ORDER BY '
        sql+='(current.title ~* %s) DESC,current.body_complete DESC,current.created_at DESC,current.id';args.append(_pattern(resolved['terms']))
    sql+=' LIMIT %s';args.append(MAX_CANDIDATES if not article_id else 1)
    return sql,args

def _body(c,row):
    if not row.get('source_article_id'):return {}
    if row.get('metadata_only') and row.get('article_integrity')!='PARTIAL_CONTENT':return {}
    record=c.execute("""SELECT content_hash,jsonb_build_object('paragraphs',document->'paragraphs','markdown',left(document->>'markdown',250000),'markdown_length',length(document->>'markdown'),
      'publisher',document->'publisher','author',document->'author','integrity_status',document->'integrity_status',
      'provider',document->'provider','acquisition_method',document->'acquisition_method',
      'metadata',jsonb_build_object('wechat_biz',document->'metadata'->'wechat_biz',
        'authenticated_read',document->'metadata'->'authenticated_read','weread_book_id',document->'metadata'->'weread_book_id',
        'weread_review_id',document->'metadata'->'weread_review_id','original_wechat_url',document->'metadata'->'original_wechat_url',
        'original_wechat_account_name',document->'metadata'->'original_wechat_account_name',
        'original_account_evidence',document->'metadata'->'original_account_evidence',
        'reference_export_allowed',document->'metadata'->'reference_export_allowed',
        'reference_body_read',document->'metadata'->'reference_body_read',
        'provider',document->'metadata'->'provider','http_status',document->'metadata'->'http_status',
        'actual_response_url',document->'metadata'->'actual_response_url','tool_receipt',document->'metadata'->'tool_receipt',
        'public_response_path',document->'metadata'->'public_response_path','response_sha256',document->'metadata'->'response_sha256',
        'response_encoding',document->'metadata'->'response_encoding',
        'search_snippet_is_not_body',document->'metadata'->'search_snippet_is_not_body',
        'record_type',document->'metadata'->'record_type')) AS document
      FROM article_versions WHERE article_id=%s AND version=%s AND octet_length((document->'paragraphs')::text)<2000000""",
      (row['source_article_id'],row['source_version'])).fetchone()
    if not record:return {}
    meta=(record.get('document') or {}).get('metadata') or {}
    if meta.get('search_snippet_is_not_body') or meta.get('record_type')=='ARTICLE_LEAD':return {}
    return {**(record['document'] or {}),'content_hash':record['content_hash'],'url':row['url']}

def _paragraphs(body):
    from wi_industry_research import _paragraph_scope
    _,scope=_paragraph_scope(body)
    excluded=set(scope['excluded_paragraph_ids'])
    result=[]
    for i,p in enumerate(body.get('paragraphs') or []):
        text=p.get('text','') if isinstance(p,dict) else str(p)
        if not text.strip():continue
        if scope.get('boundary') and text==scope['boundary']['marker_text']:break
        pid=str(p.get('id') or f'paragraph-{i}') if isinstance(p,dict) else f'paragraph-{i}'
        if pid in excluded:continue
        result.append({'kind':str(p.get('kind') or p.get('type') or 'paragraph') if isinstance(p,dict) else 'paragraph','id':str(p.get('id') or f'paragraph-{i}') if isinstance(p,dict) else f'paragraph-{i}','text':text,'index':i})
    return result

def _direct_original(url,body,source_kind=None):
    try:
        parsed=urlsplit(url);meta=body.get('metadata') or {}
        valid=parsed.scheme in ('http','https') and parsed.hostname=='mp.weixin.qq.com' and not parsed.username and not parsed.password and parsed.port in (None,80,443)
        direct=bool(re.fullmatch(r'/s/[A-Za-z0-9_-]+',parsed.path) or (parsed.path=='/s' and all(parse_qs(parsed.query).get(k) for k in ('__biz','mid','idx','sn'))))
        if source_kind in ('manual','authorized_feed') or body.get('source_kind') in ('manual','authorized_feed'):return ''
        response=urlsplit(str(meta.get('actual_response_url') or ''))
        http_read=meta.get('provider')=='public_url' and meta.get('http_status')==200 and response.hostname=='mp.weixin.qq.com'
        tool_read=meta.get('provider')=='wechat_agent_kit' and meta.get('reference_body_read') is True and bool(meta.get('tool_receipt'))
        observed=bool(_paragraphs(body) and (http_read or tool_read))
        return safe_url(url) if valid and direct and observed else ''
    except (ValueError,TypeError):return ''

def _authority(attr,trusted,sources):
    matched=[]
    for source in sources:
        identity=attr.get('account_stable_id')
        if identity and (source.get('identity_evidence') or {}).get('book_id')==identity:matched.append(source['id'])
    for row in trusted:
        if attr.get('account_stable_id') and row.get('account_identifier')==attr['account_stable_id']:matched.append(row['source_id'])
    candidates=[r for r in trusted if r['source_id'] in matched]
    verified=next((r for r in candidates if r.get('identity_verified') and r.get('identity_evidence_url') and r.get('verified_profile')),None)
    return {'source_id':verified['source_id'] if verified else (candidates[0]['source_id'] if candidates else None),
       'identity_verified':bool(verified),'source_tier':verified.get('source_tier','UNVERIFIED') if verified else 'UNVERIFIED',
       'identity_evidence_url':safe_url(verified.get('identity_evidence_url')) if verified else '',
       'explanation':'主体身份有登记证据；不代表文章事实已核实' if verified else '没有与文章稳定账号标识匹配的已核验主体，不凭名称升级'}

def _context(c):
    return (c.execute('SELECT * FROM trusted_sources').fetchall(),
       c.execute('SELECT id,name,kind,url,identity_evidence FROM sources').fetchall(),
       c.execute('SELECT id,account_name,stable_id,identity_status,identity_evidence FROM scope_members').fetchall())

def _claim_rows(c,row):
    if not row.get('source_article_id'):return [],[]
    claims=c.execute("""SELECT q.research_id,q.observation_id,q.claim_text,q.original_evidence,q.evidence_location,
      q.research_type,q.verification_status,q.article_version,q.extraction_method,q.source_url,q.claim_kind,
      q.verified_at,q.topic_id,q.document_id,q.eligibility
      FROM cq_active_claims q JOIN cq_active_observations o ON o.id=q.observation_id
      JOIN cq_active_documents d ON d.id=q.document_id
      WHERE q.article_id=%s AND q.article_version=%s AND q.eligibility='BODY_QUOTE_SUPPORTED'
      AND o.quote=q.original_evidence AND o.document_id=q.document_id
      AND NOT EXISTS(SELECT 1 FROM corpus_record_state x WHERE x.record_type='QUANTITY' AND x.record_id=q.research_id AND x.quality_status IN ('REMOVED','QUARANTINED'))
      ORDER BY q.created_at DESC LIMIT 200""",(row['source_article_id'],row['source_version'])).fetchall()
    veto=c.execute("""SELECT q.original_evidence quote FROM rq_claims q JOIN corpus_record_state s
      ON s.record_id=q.research_id AND s.record_type IN ('CLAIM','QUANTITY')
      WHERE q.article_id=%s AND q.article_version=%s AND s.quality_status IN ('REMOVED','QUARANTINED')
      UNION SELECT o.quote FROM research_observations o JOIN research_documents d ON d.id=o.document_id
      JOIN corpus_record_state s ON s.record_type='OBSERVATION' AND s.record_id=o.id
      WHERE d.source_article_id=%s AND d.source_version=%s AND s.quality_status IN ('REMOVED','QUARANTINED')""",
      (row['source_article_id'],row['source_version'],row['source_article_id'],row['source_version'])).fetchall()
    return claims,[v['quote'] for v in veto if v['quote']]

def _external(c,research_id):
    # One actual case and its explicitly admissible source evidence, never cross-article propagation.
    case=c.execute("SELECT id,outcome,verified_at,conclusion,comparison->>'independence_reason' independence_reason FROM cq_active_cases WHERE research_id=%s ORDER BY review_sequence DESC,created_at DESC,id DESC LIMIT 1",(research_id,)).fetchone()
    if not case:return []
    rows=c.execute("""SELECT e.id,e.quote,e.location,e.relation,e.independence_group,s.url,s.title,COALESCE(e.evidence_source_role,s.source_type) source_type,s.access_status
      FROM cq_active_external_evidence e JOIN cq_active_sources s ON s.id=e.source_id
      WHERE e.case_id=%s AND s.access_status='READ' AND strpos(s.source_text,e.quote)>0
      ORDER BY e.id""",(case['id'],)).fetchall()
    rows=display_evidence(rows,limit=3,conflict_first=case['outcome']=='CONFLICT')
    return [{'evidence_id':r['id'],'source_url':safe_url(r['url']),'title':r['title'],'relation':r['relation'],
             'location':_public_location(r['location']),'independence_group':r['independence_group'],'source_type':r['source_type'],'case_outcome':case['outcome'],'verified_at':case['verified_at'],
             'access_status':r['access_status'],'independence_reason':case.get('independence_reason') or ''} for r in rows]

def _evidence_id(row,paragraph,quote):
    digest=hashlib.sha256((paragraph['id']+'\n'+quote).encode()).hexdigest()[:20]
    return f"ref:{row['source_article_id']}:{row['source_version']}:{digest}"

def _subject_contains(text,term):
    # Chinese substring search must not treat "intelligent system/framework"
    # (智能体系) as an Agent. 智能体系统 is a valid Agent-system expression.
    if term=='智能体':return bool(re.search(r'智能体(?!系(?!统))',text))
    return _contains(text,term)


def _explicit_foreign_subject(text):
    # Reject explicit foreign subjects, not a Chinese firm's overseas market.
    pattern=r'(?:美国|英国|新加坡|硅谷|日本|德国|法国|加拿大|以色列)(?:(?!市场|客户|投资者|投资机构|业务|销售|上市)[^\r\n，。；:：]){0,16}(?:创企|初创|公司|企业|平台|厂商|独角兽)|(?:British|American|US|U[.]S[.]|UK|U[.]K[.])\s+(?:startup|company|firm)|(?:US|U[.]S[.]|UK|U[.]K[.])-based|(?:总部位于|总部设在)(?:美国|英国)'
    return bool(re.search(pattern,text,re.I))


def _funding_time_window(req):
    query=str(req.get('query') or '')
    if '融资' not in query or not re.search(r'近(?:两|2)年',query):return None
    start=req.get('event_start_date') or req.get('start_date')
    end=req.get('event_end_date') or req.get('end_date')
    return {'start':start,'end':end,'basis':'CALLER_REQUESTED_WINDOW'} if start or end else None


def _reported_funding_dates(text):
    result=[]
    for match in re.finditer(r'(?<![0-9])20[0-9]{2}年(?:[0-9]{1,2}月(?:[0-9]{1,2}[日号])?)?',text):
        before=text[max(0,match.start()-14):match.start()]
        after=re.split(r'[。；;!?！？]',text[match.end():],1)[0][:85]
        if re.search(r'(?:成立|创立|创办|诞生)(?:于|在)?\s*$',before):continue
        if not re.search(r'融资|领投|参投|募资|筹资|种子轮|天使轮|funding|seed\s+round',after,re.I):continue
        parsed=date_interval(match.group().replace('号','日'))
        if parsed:result.append({**parsed,'basis':'EXPLICIT_DATE_NEAR_FUNDING_LANGUAGE','verification_status':'UNVERIFIED_LITERAL_DATE'})
    return result


def _outside_funding_window(text,window):
    if not window:return False
    return any((window.get('start') and v['interval_end']<window['start']) or
               (window.get('end') and v['interval_start']>window['end'])
               for v in _reported_funding_dates(text))


def _technical_chrome_reason(text,query,title=""):
    # Query-scoped evidence selection only: preserve the article for people,
    # team and career searches, and never rewrite an immutable source paragraph.
    if not re.search(r'技术路线|技术研究|模型自进化|产业研究|VLA|推理优化|算力成本|验证器|Harness',query,re.I):return None
    if re.search(r'嘉宾阵容|嘉宾介绍|活动议程|会议议程|活动预告',title):return 'EVENT_ROSTER_NOT_TECHNICAL_EVIDENCE'
    text=unicodedata.normalize('NFKC',text)
    if len(re.findall(r'(?<![0-9])(?:[0-9]{1,2}:)?[0-9]{1,2}:[0-9]{2}(?![0-9])',text))>=3:return 'MULTI_TIMESTAMP_CONTENTS'
    if len(re.findall(r'No[.]\s*[0-9]+.{0,30}精读',text,re.I))>=2:return 'RELATED_EPISODE_LIST'
    if re.search(r'个人主页|教育经历|工作履历|研究履历|嘉宾简介|讲者简介',text):return 'SPEAKER_BIOGRAPHY'
    if re.search(r'曾任.{0,60}(?:负责人|核心技术负责|主管|科学家|研究员|教授)|现为.{0,60}(?:共同一作|第一作者|教授|研究员|负责人)',text):return 'SPEAKER_BIOGRAPHY'
    if re.search(r'(?:博士|Ph[.]?D|教授|研究员).{0,240}(?:曾任|担任|就读|任职|毕业)',text,re.I) and re.search(r'研究聚焦|研究兴趣|代表作|履历|第一作者',text):return 'SPEAKER_BIOGRAPHY'
    if re.search(r'(?:招募|招聘).{0,35}(?:核心成员|工程师|岗位|人才|实习|研究员)|岗位.{0,30}(?:涉及|包括|职责|要求)|欢迎.{0,20}(?:简历|加入)',text):return 'RECRUITMENT'
    return None


def extract_evidence(row,body,terms,claims=(),veto=(),focus_terms=None,focus_query='',funding_window=None):
    body={**body,'url':body.get('url') or row.get('url')}
    paragraphs=[p for p in _paragraphs(body) if not re.fullmatch(r'h[1-6]|heading|title|nav|navigation|footer',p['kind'],re.I) and p['id']!='_title' and p['text'].strip()!=str(row.get('title') or '').strip()]
    paragraphs=[p for p in paragraphs if not _technical_chrome_reason(p['text'],focus_query,str(row.get('title') or ''))]
    by_id={p['id']:p for p in paragraphs};ranked=[];seen=set()
    background={'合成数据','参数更新','自动化科研','商业模式','商业化','产业化','产业化进展','收入增长','技术路线','研究进展'}
    technical_ids={'rsi','embodied_ai','ai_for_science','ai_compute','ai_agents','foundation_models'}
    topics=row.get('resolved_topics',[])
    selected=[topic for topic in topics if topic.get('topic_id') in technical_ids] or topics
    technical=[t for topic in selected for t in topic.get('anchor_terms',[]) if t not in background]
    anchors=technical or [t for t in terms if t not in background]
    def directly_relevant(quote,apply_scope=True):
        relevant=any(_subject_contains(quote,t) for t in anchors) and (not focus_terms or any(_contains(quote,t) for t in focus_terms))
        if not relevant:return False
        if '融资' in focus_query and not re.search(r'(?:(?:完成|获得|宣布|筹集|募集).{0,30}(?:融资|投资|[A-G]轮)|领投|参投|种子轮|天使轮|[A-G]轮|Pre-[A-G]|Series\s+[A-G]|raised|funding\s+round|seed\s+(?:round|funding)|融资.{0,30}(?:美元|人民币|亿元|万元|轮|[0-9])|[0-9]+(?:起|笔).{0,12}融资)',quote,re.I):return False
        if apply_scope and '中国' in focus_query and _explicit_foreign_subject(quote):return False
        if apply_scope and _outside_funding_window(quote,funding_window):return False
        return True
    for p in paragraphs:
        if any(v in p['text'] for v in veto):continue
        matches=[t for t in terms if _contains(p['text'],t)]
        if matches and len(p['text'])>=35 and directly_relevant(p['text'],apply_scope=False):
            score=len(matches)
            if re.search(r'版权|免责声明|风险提示|相关阅读|返回首页',p['text'][:35]):continue
            # Try bounded literal windows, since the first topic mention can be
            # far from the requested research dimension in an English paragraph.
            positions=sorted({m.start() for term in anchors if _contains(p['text'],term)
                              for m in list(re.finditer(term_pattern(term),p['text'],re.I))[:8]})[:24]
            windows=[]
            for first in positions:
                for before in (80,240):
                    start=max(0,first-before);quote=p['text'][start:start+400]
                    if directly_relevant(quote):
                        value=sum(_contains(quote,t) for t in terms)+sum(_contains(quote,t) for t in focus_terms or [])
                        # Prefer substantive answer text to a question or speaker bio.
                        if re.search(r'[?？]\s*$',quote):value-=5
                        if re.search(r'主讲人|演讲嘉宾|嘉宾阵容|作者简介|讲者简介',quote):value-=5
                        windows.append((value,quote,start))
            if not windows:continue
            value,quote,start=max(windows,key=lambda item:(item[0],-item[2]))
            ranked.append((score+value,p,quote,start,None))
    for claim in claims:
        loc=claim.get('evidence_location') or {};p=by_id.get(str(loc.get('paragraph_id','')));quote=claim.get('original_evidence','')
        if not p or not quote or len(quote)>400 or any(v in p['text'] for v in veto):continue
        start=p['text'].find(quote)
        if start<0 or not any(_contains(quote,t) for t in terms) or not directly_relevant(quote):continue
        if loc.get('quote_sha256') and loc['quote_sha256']!=hashlib.sha256(quote.encode()).hexdigest():continue
        if loc.get('paragraph_sha256') and loc['paragraph_sha256']!=hashlib.sha256(p['text'].encode()).hexdigest():continue
        if loc.get('article_content_hash') and loc['article_content_hash']!=body.get('content_hash'):continue
        ranked.append((10+sum(_contains(quote,t) for t in terms),p,quote,start,claim))
    result=[]
    for _,p,quote,start,claim in sorted(ranked,key=lambda x:(-x[0],x[1]['index'])):
        if p['id'] in seen:continue
        seen.add(p['id'])
        location={'paragraph_id':p['id'],'paragraph_index':p['index'],'character_start':start,'character_end':start+len(quote),
           'paragraph_sha256':hashlib.sha256(p['text'].encode()).hexdigest(),'quote_sha256':hashlib.sha256(quote.encode()).hexdigest(),
           'article_version':row['source_version'],'article_content_hash':body.get('content_hash')}
        result.append({'evidence_id':claim['research_id'] if claim else _evidence_id(row,p,quote),'article_id':row['source_article_id'],'article_version':row['source_version'],
          'research_topic':[t.get('topic_id') for t in row.get('resolved_topics',[])],
          'claim_text':quote,'evidence_excerpt':quote,'original_evidence':quote,'evidence_location':location,
          'source_url':safe_url(row['url']),'verification_status':claim['verification_status'] if claim else 'UNVERIFIED',
          'claim_kind':claim.get('claim_kind','UNVERIFIED_EXCERPT') if claim else 'UNVERIFIED_EXCERPT',
          'research_type':claim.get('research_type','relevant_passage') if claim else 'relevant_passage',
          'extraction_method':'exact_immutable_claim_quote' if claim else 'deterministic_literal_paragraph_window',
          'extracted_at':datetime.now(timezone.utc).isoformat(),'verified_at':claim.get('verified_at') if claim else None,
          'external_verification':[]})
        if len(result)==3:break
    return result

def _effective_verification(item):
    historical=item.get('verification_status','UNVERIFIED');edges=item.get('external_verification') or []
    status=edges[0]['case_outcome'] if edges else historical
    supporting=[e for e in edges if primary_support(e)]
    if status=='PRIMARY_DISCLOSURE_CONFIRMED' and not supporting:status='UNVERIFIED'
    if status=='INDEPENDENTLY_CORROBORATED' and not independently_corroborated(edges,edges[0].get('independence_reason') if edges else None):status='UNVERIFIED'
    return {'verification_status':status,**({'historical_verification_status':historical} if historical!=status else {})}



def _label_text(value,limit=160):
    return value[:limit] if isinstance(value,str) else ''

def _classification_labels(values):
    if isinstance(values,str):values=[values]
    result=[]
    for item in values or []:
        if isinstance(item,str):result.append({'label':item[:160]});continue
        if not isinstance(item,dict):continue
        label={k:_label_text(item[k],80 if k=='code' else 160) for k in ('code','label') if isinstance(item.get(k),str)}
        if isinstance(item.get('provisional'),bool):label['provisional']=item['provisional']
        if label:result.append(label)
    return result

def _label_list(values):
    if isinstance(values,str):values=[values]
    result=[]
    for item in values or []:
        value=next((item[k] for k in ('label','topic','code','name') if isinstance(item.get(k),str)), '') if isinstance(item,dict) else item
        if isinstance(value,str) and value:result.append(value[:160])
    return result

def _scalar_fields(value,keys,limit=240):
    if not isinstance(value,dict):return {}
    return {k:(v[:limit] if isinstance(v,str) else v.isoformat() if isinstance(v,(date,datetime)) else v) for k in keys if isinstance((v:=value.get(k)),(str,int,float,bool,date,datetime))}

def _public_location(value):
    # Storage keeps external locations as JSON text; only object values are valid.
    if isinstance(value,str):
        try:value=json.loads(value)
        except (ValueError,TypeError):return {}
    # Legacy JSON can contain quoted source text: only positional fields leave this API.
    return _scalar_fields(value,('paragraph_id','paragraph_index','character_start','character_end','start','end','page','page_number','line','line_number','section','table','row','column','quote_sha256','paragraph_sha256','source_sha256','article_version','article_content_hash'))


def _public_review_value(value,depth=0):
    if depth>3:return None
    if value is None or isinstance(value,(bool,int)):return value
    if isinstance(value,float):return value if math.isfinite(value) else None
    if isinstance(value,str):return value[:400]
    if isinstance(value,list):return [_public_review_value(v,depth+1) for v in value[:10]]
    if isinstance(value,dict):
        keys=PUBLIC_VALUE_KEYS
        return {k:_public_review_value(value[k],depth+1) for k in keys if k in value}
    return None


def _public_field_reviews(values):
    result=[]
    if not isinstance(values,list):return result
    for review in values[:50]:
        if not isinstance(review,dict) or review.get('field_scope')!='FIELD_ONLY':continue
        quote=review.get('original_evidence')
        if not isinstance(quote,str) or not quote or len(quote)>400:continue
        public=_scalar_fields(review,('review_id','evidence_id','field_name','outcome','original_value','reviewed_value','conclusion','uncovered_scope','reviewed_at'),1200)
        public.update(field_scope='FIELD_ONLY',original_evidence=quote,original_value=_public_review_value(review.get('original_value')),reviewed_value=_public_review_value(review.get('reviewed_value')),original_location=_public_location(review.get('original_location')),external_sources=[])
        sources=review.get('external_sources') or []
        for source in (sources if isinstance(sources,list) else [])[:6]:
            if not isinstance(source,dict):continue
            source_quote=source.get('quote')
            url=safe_url(source.get('url'))
            if not url or not isinstance(source_quote,str) or not source_quote or len(source_quote)>400:continue
            projected=_scalar_fields(source,('title','source_type','relation','access_status'),240)
            projected.update(url=url,quote=source_quote,location=_public_location(source.get('location')))
            public['external_sources'].append(projected)
        result.append(public)
    return result


def _attach_field_reviews(c,item):
    if c is None:reviews=[]
    else:
        from wi_reference_field_review import load_field_reviews
        reviews=load_field_reviews(c,item['evidence_id'])
    item['field_reviews']=_public_field_reviews(reviews)
    item['field_review_scope']='FIELD_ONLY'
    item['field_reviews_verify_composite']=False
    item['has_field_conflicts']=any(r.get('outcome')=='CONFLICT' for r in item['field_reviews'])
    return item


def _public_evidence(item):
    quote=item.get('evidence_excerpt')
    if not isinstance(quote,str) or not quote or len(quote)>400:
        raise LookupError('引用超出当前受控证据范围；请重新检索')
    result=_scalar_fields(item,('evidence_id','article_id','article_version','verification_status','historical_verification_status','claim_kind','research_type','extraction_method','extracted_at','verified_at'),240)
    result.update(evidence_excerpt=quote,original_evidence=quote,claim_text=quote,
                  evidence_location=_public_location(item.get('evidence_location')),
                  source_url=safe_url(item.get('source_url')),
                  research_topic=_label_list(item.get('research_topic') or []))
    result.setdefault('verified_at',None)
    result.setdefault('verification_status','UNVERIFIED')
    result['external_verification']=[]
    for edge in item.get('external_verification') or []:
        if not isinstance(edge,dict):continue
        projected=_scalar_fields(edge,('evidence_id','title','relation','independence_group','source_type','case_outcome','verified_at','access_status','independence_reason'),240)
        projected.update(source_url=safe_url(edge.get('source_url')),location=_public_location(edge.get('location')))
        result['external_verification'].append(projected)
    result.update(field_reviews=_public_field_reviews(item.get('field_reviews')),field_review_scope='FIELD_ONLY',field_reviews_verify_composite=False)
    result['has_field_conflicts']=any(r.get('outcome')=='CONFLICT' for r in result['field_reviews'])
    return result


def _public_attribution(attr):
    result=_scalar_fields(attr,('wechat_account_name','account_id','account_stable_id','attribution_status','attribution_label','original_wechat_url','reported_wechat_account_name','actual_publisher','reported_publisher','actual_publisher_basis','source_kind','source_url','acquisition_source_type','official_subject_relation_status','current_official_identity_verified','fulltext_verification_implied','method'),2048)
    result['attribution_evidence']=[]
    for item in attr.get('attribution_evidence',[]):
        evidence=_scalar_fields(item,('kind','location','url','record_id','value','identity_status','reason','page_name','recorded_name','reported_wechat_id','stable_identity_confirmed'))
        if isinstance(item.get('quote'),str):
            evidence['quote_sha256']=hashlib.sha256(item['quote'].encode()).hexdigest()
            evidence['quote_omitted']=True
        result['attribution_evidence'].append(evidence)
    return result


def _compact_evidence(item):
    public=_public_evidence(item)
    keys=('evidence_id','article_id','article_version','evidence_excerpt','evidence_location',
          'source_url','verification_status','historical_verification_status','verified_at','claim_kind','research_type','research_topic',
          'field_review_scope','field_reviews_verify_composite','has_field_conflicts')
    result={k:public[k] for k in keys if k in public}
    # Keep scope qualifiers beside a displayed field value. Full quotes and proof
    # chains remain available through get_evidence instead of being duplicated here.
    result['field_reviews']=[{k:review[k] for k in ('review_id','field_name','field_scope','outcome','reviewed_value','uncovered_scope','reviewed_at') if k in review}
                            for review in (public.get('field_reviews') or [])[:3]]
    result['field_reviews_truncated']=len(public.get('field_reviews') or [])>3
    result['field_review_count']=len(public.get('field_reviews') or [])
    result['field_review_outcomes']=sorted({v['outcome'] for v in public.get('field_reviews') or [] if v.get('outcome')})
    result['external_source_urls']=list(dict.fromkeys(e['source_url'] for e in public.get('external_verification') or [] if e.get('source_url')))[:6]
    result['field_source_urls']=list(dict.fromkeys(source['url'] for review in public.get('field_reviews') or [] for source in review.get('external_sources') or [] if source.get('url')))[:6]
    result['details_mode']='get_evidence'
    return result


def _query_focus_terms(query):
    groups=[
      ('技术路线',['方法','架构','机制','模型','训练','算法','architecture','model','models','method','methods','system','systems','training','algorithm','algorithms','approach','approaches']),
      ('验证器',['验证器','验证','verifier','verification','verifiers']),
      ('Harness',['Harness']),
      ('数据',['数据','data','dataset','datasets','demonstrations']),
      ('VLA',['VLA','动作','视觉','模型','vision','action','policy','policies']),
      ('产业化',['产业化','商业化','客户','临床','收入','营收','实验','commercialization','commercialisation','clinical','trial','trials','partnership','customer','customers','therapeutic','compound','compounds','wet-lab','manufacturing']),
      ('融资',['融资','投资','金额','funding','financing','raised','round','seed','Series']),
      ('推理优化',['推理','优化','inference','optimization','optimisation','latency','throughput']),
      ('算力成本',['算力成本','成本','费用','价格','定价','cost','costs','price','pricing','expense','expenses']),
    ]
    return list(dict.fromkeys(word for marker,words in groups if _contains(query,marker) for word in words))


def _result(c,row,resolved,context,req):
    candidate_row=row
    event_dates=None
    if filter_requested(req) or req.get('include_event_dates'):
        event_dates=load_event_dates(c,row.get('source_article_id'),row.get('source_version'))
        if filter_requested(req):
            event_dates=[v for v in event_dates if matches_date(v,req)]
            if not event_dates:return None
    trusted,sources,members=context;body=_body(c,row)
    attr=resolve_attribution(row,article={'id':row.get('source_article_id'),'url':row['url'],'source_kind':row['source_kind'],'publisher':row['publisher'],'document':body},members=members,sources=sources)
    metadata=body.get('metadata') or {}
    provider=_label_text(body.get('provider') or metadata.get('provider')) or None
    acquisition_method=_label_text(body.get('acquisition_method')) or None
    body_source_url=safe_url(metadata.get('actual_response_url')) or None
    if provider=='weread_authenticated':
        # This legacy reader disclosed an mp URL while obtaining content from WeRead.
        # Keep the public candidate, without converting it into an observed mp response.
        attr={**attr,'acquisition_source_type':'WECHAT_AUTHENTICATED_READER'}
        if body_source_url and urlsplit(body_source_url).hostname!='weread.qq.com':body_source_url=None
    authority=_authority(attr,trusted,sources);original=_direct_original(row['url'],body,row.get('source_kind')) if attr['acquisition_source_type']=='WECHAT_ORIGINAL' else ''
    claims,veto=_claim_rows(c,row) if body else ([],[])
    row={**row,'resolved_topics':resolved['resolved_topics']}
    focus=_query_focus_terms(req.get('query',''))
    funding_window=_funding_time_window(req)
    evidence=extract_evidence(row,body,resolved['terms'],claims,veto,focus,req.get('query',''),funding_window) if body else []
    if focus and body and not evidence:
        candidate_row['_reference_rejection']='NO_DIRECT_PASSAGE_FOR_QUERY_FOCUS'
        return None

    for item in evidence:
        if not item['evidence_id'].startswith('ref:'):item['external_verification']=_external(c,item['evidence_id'])
        item.update(_effective_verification(item))
        _attach_field_reviews(c,item)
    if attr['acquisition_source_type']=='WECHAT_ORIGINAL' and original and row.get('article_integrity')=='FULL_VERIFIED' and row.get('body_complete') and evidence:level='A'
    elif evidence:level='B'
    elif row.get('title') and row.get('record_type') in ('ARTICLE','ARTICLE_LEAD'):level='C'
    else:level='D'
    source_accounts=req.get('source_accounts') or req.get('publishers') or []
    actual_names={attr.get('wechat_account_name'),attr.get('reported_wechat_account_name'),attr.get('actual_publisher')}
    if source_accounts and not any(x in actual_names for x in source_accounts):return None
    if req.get('identity_verified_only') and (not authority['identity_verified'] or attr['acquisition_source_type']!='WECHAT_ORIGINAL'):return None
    if req.get('source_tiers') and authority['source_tier'] not in req['source_tiers']:return None
    if req.get('require_original') and not original:return None
    if LEVELS[level]>LEVELS[req.get('min_evidence_level','D')]:return None
    verified_count=sum(e['verification_status'] in ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED') for e in evidence)
    authority['factors']={'stable_publisher_identity_verified':authority['identity_verified'],'original_wechat_body_read':bool(original),
       'author_disclosed':bool(row.get('author') or body.get('author')),'traceable_external_sources':sum(bool(e['external_verification']) for e in evidence),
       'research_topic_matches':row.get('relevance_explanation',{}).get('body_terms',[]),'published_at_disclosed':bool(row.get('published_at')),
       'promotion_review':'NOT_ASSESSED','original_research_review':'NOT_ASSESSED'}
    publisher=attr.get('wechat_account_name') or attr.get('actual_publisher') or row['publisher']
    result={'article_id':row.get('source_article_id') or 'research:'+row['id'],'research_document_id':row['id'],
      'title':row['title'],'publisher':publisher,'author':row.get('author') or body.get('author') or None,'published_at':row['published_at'],
      'original_url':original or None,'discovery_url':safe_url(row['url']) if not original else None,'source_url':safe_url(row['url']),
      'candidate_original_url':safe_url(row['url']) if urlsplit(row['url']).hostname=='mp.weixin.qq.com' and not original else None,
      'original_url_verification':'READ_BODY_AT_ORIGINAL_URL' if original else 'NOT_VERIFIED_AS_WECHAT_ORIGINAL',
      'article_type':_classification_labels(row.get('article_types')),'topics':_label_list(row.get('topics')),'resolved_topics':resolved['resolved_topics'],
      'relevance_score':row.get('relevance_score',0),'relevance_explanation':row.get('relevance_explanation',{}),
      'authority_tier':authority['source_tier'],'authority':authority,'evidence_level':level,
      'source_type':attr['acquisition_source_type'],'source_attribution':_public_attribution(attr),
      'provider':provider,'acquisition_method':acquisition_method,'body_source_url':body_source_url,
      'body_source_url_basis':'RECORDED_RESPONSE_URL' if body_source_url else 'NOT_PRESERVED_IN_SOURCE_RECORD',
      'body_complete':bool(row.get('body_complete') and body and row.get('article_integrity') in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL')),
      'event_dates':event_dates,'event_date_evaluation':'CURRENT_FIELD_EVIDENCE' if event_dates is not None else 'NOT_REQUESTED',
      'article_version':row.get('source_version'),'metadata_only':not bool(body),'key_findings':[{'text':e['evidence_excerpt'],'kind':'VERBATIM_EXCERPT','evidence_id':e['evidence_id']} for e in evidence],
      'evidence_items':evidence,'evidence_item_count':len(evidence),'verification_status':'HAS_VERIFIED_FIELDS' if verified_count else 'UNVERIFIED',
      'whole_article_facts_verified':False,'collected_at':row.get('collected_at') or row['created_at'],
      'research_record_updated_at':row['created_at'],'last_access_checked_at':row.get('last_checked_at'),
      'rights':{'fulltext_export_allowed':False,'fulltext_rights_claimed_in_source':bool((body.get('metadata') or {}).get('reference_export_allowed') is True),'compact_quote_limit':1200},
      'related_technology_routes':_label_list(row.get('technology_routes')),
      'coverage_notes':(['正文经微信读书授权阅读通道取得；mp 链接为历史披露候选，未保存原站响应证明，不能计为公众号原文核验。'] if provider=='weread_authenticated' else ['非公众号原站资料；正文或权威性不得计为公众号原文核验。']) if attr['acquisition_source_type']!='WECHAT_ORIGINAL' else []}
    if not body:result['coverage_notes'].append('仅已存标题/摘要与链接，缺少可核对正文；未生成全文结论。')
    if funding_window and not filter_requested(req):
        reported_dates=[v for item in evidence for v in _reported_funding_dates(item['evidence_excerpt'])]
        result['funding_event_scope']={'status':'EVENT_TIME_NOT_INDEPENDENTLY_VERIFIED','match_basis':'BACKGROUND_REFERENCE_NOT_VERIFIED_EVENT_MATCH',
            'requested_window':funding_window,'reported_dates':reported_dates,'publication_date_substituted':False,
            'field_reviews_must_be_assessed_separately':True}
        result['coverage_notes'].append('近两年融资仅返回参考材料；已排除引文明示的窗口外融资。发布时间不等于融资时间，未通过事件字段外证的记录仍为事件时间未核实背景，不能计作已确认融资事件。')
    if req.get('response_mode')=='compact':
        result['key_findings']=[]
        result['evidence_items']=[_compact_evidence(e) for e in evidence[:1]]
        result['evidence_returned_count']=len(result['evidence_items'])
        result['evidence_details_mode']='get_evidence'
        result['coverage_notes'].append('紧凑模式最多返回1段已存原文；其余片段与字段外证请按文章或证据ID读取。')
    return result

def search_local(request):
    req=_validate(request);notes=[];focused_rejections=0
    if filter_requested(req):notes.append('事件时间严格使用当前正文锚点及已确认字段外证；公告日期、融资月和实际事件日期分别标注。年/月按完整已知区间包含筛选，无日期或粒度不足不命中，不替用文章发布时间。')
    if req.get('date_filter_origin'):notes.append('按输入明确年份过滤真实发布时间，自'+req['start_date']+'起；未知日期不纳入。')
    with _read() as c:
        entity_catalog=c.execute("""SELECT id,canonical_name,chinese_name,english_name,aliases,trusted_fields,review_status,entity_type
          FROM verified_entities WHERE review_status='AGENT_VERIFIED' AND entity_type='Company'
          AND jsonb_array_length(evidence_ids)>0 ORDER BY id LIMIT 2000""").fetchall()
        resolved=resolve_topics(req['query'],req.get('topics'),list_topics(c),entity_catalog);context=_context(c)
        coverage=c.execute("""SELECT count(*) current_documents,count(i.document_id) indexed_documents
          FROM research_documents d LEFT JOIN reference_term_index i ON i.document_id=d.id AND i.source_hash=d.source_hash
          WHERE NOT EXISTS(SELECT 1 FROM research_documents newer WHERE newer.identity_key=d.identity_key AND newer.revision>d.revision)""").fetchone()
        if coverage['indexed_documents']<coverage['current_documents']:notes.append('全文倒排索引仍在增量建设：已覆盖'+str(coverage['indexed_documents'])+'/'+str(coverage['current_documents'])+'个当前研究文档；未覆盖不代表没有内容。')
        if req.get('identity_verified_only') and not any(t.get('identity_verified') and t.get('identity_evidence_url') and t.get('verified_profile') for t in context[0]):
            rows=[];results=[];notes.append('当前没有具备完整身份核验证据的登记公众号；严格身份筛选返回空结果，不以知名名称替代证明。')
        else:
            sql,args=_candidate_sql(req,resolved);rows=c.execute(sql,args).fetchall()
            negative=resolved.get('negative_terms') or []
            rows=[r for r in rows if not any(_contains(r['title'],term) for term in negative)
                and not re.search(r'Job Application|Research Internship|Job Opening|Careers|职位招聘|招聘启事|招收.{0,20}(?:实习|研究员)|实习生招聘',r['title'],re.I)]
            technical={'rsi','embodied_ai','ai_for_science','ai_compute','ai_agents','foundation_models'}
            anchors=[term for t in resolved['resolved_topics'] if t['topic_id'] in technical for term in t.get('anchor_terms',[])]
            if anchors:
                rows=[r for r in rows if any(_contains(r['title']+' '+r.get('search_excerpt',''),term) for term in anchors)]
            ranked=rank_candidates(rows,req['query'],resolved['terms'],resolved.get('query_hints'))
            if req['sort_by']=='authority':
                trusted,sources,members=context
                def source_order(row):
                    attr=resolve_attribution(row,article={'url':row['url'],'source_kind':row['source_kind']},members=members,sources=sources)
                    auth=_authority(attr,trusted,sources)
                    return ({'A':0,'B':1,'C':2}.get(auth['source_tier'],3),-row['relevance_score'],row['id'])
                ranked.sort(key=source_order)
            results=[];seen=set();seen_urls=set();content_groups={};focused_rejections=0
            # Bound source/version reads and eligibility evaluation independently of recall pool.
            for row in ranked:
                key=row.get('source_article_id') or safe_url(row['url'])
                canonical=safe_url(row['url'])
                if key in seen or canonical in seen_urls:continue
                seen.add(key);seen_urls.add(canonical)
                item=_result(c,row,resolved,context,req)
                if not item:
                    focused_rejections+=row.get('_reference_rejection')=='NO_DIRECT_PASSAGE_FOR_QUERY_FOCUS'
                    continue
                fingerprint=row.get('content_hash') if item.get('body_complete') else None
                if fingerprint and fingerprint in content_groups:
                    original=content_groups[fingerprint]
                    original.setdefault('same_body_sources',[]).append({k:item.get(k) for k in ('article_id','source_url','publisher','published_at','source_type')})
                    original['same_body_basis']='EXACT_STORED_CONTENT_HASH'
                    original['independent_evidence_not_implied']=True
                    continue
                results.append(item)
                if fingerprint:content_groups[fingerprint]=item
                if len(results)>=req['offset']+req['limit']+1:break
    offset=req['offset'];page=results[offset:offset+req['limit']]
    title_groups={}
    for item in page:
        normalized=re.sub(r'[\W_]+','',item['title'].casefold())
        title_groups.setdefault(normalized,[]).append(item)
    for title,members in title_groups.items():
        if len(members)>1:
            group_id=hashlib.sha256(title.encode()).hexdigest()[:20]
            for item in members:
                item['same_title_group']={'group_id':group_id,'basis':'NORMALIZED_TITLE_ONLY_NOT_PROOF_OF_SAME_ORIGIN',
                    'article_ids':[v['article_id'] for v in members],'independent_evidence_not_implied':True}
    if focused_rejections:notes.append('有正文但未找到直接满足本题研究维度的可引用片段，已跳过'+str(focused_rejections)+'条候选；不为达到limit补入弱相关材料。')
    if not any(r.get('original_url') for r in page):notes.append('本页未返回已读取核对的公众号原文链接；网站补充资料与未验证原链候选已分开标注。')
    if not page:notes.append('本地未命中不等于来源没有发布文章；可按通道权限创建增量发现任务。')
    if len(rows)>=MAX_CANDIDATES:notes.append('已达到本次候选扫描上限；返回数量不是全库相关文章总量。')
    return {'query':req['query'],'resolved_topics':resolved['resolved_topics'],'query_expansion':resolved,
      'total_results':len(page),'results':page,'offset':offset,'limit':req['limit'],'has_more':len(results)>offset+req['limit'],
      'total_results_basis':'本次实际返回的去重参考记录；不是全库命中总量','candidate_pool_size':len(rows),'candidate_pool_limit':MAX_CANDIDATES,'suppressed_without_direct_passage':focused_rejections,
      'coverage_notes':resolved['coverage_notes']+notes,'retrieved_at':datetime.now(timezone.utc).isoformat(),
      'event_date_filter':{'start':req.get('event_start_date'),'end':req.get('event_end_date'),'kind':req.get('event_date_kind'),'precision_rule':'FULL_INTERVAL_CONTAINMENT','publication_date_fallback':False},
      'index_coverage':coverage,'search_scope':'full stored search_text via PostgreSQL word/bigram inverted index; bounded BM25 candidate reranking',
      'usage':{'llm_calls':0,'llm_tokens':0,'external_searches':0,'cache_hit':False},'retrieval_version':VERSION}

def get_article(article_id,include_full=False,allow_full=False):
    if not isinstance(article_id,str) or len(article_id)>100:raise ValueError('Invalid article id')
    with _read() as c:
        req={'min_evidence_level':'D','response_mode':'evidence','include_event_dates':True}
        sql,args=_candidate_sql(req,{'terms':[]},article_id=article_id);rows=c.execute(sql,args).fetchall()
        if not rows:raise LookupError('文章不存在、已隔离或当前版本不符合正式资料要求')
        row=rows[0];resolved=resolve_topics(row['title'],catalog=list_topics(c))
        result=_result(c,row,resolved,_context(c),req)
        if include_full:
            if not allow_full or not row.get('analysis_allowed'):
                raise PermissionError('全文分发未授权；可使用紧凑引用与原始来源链接')
            body=_body(c,row)
            if not result['body_complete'] or not body or not (body.get('markdown') or '').strip():raise PermissionError('完整可读正文尚未取得；只提供已取得的证据与来源链接')
            if (body.get('markdown_length') or 0)>250000:raise ValueError('全文超过当前分发上限；请使用证据引用或来源链接')
            result['rights']['fulltext_export_allowed']=True
            result['content']={'text':body.get('markdown') or '\n\n'.join(p['text'] for p in _paragraphs(body)),
                              'body_complete':result['body_complete'],'source_url':result['source_url']}
        return result

def get_evidence(evidence_id):
    if not isinstance(evidence_id,str) or len(evidence_id)>150:raise ValueError('Invalid evidence id')
    with _read() as c:
        if evidence_id.startswith('ref:'):
            parts=evidence_id.split(':')
            if len(parts)!=4 or not parts[2].isdigit():raise ValueError('Invalid reference anchor')
            aid,version,digest=parts[1],int(parts[2]),parts[3]
            sql,args=_candidate_sql({}, {'terms':[]},article_id=aid);rows=c.execute(sql,args).fetchall()
            if not rows or rows[0]['source_version']!=version:raise LookupError('当前文章版本不匹配或资料已隔离')
            row=rows[0];body=_body(c,row);_,veto=_claim_rows(c,row)
            # Root persists exact ephemeral quote+offset in reference_evidence; verify it again.
            saved=c.execute('SELECT payload FROM reference_evidence WHERE evidence_id=%s',(evidence_id,)).fetchone()
            if not saved:raise LookupError('引用尚未持久保存或不存在')
            item=saved['payload'];loc=item.get('evidence_location') or {};quote=item.get('evidence_excerpt','')
            p=next((p for p in _paragraphs(body) if p['id']==loc.get('paragraph_id')),None)
            if not p or not quote or any(v in p['text'] for v in veto) or _evidence_id(row,p,quote)!=evidence_id:raise LookupError('引用锚点或质量状态已失效')
            if p['text'][loc.get('character_start',-1):loc.get('character_end',-1)]!=quote:raise LookupError('引用位置校验失败')
            _attach_field_reviews(c,item)
            return _public_evidence(item)
        claim=c.execute('SELECT article_id,article_version,original_evidence FROM cq_active_claims WHERE research_id=%s',(evidence_id,)).fetchone()
        if not claim:raise LookupError('事实证据不存在或已隔离')
        sql,args=_candidate_sql({}, {'terms':[]},article_id=claim['article_id']);rows=c.execute(sql,args).fetchall()
        if not rows or rows[0]['source_version']!=claim['article_version']:raise LookupError('证据不属于当前可用文章版本')
        row=rows[0];body=_body(c,row);claims,veto=_claim_rows(c,row)
        match=[r for r in claims if r['research_id']==evidence_id]
        if not match:raise LookupError('证据未通过正式集合校验')
        evidence=extract_evidence(row,body,[claim['original_evidence']],match,veto)
        item=next((e for e in evidence if e['evidence_id']==evidence_id),None)
        if not item:raise LookupError('证据原文锚点无法复核')
        item['external_verification']=_external(c,evidence_id)
        item.update(_effective_verification(item))
        _attach_field_reviews(c,item)
        return _public_evidence(item)

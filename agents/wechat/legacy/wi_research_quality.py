"""Evidence-chain quality layer. Quoted sources and reviewed field-level outcomes are separate."""
import argparse, hashlib, json, re, sys, time
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
from wi_industry_store import CURRENT,digest
from wi_research_source_roles import evidence_role
from wi_research_claim_anchors import IMMUTABLE_CLAIM_CURRENT_MATCH as _ANCHOR_IMMUTABLE_MATCH, guard_claim_creation, not_previously_anchored_sql
VERSION='research-quality-evidence-1'
COHORTS={'market_growth','performance_benchmark','commercialization','technology_route'}
OUTCOMES={'PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED','FORECAST_SOURCE_CONFIRMED','OPINION_ATTRIBUTED','CONFLICT','UNVERIFIED','ACCESS_FAILED'}
CONFIRMED={'PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED'}
PRIMARY={'official_financial','official_product','original_paper','official_benchmark','government','original_research_report','original_interview','official_investor'}
METRIC_PATTERNS=[
 ('market_size',r'市场规模|市场空间|market siz|total addressable market|\bTAM\b'),
 ('market_growth',r'复合增长|增长率|年均增长|\bCAGR\b|growth rate'),
 ('revenue_arr_profit',r'营收|营业收入|净利润|毛利|\bARR\b|revenue|annual.recurring|gross profit|net income'),
 ('token_cost',r'token.{0,20}(?:成本|价格|cost|price)|(?:成本|价格|cost|price).{0,20}token'),
 ('compute_cost',r'算力成本|GPU.{0,20}(?:成本|价格|cost|price)|compute cost|training cost|inference cost'),
 ('benchmark_score',r'benchmark|MMLU|GPQA|HumanEval|SWE.bench|AIME|基准测试|评测得分'),
 ('model_performance',r'准确率|精度|吞吐|延迟|性能|accuracy|throughput|latency|speedup|faster|performance'),
 ('valuation',r'估值|valuation|valued at|valuing'),
 ('financing',r'融资|种子轮|funding|financing|raised|series [a-f]'),
 ('customer_count',r'客户|用户|付费|customer|users|subscribers'),
 ('capacity_deliveries',r'产能|交付|装机|出货|capacity|deliveries|shipments')]

STRUCTURE_SQL=CURRENT+"""SELECT count(*) unique_source_records,
 count(*) FILTER(WHERE record_type IN ('ARTICLE','ARTICLE_LEAD')) unique_article_family,
 count(*) FILTER(WHERE record_type IN ('ARTICLE','ARTICLE_LEAD') AND industry_relevant) unique_research_articles,
 COALESCE(sum(jsonb_array_length(topics)),0) article_topic_links,
 COALESCE(sum(jsonb_array_length(technology_routes)),0) technology_route_records,
 count(*) FILTER(WHERE body_complete AND NOT metadata_only) body_supported_records,
 count(*) FILTER(WHERE metadata_only) metadata_candidates,
 count(*) FILTER(WHERE body_complete AND NOT metadata_only AND record_type IN ('ARTICLE','ARTICLE_LEAD')) fulltext_article_records,
 count(*) FILTER(WHERE body_complete AND NOT metadata_only AND record_type NOT IN ('ARTICLE','ARTICLE_LEAD')) fulltext_material_records,
 COALESCE(sum(jsonb_array_length(topics)) FILTER(WHERE record_type IN ('ARTICLE','ARTICLE_LEAD')),0) article_family_topic_links,
 COALESCE(sum(jsonb_array_length(topics)) FILTER(WHERE record_type NOT IN ('ARTICLE','ARTICLE_LEAD')),0) material_topic_links,
 COALESCE(sum(jsonb_array_length(topics)) FILTER(WHERE body_complete AND NOT metadata_only),0) body_supported_topic_links,
 COALESCE(sum(jsonb_array_length(topics)) FILTER(WHERE metadata_only),0) metadata_topic_links,
 COALESCE(sum(jsonb_array_length(technology_routes)) FILTER(WHERE body_complete AND NOT metadata_only),0) body_supported_technology_routes,
 COALESCE(sum(jsonb_array_length(technology_routes)) FILTER(WHERE metadata_only),0) metadata_technology_routes,
 count(*) FILTER(WHERE COALESCE(url,'') !~ '^https?://') missing_source_url_records,
 count(*) FILTER(WHERE metadata_only OR source_article_id IS NULL OR source_version IS NULL) missing_original_body_records
 FROM current"""
OBSERVATION_SQL=CURRENT+"""SELECT count(*) claim_records,
 count(*) FILTER(WHERE o.data ? 'raw_value') quantitative_records,
 count(DISTINCT o.document_id) FILTER(WHERE o.data ? 'raw_value') quantitative_source_documents,
 count(*) FILTER(WHERE current.body_complete AND NOT current.metadata_only) body_supported_claims,
 count(*) FILTER(WHERE current.metadata_only) metadata_generated_claims,
 count(*) FILTER(WHERE o.field='technology_route') technology_route_evidence_records,
 count(DISTINCT (current.identity_key,o.paragraph_id)) distinct_evidence_paragraphs,
 count(DISTINCT (current.identity_key,o.quote)) distinct_article_quotes
 FROM current JOIN cq_active_observations o ON o.document_id=current.id"""
# The saved claim flag is historical. A later source downgrade must be visible
# without mutating that cache, the observation, or its immutable article version.
_CLAIM_COLUMNS=('research_id','observation_id','document_id','article_id','article_version',
 'topic_id','research_type','claim_text','original_evidence','evidence_location','source_url',
 'extraction_method','claim_kind','priority','eligibility','verification_status','verified_at','created_at')

def _claim_projection(document_alias):
    if document_alias not in ('current','d'):raise ValueError('Internal document alias invalid')
    columns=', '.join('q.'+name for name in _CLAIM_COLUMNS)
    return columns+', q.body_complete AS original_cached_body_complete, '+(
        'COALESCE(q.body_complete AND d.body_complete AND NOT d.metadata_only AND '+
        document_alias+'.body_complete AND NOT '+document_alias+'.metadata_only, FALSE) AS body_complete')

# Analyzer input hashes change on reanalysis; immutable article hashes do not.
# A URL or a content hash alone never authorizes reuse across article versions.
_IMMUTABLE_CLAIM_CURRENT_MATCH=_ANCHOR_IMMUTABLE_MATCH
CLAIM_CURRENT=CURRENT+""", claim_document_ids AS MATERIALIZED (
 SELECT DISTINCT document_id FROM cq_active_claims),
 claim_source_documents AS MATERIALIZED (
 SELECT d.id,d.identity_key,d.source_article_id,d.source_version,d.body_complete,d.metadata_only,
 jsonb_build_object('source_content_hash',d.provenance->>'source_content_hash',
 'article_document_hash',d.provenance->>'article_document_hash') provenance
 FROM research_documents d JOIN claim_document_ids needed ON needed.document_id=d.id),
 claim_current_documents AS MATERIALIZED (
 SELECT current.id,current.identity_key,current.source_article_id,current.source_version,
 current.body_complete,current.metadata_only,
 jsonb_build_object('source_content_hash',current.provenance->>'source_content_hash',
 'article_document_hash',current.provenance->>'article_document_hash') provenance
 FROM current JOIN (SELECT DISTINCT identity_key,source_article_id,source_version
 FROM claim_source_documents) needed ON needed.identity_key=current.identity_key
 AND needed.source_article_id=current.source_article_id AND needed.source_version=current.source_version),
 claim_source_matches AS MATERIALIZED (SELECT """+_claim_projection('current')+""",
 current.id projected_current_document_id,o.paragraph_id canonical_paragraph_id,
 o.data->>'raw_value' canonical_literal
 FROM cq_active_claims q JOIN claim_source_documents d ON d.id=q.document_id
 JOIN claim_current_documents current ON """+_IMMUTABLE_CLAIM_CURRENT_MATCH+"""
 JOIN cq_active_observations o ON o.id=q.observation_id
 WHERE o.document_id=q.document_id AND o.quote=q.original_evidence
 AND q.evidence_location->>'paragraph_id'=o.paragraph_id),
 claim_actual_review_times AS MATERIALIZED (
 SELECT research_id,max(reviewed_at) actual_reviewed_at,max(review_sequence) review_sequence
 FROM (SELECT research_id,created_at reviewed_at,review_sequence FROM rq_cases
 UNION ALL SELECT research_id,created_at,NULL::bigint FROM qv_local_reviews) actual
 GROUP BY research_id),
 canonical_claims AS (SELECT m.*,r.actual_reviewed_at,
 row_number() OVER(PARTITION BY m.article_id,m.article_version,m.canonical_paragraph_id,
 m.original_evidence,m.research_type,m.canonical_literal
 ORDER BY r.actual_reviewed_at DESC NULLS LAST,r.review_sequence DESC NULLS LAST,
 m.created_at DESC,m.research_id) canonical_rank
 FROM claim_source_matches m LEFT JOIN claim_actual_review_times r USING(research_id)),
 active_claims AS MATERIALIZED (SELECT * FROM canonical_claims WHERE canonical_rank=1 OFFSET 0) """
CASE_CURRENT=CLAIM_CURRENT+""", latest_cases AS (
 SELECT DISTINCT ON(k.research_id) k.*,q.body_complete current_body_complete
 FROM cq_active_cases k JOIN active_claims q ON q.research_id=k.research_id
 ORDER BY k.research_id,k.review_sequence DESC) """
CURRENT_OBSERVATION_CHAIN_SQL=CLAIM_CURRENT+"""SELECT count(*) current_body_observations,
 count(*) FILTER(WHERE q.research_id IS NULL) unindexed_body_claims,
 count(*) FILTER(WHERE q.research_id IS NOT NULL AND q.document_id=o.document_id) direct_current_index_observations,
 count(*) FILTER(WHERE q.research_id IS NOT NULL AND q.document_id<>o.document_id) reused_immutable_body_observations
 FROM current JOIN cq_active_observations o ON o.document_id=current.id
 LEFT JOIN active_claims q ON q.projected_current_document_id=o.document_id
 AND q.canonical_paragraph_id=o.paragraph_id AND q.original_evidence=o.quote
 AND q.research_type=o.field AND q.canonical_literal IS NOT DISTINCT FROM o.data->>'raw_value'
 WHERE current.body_complete AND NOT current.metadata_only"""


def metric_type(quote):
    return next((code for code,pattern in METRIC_PATTERNS if re.search(pattern,quote,re.I)),'other_reported_quantity')

def metric_type_for_value(quote,raw):
    matches=list(re.finditer(re.escape(raw),quote,re.I))
    if len(matches)!=1:return 'other_reported_quantity'
    start,end=matches[0].span();left=quote[max(0,start-65):start];right=quote[end:end+65]
    candidates=[]
    # Explicit currency amounts and percentages are not counts of customers.
    # A nearby word such as 用户/付费 must not turn $13/day into 13 users.
    non_count_unit=bool(re.search(r'美元|欧元|人民币|港元|日元|英镑|元|\b(?:USD|EUR|CNY|RMB|HKD|JPY|GBP)\b|[$€£¥￥%％]',str(raw),re.I))
    # Bind metric roles locally to this number, rather than to another number in the same sentence.
    for code,pattern in METRIC_PATTERNS:
        if code=='customer_count' and non_count_unit:continue
        for match in re.finditer(pattern,left,re.I):candidates.append((len(left)-match.end(),code))
        for match in re.finditer(pattern,right,re.I):candidates.append((match.start()+4,code))
    candidates.sort()
    if not candidates:return 'other_reported_quantity'
    distance,code=candidates[0]
    if distance>30:return 'other_reported_quantity'
    if len(candidates)>1 and candidates[1][1]!=code and candidates[1][0]-distance<4:return 'other_reported_quantity'
    return code


def claim_kind(row):
    text=row['quote'];kind=row.get('assertion_kind','')
    task_prediction=bool(re.search(r'structure prediction|prediction (?:models?|tasks?)|结构预测|轨迹预测|动作预测|预测模型',text,re.I))
    empirical_predictive=bool(re.search(r'predictive (?:performance|accuracy)',text,re.I) and re.search(r'compared (?:to|with)|benchmark|retained',text,re.I))
    antibody_task=bool(re.search(r'抗体[-－—–]?抗原(?:复合物)?高精度预测',text) and re.search(r'AlphaFold|Boltz|DockQ|测试样本|测试集|准确率|成功率',text,re.I))
    # A measured task's prediction accuracy is retrospective, rather than a
    # forecast merely because the upstream extractor tagged the word prediction.
    # Require completed measurement plus an explicit experimental context. Any
    # future or uncertain modifier keeps the old conservative classification.
    measured_prediction_accuracy=bool(
        re.search(r'(?:模型|系统|算法)(?:对[^，。；\n]{1,20})?的?预测(?:准确率|命中率)(?:(?:已经|已)(?:达到了|达到|达)|达到了|测得(?:为)?|实测(?:为)?|录得)\s*(?:约|超过|逾|近)?\s*\d+(?:\.\d+)?\s*[%％]',text)
        and re.search(r'(?:在|经|于|通过)[^。；\n]{0,30}(?:测试|实验|评测|基准|模拟电话会议|模拟财报电话会|样本)',text)
        and not re.search(r'预计|预期|有望|估计|计划|目标|希望|拟(?:在|于|达到|达成|实现|提升|提高)|争取|力争|可能|或将|未来|明年|下一|将(?:在|于|达到|实现|提高|提升)|到\s*20\d{2}\s*年|\b(?:will|would|could|might|forecast|projected|expected|estimate)\b',text,re.I))
    task_prediction=task_prediction or empirical_predictive or antibody_task or measured_prediction_accuracy
    future=bool(re.search(r'\bexpect(?:ed|s)?\b|\bwill\b|预计|有望|估计|forecast|projected|expected|estimate|(?:预测|prediction).{0,12}(?:market|市场|规模|收入)|(?:预测|prediction).{0,12}(?:到|by|until)\s*20[0-9]{2}',text,re.I))
    if future or (kind in ('FORECAST','PREDICTION') and not task_prediction):return 'FORECAST'
    if kind in ('AUTHOR_OPINION','OPINION') or re.search(r'我们认为|笔者认为|观点|we (?:believe|argue|think)|in our view',text,re.I):return 'AUTHOR_OPINION'
    if re.search(r'推断|据此|\binfer(?:red|ring|s)?\b|\bwe speculate\b|\bmight\b|\bmay be\b',text,re.I):return 'INFERENCE'
    return 'REPORTED_DISCLOSURE' if row.get('publisher') else 'OBJECTIVE_CANDIDATE'

CURRENCY_VALUE_PATTERNS=(
    ('USD',r'US\$|(?<![A-Za-z])USD(?![A-Za-z])|美元'),
    ('CNY',r'人民币|(?<![A-Za-z])RMB(?![A-Za-z])|(?<![A-Za-z])CNY(?![A-Za-z])'),
    ('EUR',r'€|(?<![A-Za-z])EUR(?![A-Za-z])|欧元'),
    ('GBP',r'£|(?<![A-Za-z])GBP(?![A-Za-z])|英镑'),
    ('HKD',r'HK\$|(?<![A-Za-z])HKD(?![A-Za-z])|港元|港币'),
    ('JPY',r'(?<![A-Za-z])JPY(?![A-Za-z])|日元'),
    ('CHF',r'(?<![A-Za-z])CHF(?![A-Za-z])|瑞士法郎'),
    ('SGD',r'(?<![A-Za-z])SGD(?![A-Za-z])|新加坡元|新元|(?<![A-Za-z])S\$'),
)

def currency_for_value(quote,raw):
    """Bind explicit money units to this literal, never to a neighboring value.

    A bare $, yuan sign, or unspecified 元 does not establish an ISO currency.
    Percentages and multipliers have no currency even in a financial sentence.
    """
    raw=str(raw);quote=str(quote)
    if re.search(r'[%％]|倍|用户|人次|客户|tokens?|\bGW\b|\bMW\b',raw,re.I):return None
    matches=list(re.finditer(re.escape(raw),quote))
    if len(matches)==1:
        before=quote[max(0,matches[0].start()-30):matches[0].start()]
        if re.search(r'(?:汇率|exchange\s+rate)\s*(?:为|是|约为|is|of|[:=])?\s*(?:SGD|新加坡元|新元|S\$)?\s*$',before,re.I):return None
    explicit={code for code,pattern in CURRENCY_VALUE_PATTERNS if re.search(pattern,raw,re.I)}
    if explicit:return next(iter(explicit)) if len(explicit)==1 else None
    if len(matches)!=1:return None
    start,end=matches[0].span();left=quote[max(0,start-20):start];right=quote[end:end+15]
    adjacent=set()
    for code,pattern in CURRENCY_VALUE_PATTERNS:
        if re.search(r'(?:'+pattern+r')\s*(?:约|近|超过|不足|大约)?\s*$',left,re.I):
            adjacent.add(code)
        if re.match(r'^\s*(?:'+pattern+r')(?![A-Za-z])',right,re.I):
            adjacent.add(code)
    return next(iter(adjacent)) if len(adjacent)==1 else None


def quantity_fields(row):
    data=row['data'];quote=row['quote'];raw=str(data['raw_value']);unit=data.get('unit')
    currency=currency_for_value(quote,raw)
    # A bare $ is ambiguous; keep it literal without asserting USD.
    geography=next((label for pattern,label in [(r'全球|worldwide|global','全球'),(r'中国|China|Chinese','中国'),(r'美国|United States|U\.S\.','美国'),(r'欧洲|Europe|European','欧洲')] if re.search(pattern,quote,re.I)),None)
    basis='FORECAST_AS_REPORTED' if claim_kind(row)=='FORECAST' else None
    estimated=True if re.search(r'约|估计|预计|预测|approximately|about |estimated|forecast',quote,re.I) else None
    return {'metric_type':metric_type_for_value(quote,raw),'value':raw,'unit':unit,'currency':currency,'statistical_year':data.get('data_year'),
      'geography':geography,'research_object':None,'source_expression':quote,'source_urls':data.get('source_urls',[]),
      'measurement_basis':basis,'is_estimate':estimated,
      'fields':{'numeric_value_not_normalized':True,'geography_status':'LITERAL_MENTION_NOT_SCOPE_CONFIRMED' if geography else 'UNSPECIFIED',
      'year_status':'REPORTED_YEAR_NOT_AUTOMATICALLY_MEASUREMENT_PERIOD','object_status':'UNSPECIFIED','currency_status':'VALUE_LITERAL_OR_ADJACENT_CURRENCY' if currency else 'UNSPECIFIED','currency_binding_rule':'number-local-explicit-currency-1.0',
      'scope':data.get('scope',[]),'raw_metric_role':data.get('metric_role'),'metric_binding_rule':'local-number-context-1.0','metric_binding_needs_review':True,'original_extraction':data}}

def eligibility(url,quote):
    if re.match(r'^\s*\d{1,2}\s*/\s*',quote):return 'CODE_OR_NAVIGATION'
    if re.search(r'/(?:news-content|newsroom|news|blog|insights)/?$',urlsplit(url).path,re.I) and len(quote)<240:return 'CODE_OR_NAVIGATION'
    if len(quote.strip())<50 and not re.search(r'[。!?！？]|(?<![0-9])\.|\.(?![0-9])',quote.strip().rstrip('.')):return 'CANDIDATE_HEADING'
    if re.match(r'\s*(?:For example[, :]|Examples?:|e\.g\.|假设|示例|例如)',quote,re.I):return 'ILLUSTRATIVE_EXAMPLE'
    if re.search(r'```|^\s*(?:def |import |from \w+ import |class \w+|# ?[A-Za-z]|const |let |SELECT |curl |pip install)|\b(?:print|json\.dumps)\(',quote):return 'CODE_OR_NAVIGATION'
    return 'BODY_QUOTE_SUPPORTED'

def _prepare(row,immutable=None):
    if not row['body_complete'] or row['metadata_only'] or not row['source_article_id']:raise ValueError('Metadata candidates cannot emit body knowledge')
    immutable=immutable or db.one('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(row['source_article_id'],row['source_version']))
    if not immutable:raise ValueError('Immutable article version missing')
    from wi_industry_research import _paragraphs
    paragraph=next((p['text'] for p in _paragraphs(immutable['document']) if str(p['id'])==str(row['paragraph_id'])),None)
    quote=row['quote']
    if not paragraph or not quote or quote not in paragraph:raise ValueError('Original quote absent from immutable article paragraph')
    prov=row['provenance']
    if prov.get('source_content_hash') and prov['source_content_hash']!=immutable['content_hash']:raise ValueError('Immutable source content hash mismatch')
    topics=[]
    for item in row['topics']:
        label=(item.get('topic') or item.get('label') or item.get('code')) if isinstance(item,dict) else str(item)
        if label:topics.append((digest(['topic',label])[:32],label))
    offset=paragraph.find(quote)
    location={'article_version':row['source_version'],'paragraph_id':row['paragraph_id'],'character_start':offset,'character_end':offset+len(quote),
      'article_content_hash':immutable['content_hash'],'article_document_sha256':digest(immutable['document']),
      'paragraph_sha256':hashlib.sha256(paragraph.encode()).hexdigest(),'quote_sha256':hashlib.sha256(quote.encode()).hexdigest(),'original_assertion_kind':row.get('assertion_kind'),'reviewed_assertion_kind':claim_kind(row),'claim_kind_rule_version':'quality-claim-kind-1.4'}
    rid=digest(['rq-claim',row['id']])[:32]
    # A numeric headline in a link directory is not a full analytical observation.
    quality_eligibility=eligibility(row['url'],quote)
    mt=metric_type(quote) if row['data'].get('raw_value') else ''
    priority='P0' if mt in ('market_size','market_growth','revenue_arr_profit','token_cost','compute_cost','benchmark_score','model_performance','capacity_deliveries') else 'P1' if row['field'] in ('technology_route','limitations','competition','technical_barrier') else 'P2' if row['field'] in ('papers','benchmarks') else 'P3'
    if quality_eligibility!='BODY_QUOTE_SUPPORTED':priority='P3'
    return rid,topics,location,quality_eligibility,priority

def ensure_claim(observation_id,c=None,row=None,immutable=None):
    row=row or db.one('''SELECT o.*,d.source_article_id,d.source_version,d.source_hash,d.provenance,d.topics,d.url,d.publisher,d.body_complete,d.metadata_only
      FROM research_observations o JOIN research_documents d ON d.id=o.document_id WHERE o.id=%s''',(observation_id,))
    if not row:raise LookupError('Observation missing')
    rid,topics,location,eligibility,priority=_prepare(row,immutable)
    def save(conn):
        existing_anchor_id=guard_claim_creation(row['id'],location,conn)
        if existing_anchor_id:return existing_anchor_id
        conn.execute('''INSERT INTO rq_claims(research_id,observation_id,document_id,article_id,article_version,topic_id,research_type,claim_text,original_evidence,evidence_location,source_url,extraction_method,claim_kind,priority,body_complete,eligibility)
         VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(observation_id) DO NOTHING''',
          (rid,row['id'],row['document_id'],row['source_article_id'],row['source_version'],topics[0][0] if topics else None,row['field'],row['quote'],row['quote'],db.Jsonb(location),row['url'],row['data'].get('method') or 'industry-extractor',claim_kind(row),priority,True,eligibility))
        for tid,label in topics:conn.execute('INSERT INTO rq_claim_topics(research_id,topic_id,topic_label) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',(rid,tid,label))
        if 'raw_value' in row['data']:
            q=quantity_fields(row)
            conn.execute('''INSERT INTO rq_quantities(research_id,metric_type,value,unit,currency,statistical_year,geography,research_object,source_expression,source_urls,measurement_basis,is_estimate,fields)
             VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',(rid,q['metric_type'],q['value'],q['unit'],q['currency'],q['statistical_year'],q['geography'],q['research_object'],q['source_expression'],db.Jsonb(q['source_urls']),q['measurement_basis'],q['is_estimate'],db.Jsonb(q['fields'])))
        from wi_corpus_quality import gate_claim
        gate_claim(rid,conn)
        return rid
    if c is not None:return save(c)
    with db.connection() as conn:return save(conn)

def build_chain(limit=None):
    # Local derivation, bounded transactions, immutable source cache. No network or source updates.
    sql=CURRENT+"""SELECT o.*,current.source_article_id,current.source_version,current.source_hash,current.provenance,current.topics,current.url,current.publisher,current.body_complete,current.metadata_only
      FROM current JOIN cq_active_observations o ON o.document_id=current.id
      WHERE current.body_complete AND NOT current.metadata_only AND NOT EXISTS(SELECT 1 FROM rq_claims q WHERE q.observation_id=o.id)"""+' AND '+not_previously_anchored_sql()+' ORDER BY o.id'
    if limit:sql+=' LIMIT '+str(int(limit))
    rows=db.rows(sql);done=0;failures=[];cache={}
    for start in range(0,len(rows),200):
        with db.connection() as conn:
            for item in rows[start:start+200]:
                key=(item['source_article_id'],item['source_version'])
                if key not in cache:cache[key]=conn.execute('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',key).fetchone()
                try:ensure_claim(item['id'],conn,item,cache[key]);done+=1
                except (ValueError,LookupError) as exc:failures.append({'observation_id':item['id'],'error':str(exc)})
    return {'new_claims':done,'failed':failures,'network_requests':0,'source_modified':False}


def refresh_eligibility():
    changed=[]
    with db.connection() as c:
        for row in c.execute('SELECT research_id,claim_text,source_url,eligibility,priority FROM rq_claims').fetchall():
            new=eligibility(row['source_url'],row['claim_text'])
            if new==row['eligibility']:continue
            old={'eligibility':row['eligibility'],'priority':row['priority']};value={'eligibility':new,'priority':row['priority'] if new=='BODY_QUOTE_SUPPORTED' else 'P3'}
            reason='quality-eligibility-1.1：标题/导航/示例/代码保留原文为候选，不作为已核验研究事实或P0。'
            c.execute('INSERT INTO rq_rule_audits(id,research_id,old_value,new_value,rule_version,reason) VALUES(%s,%s,%s,%s,%s,%s)',(db.uid(),row['research_id'],db.Jsonb(old),db.Jsonb(value),'quality-eligibility-1.1',reason))
            c.execute('UPDATE rq_claims SET eligibility=%s,priority=%s WHERE research_id=%s',(value['eligibility'],value['priority'],row['research_id']))
            changed.append({'research_id':row['research_id'],'old':old,'new':value})
    return {'changed':len(changed),'changes':changed,'original_observations_modified':False,'rule':'quality-eligibility-1.1'}


def refresh_metric_bindings():
    changed=[]
    with db.connection() as c:
        rows=c.execute("SELECT n.*,q.source_url FROM rq_quantities n JOIN rq_claims q ON q.research_id=n.research_id WHERE NOT (n.fields ? 'review_case_id')").fetchall()
        for row in rows:
            code=metric_type_for_value(row['source_expression'],row['value'])
            if code==row['metric_type']:continue
            old={'metric_type':row['metric_type']};new={'metric_type':code}
            c.execute('INSERT INTO rq_rule_audits(id,research_id,old_value,new_value,rule_version,reason) VALUES(%s,%s,%s,%s,%s,%s)',
              (db.uid(),row['research_id'],db.Jsonb(old),db.Jsonb(new),'local-number-context-1.0','按当前数字邻近语境绑定指标；同句融资/估值/收入分开，不能明确绑定时保留other_reported_quantity待核实。原obs不改。'))
            c.execute("UPDATE rq_quantities SET metric_type=%s,fields=fields||%s WHERE research_id=%s",(code,db.Jsonb({'metric_binding_rule':'local-number-context-1.0','metric_binding_needs_review':True}),row['research_id']))
            changed.append({'research_id':row['research_id'],'old':old,'new':new})
    return {'changed':len(changed),'changes':changed,'reviewed_case_fields_unchanged':True,'original_observations_modified':False}


def sync_backlog():
    # External search requires an operator/tool bridge. Never turn unavailable providers into an infinite worker retry.
    with db.connection() as c:
        c.execute("""UPDATE rq_verification_backlog b SET priority=q.priority,status=CASE WHEN q.eligibility<>'BODY_QUOTE_SUPPORTED' AND b.last_case_id IS NULL THEN 'CANDIDATE_REVIEW' WHEN q.eligibility='BODY_QUOTE_SUPPORTED' AND b.status='CANDIDATE_REVIEW' THEN 'NEEDS_OPERATOR_SOURCE' ELSE b.status END,updated_at=now() FROM rq_claims q WHERE q.research_id=b.research_id AND (b.priority<>q.priority OR (b.last_case_id IS NULL AND ((q.eligibility<>'BODY_QUOTE_SUPPORTED' AND b.status<>'CANDIDATE_REVIEW') OR (q.eligibility='BODY_QUOTE_SUPPORTED' AND b.status='CANDIDATE_REVIEW'))))""")
        added=c.execute(CLAIM_CURRENT+"""INSERT INTO rq_verification_backlog(id,research_id,priority,status,reason,checkpoint)
          SELECT md5('rq-backlog:'||q.research_id),q.research_id,q.priority,
          CASE WHEN q.eligibility<>'BODY_QUOTE_SUPPORTED' THEN 'CANDIDATE_REVIEW' ELSE 'NEEDS_OPERATOR_SOURCE' END,
          CASE WHEN q.eligibility<>'BODY_QUOTE_SUPPORTED' THEN '原文是导航或标题式摘录，先审核正文属性' ELSE '未配置独立长期联网检索provider；需要会话工具或用户提供合法原始证据，未发起无限重试' END,
          jsonb_build_object('observation_id',q.observation_id,'document_id',q.document_id,'article_id',q.article_id,'article_version',q.article_version,'evidence_location',q.evidence_location,'source_url',q.source_url)
          FROM active_claims q ON CONFLICT(research_id) DO NOTHING RETURNING id""").fetchall()
        c.execute("""UPDATE rq_verification_backlog b SET attempts=k.n,last_case_id=k.id,status=CASE WHEN k.outcome IN ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED','FORECAST_SOURCE_CONFIRMED','OPINION_ATTRIBUTED','CONFLICT') THEN 'REVIEWED' WHEN k.n>=b.max_attempts THEN 'PAUSED_MAX_ATTEMPTS' ELSE 'NEEDS_OPERATOR_SOURCE' END,
          reason=CASE WHEN k.outcome='ACCESS_FAILED' THEN '真实外部读取失败；保留检查点和失败记录，禁止自动重复请求' ELSE '按持久化逐字段核验记录更新；REVIEWED不代表独立验证或整篇核验' END,updated_at=now()
          FROM (SELECT DISTINCT ON(research_id) research_id,id,outcome,count(*) OVER(PARTITION BY research_id)::int n FROM rq_cases ORDER BY research_id,review_sequence DESC) k
          WHERE k.research_id=b.research_id AND (b.last_case_id IS DISTINCT FROM k.id OR b.attempts<>k.n)""")
        counts=c.execute(CLAIM_CURRENT+'SELECT b.priority,b.status,count(*) tasks FROM rq_verification_backlog b JOIN active_claims q ON q.research_id=b.research_id GROUP BY b.priority,b.status ORDER BY b.priority,b.status').fetchall()
        c.execute("UPDATE rq_verification_backlog b SET status=CASE WHEN s.quality_status='REMOVED' THEN 'REMOVED_LOW_QUALITY' ELSE 'QUARANTINED_QUALITY' END,reason=s.reason,assigned_batch=NULL,lease_until=NULL,updated_at=now() FROM corpus_record_state s WHERE s.record_type='CLAIM' AND s.record_id=b.research_id AND s.quality_status IN ('REMOVED','QUARANTINED')")
    return {'new_tasks':len(added),'counts':counts,'external_search_autonomous':False,'max_attempts':3,'resume_condition':'供给可访问的原始证据或配置合法外部检索provider后逐项执行；受限微信通道不恢复'}


def _strings(value):
    if isinstance(value,str):yield value
    elif isinstance(value,dict):
        for item in value.values():yield from _strings(item)
    elif isinstance(value,list):
        for item in value:yield from _strings(item)

def _source_proof(source,evidence):
    url=str(source.get('url',''))
    from wi_acquisition import canonical_url
    if canonical_url(url)!=url:raise ValueError('External source URL must already be canonical')
    if source.get('method') not in ('web_tool','runtime_http','runtime_http_archive','runtime_http_table','runtime_http_pdf','runtime_http_html'):raise ValueError('Actual HTTP or web-tool provenance required')
    if source.get('method')=='runtime_http_html' and source.get('access_status')=='READ':
        from wi_quantitative_html_proof import validate_html_source
        validate_html_source(source,evidence)
    if source.get('method')=='runtime_http_pdf' and source.get('access_status')=='READ':
        from wi_quantitative_pdf_proof import validate_pdf_source
        validate_pdf_source(source,evidence)
    if source.get('method')=='runtime_http_table' and source.get('access_status')=='READ':
        from wi_quantitative_table_proof import validate_table_source
        validate_table_source(source,evidence)
    if source.get('method') in ('runtime_http','runtime_http_archive') and source.get('access_status')=='READ':
        from wi_quantitative_transport import validate_native_source
        validate_native_source(source,evidence)
    raw_path=Path(source.get('raw_path','')).resolve()
    # Do not expose arbitrary local files through the import endpoint. CLI is local-only, but still restrict proofs.
    if not raw_path.is_relative_to(ROOT/'acceptance') and not raw_path.is_relative_to(ROOT/'runtime'):raise ValueError('Evidence raw file must reside in application D-disk acceptance/runtime')
    raw=raw_path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=source.get('raw_sha256'):raise ValueError('External raw SHA256 mismatch')
    decoded=raw.decode('utf-8-sig')
    try:
        parsed=json.loads(decoded);texts=list(_strings(parsed))
    except json.JSONDecodeError:parsed=None;texts=[decoded]
    text=source.get('text','')
    if text and not any(text in item for item in texts):raise ValueError('Source text must occur exactly in saved raw response')
    quote=evidence.get('quote','')
    read=source.get('access_status')=='READ'
    if read:
        if not re.sub(r'(?m)^\s*L\d+(?:@P\d+)?\s*:\s*','',str(quote)).strip():raise ValueError('A blank tool line is not substantive evidence')
        if isinstance(parsed,dict) and parsed.get('isError'):raise ValueError('Tool error response cannot be READ')
        if source['method']=='web_tool':
            reference=source.get('tool_reference')
            bound=[]
            for actual in texts:
                if not isinstance(reference,str) or not reference:continue
                # Preserve real tool bytes: both header formats identify the same
                # exact reference. Search snippets still lack open/click/find
                # source binding and cannot become a READ proof.
                markers=('【'+reference+'】','\ue200cite\ue202'+reference+'\ue201')
                positions=[actual.find(marker) for marker in markers if marker in actual]
                if not positions:continue
                pos=min(positions)
                start=actual.rfind('\n',0,max(0,pos-1))+1
                header=actual[start:pos].strip()
                metadata=actual[pos:].split('\n',1)[0]
                if not re.search(r'Source: (?:open|click|find)\(',metadata):continue
                if 'Source: find(' in metadata and not re.search(r'Content type: .*;.*Total lines: [1-9][0-9]*',metadata):continue
                urls=re.findall(r'https?://[^\s)]+',header)
                separator=re.search(r'\n-{5,}\n',actual[pos:])
                end=pos+separator.start() if separator else len(actual)
                block=actual[start:end].strip()
                if any(canonical_url(u)==url for u in urls):bound.append(block)
            if not bound:raise ValueError('READ requires actual open/click/find page source header bound to URL and tool reference; search snippets are insufficient')
            if not any(text.strip() in actual for actual in bound):raise ValueError('Read text must belong to the bound opened source')
            if any(re.search(r'(?:Internal Error|Failed to fetch|Access Denied|HTTP (?:403|404|429)|timed? out)',actual[:500],re.I) for actual in bound):raise ValueError('Failed source response cannot be READ')
        if not text or not quote or quote not in text:raise ValueError('External quote must exactly occur in actually read source text')
        status=source.get('http_status')
        if status!=200 and not (status is None and source['method']=='web_tool' and source.get('tool_reference')):raise ValueError('Read source requires HTTP200 or explicit web-tool reference with unknown HTTP status')
    if evidence.get('relation') not in ('SUPPORTS','CONFLICTS','CONTEXT'):raise ValueError('External relation invalid')
    if not evidence.get('reason'):raise ValueError('External evidence reason required')
    return {**source,'text':text,'raw_path':str(raw_path),'text_sha256':hashlib.sha256(text.encode()).hexdigest()}

def import_packet(packet_path):
    packet_path=Path(packet_path).resolve();raw=packet_path.read_bytes();packet=json.loads(raw.decode('utf-8-sig'))
    if packet.get('schema_version')!=VERSION or not isinstance(packet.get('cases'),list):raise ValueError('Unsupported evidence packet')
    phash=hashlib.sha256(raw).hexdigest();iid=digest(['rq-import',phash])[:32]
    existing=db.one('SELECT * FROM rq_imports WHERE packet_hash=%s',(phash,))
    if existing:return {**existing['receipt'],'idempotent_replay':True}
    prepared=[];seen=set()
    for case in packet['cases']:
        if case.get('cohort') not in COHORTS or case.get('outcome') not in OUTCOMES:raise ValueError('Cohort/outcome invalid')
        if not case.get('conclusion'):raise ValueError('Case conclusion required')
        obs=case['observation_id'];key=(obs,case['cohort'])
        if key in seen:raise ValueError('Duplicate observation/cohort in packet')
        seen.add(key)
        row=db.one('SELECT o.*,d.source_article_id,d.source_version,d.source_hash,d.provenance,d.topics,d.url,d.publisher,d.body_complete,d.metadata_only FROM research_observations o JOIN research_documents d ON d.id=o.document_id WHERE o.id=%s',(obs,))
        if not row:raise LookupError('Case observation missing')
        _prepare(row) # independent exact source-version guard, before any writes
        parent_id=case.get('parent_case_id')
        if case.get('is_conflict_review') and not parent_id:raise ValueError('Conflict recheck requires parent_case_id')
        if parent_id:
            parent=db.one('SELECT k.*,q.observation_id FROM rq_cases k JOIN rq_claims q ON q.research_id=k.research_id WHERE k.id=%s',(parent_id,))
            if not parent or parent['observation_id']!=obs or parent['outcome']!='CONFLICT':raise ValueError('Parent conflict must bind the same original observation')
            if case.get('outcome')=='ACCESS_FAILED':raise ValueError('Failed recheck cannot silently clear a previously evidenced conflict')
        if case.get('batch_id') and (not isinstance(case['batch_id'],str) or len(case['batch_id'])>180):raise ValueError('Invalid batch_id')
        sources=[(_source_proof(e['source'],e),e) for e in case.get('external_evidence',[])]
        supports=[(s,e) for s,e in sources if s['access_status']=='READ' and e['relation']=='SUPPORTS']
        conflicts=[(s,e) for s,e in sources if s['access_status']=='READ' and e['relation']=='CONFLICTS']
        outcome=case['outcome'];compare=case.get('comparison',{})
        if parent_id and outcome=='UNVERIFIED':
            clarification=case.get('review_resolution') in ('SCOPE_CLARIFIED','EXTRACTION_CORRECTED')
            original_reads=[(src,e) for src,e in sources if src['access_status']=='READ' and src['source_type'] in PRIMARY and e['relation'] in ('SUPPORTS','CONTEXT')]
            incomparable_explained=compare.get('scope_compatible') is False and compare.get('claims_are_equivalent') is False and len({src['url'] for src,e in original_reads})>=2
            scope_explained=compare.get('scope_compatible') is True or incomparable_explained
            if not clarification or not scope_explained or not compare.get('reason') or not compare.get('resolution_reason') or not original_reads:
                raise ValueError('Conflict-to-unverified clarification needs explicit scope resolution and actually read primary evidence; no silent conflict removal')
        if outcome not in ('UNVERIFIED','ACCESS_FAILED'):
            if outcome in CONFIRMED and eligibility(row['url'],row['quote'])!='BODY_QUOTE_SUPPORTED':raise ValueError('Heading/navigation/code/example cannot be confirmed as a research fact')
            if compare.get('scope_compatible') is not True:raise ValueError('Reviewed success/conflict requires explicit comparable metric/period/geography/definition rationale')
            if not compare.get('reason'):raise ValueError('Comparison reason required')
            if outcome=='CONFLICT':
                if not conflicts:raise ValueError('Conflict requires actually read contradictory quote')
            elif not supports:raise ValueError('Confirmed/attributed outcome requires actually read supporting quote')
            if outcome in CONFIRMED or outcome=='FORECAST_SOURCE_CONFIRMED':
                if not any(s.get('source_type') in PRIMARY for s,e in supports):raise ValueError('Original primary source required')
            if outcome=='INDEPENDENTLY_CORROBORATED':
                from wi_verification_policy import require_independent,source_edge
                require_independent([source_edge(source,e) for source,e in supports],compare.get('independence_reason'))
            from wi_quantitative_scope import reviewed_claim_kind
            if outcome in CONFIRMED and reviewed_claim_kind(row,case,claim_kind) in ('FORECAST','AUTHOR_OPINION','INFERENCE'):raise ValueError('Forecast/opinion/inference cannot be verified as an objective fact')
        quantitative=case.get('quantitative')
        if quantitative:
            if not quantitative.get('value') or str(quantitative['value']) not in row['quote']:raise ValueError('Reviewed quantitative value must occur literally in original quote')
            if quantitative.get('source_expression') and quantitative['source_expression']!=row['quote']:raise ValueError('Quantitative source expression must preserve full original quote')
            if quantitative.get('metric_type') not in {x[0] for x in METRIC_PATTERNS}|{'other_reported_quantity'}:raise ValueError('Quantitative metric type invalid')
        for corr in case.get('corrections',[]):
            if not all(k in corr for k in ('field','original_value','corrected_value','reason','evidence_url')):raise ValueError('Correction must preserve original, corrected value and evidence')
            if corr['evidence_url'] not in [s['url'] for s,e in sources if s['access_status']=='READ']:raise ValueError('Correction requires actually read evidence URL')
        prepared.append((case,sources))
    receipt={'import_id':iid,'packet_hash':phash,'cases':len(prepared),'case_ids':[],'new_claims':0,'new_sources':0,'new_evidence':0,'new_field_corrections':0,'source_articles_modified':False,'idempotent_replay':False}
    with db.connection() as c:
        c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('rq-import:'+phash,))
        existing=c.execute('SELECT * FROM rq_imports WHERE packet_hash=%s',(phash,)).fetchone()
        if existing:return {**existing['receipt'],'idempotent_replay':True}
        tables=['rq_claims','rq_claim_topics','rq_quantities','rq_imports','rq_sources','rq_cases','rq_external_evidence','rq_field_corrections']
        before={t:c.execute('SELECT count(*) n FROM '+t).fetchone()['n'] for t in tables}
        c.execute('INSERT INTO rq_imports(id,packet_hash,source_path,case_count,receipt) VALUES(%s,%s,%s,%s,%s)',(iid,phash,str(packet_path),len(prepared),db.Jsonb({})))
        for case,sources in prepared:
            was=c.execute('SELECT research_id FROM rq_claims WHERE observation_id=%s',(case['observation_id'],)).fetchone()
            rid=ensure_claim(case['observation_id'],c);receipt['new_claims']+=not bool(was)
            c.execute('SELECT research_id FROM rq_claims WHERE research_id=%s FOR UPDATE',(rid,))
            cid=digest([iid,rid,case['cohort']])[:32];outcome=case['outcome']
            verified=datetime.now(timezone.utc) if outcome not in ('UNVERIFIED','ACCESS_FAILED') else None
            c.execute('''INSERT INTO rq_cases(id,research_id,import_id,cohort,outcome,conclusion,comparison,verified_at,evidence_count,packet_case,parent_case_id,batch_id,created_at)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp())''',(cid,rid,iid,case['cohort'],outcome,case['conclusion'],db.Jsonb(case.get('comparison',{})),verified,len(sources),db.Jsonb(case),case.get('parent_case_id'),case.get('batch_id') or packet.get('batch_id')))
            for source,e in sources:
                sid=digest([source['url'],source['raw_sha256'],source['text_sha256']])[:32]
                added=c.execute('''INSERT INTO rq_sources(id,url,title,publisher,source_type,fetched_at,method,http_status,access_status,tool_reference,raw_path,raw_sha256,text_sha256,source_text)
                  VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id''',
                  (sid,source['url'],source.get('title') or '',source.get('publisher') or '',source['source_type'],source.get('fetched_at'),source['method'],source.get('http_status'),source['access_status'],source.get('tool_reference'),source['raw_path'],source['raw_sha256'],source['text_sha256'],source['text'])).fetchone()
                receipt['new_sources']+=bool(added)
                c.execute('INSERT INTO rq_external_evidence(id,case_id,source_id,quote,location,relation,independence_group,reason,evidence_source_role) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                  (db.uid(),cid,sid,e.get('quote',''),(json.dumps(e.get('location'),ensure_ascii=False,sort_keys=True) if isinstance(e.get('location'),dict) else str(e.get('location',''))),e['relation'],e.get('independence_group',''),e['reason'],evidence_role(source)));receipt['new_evidence']+=1
            for corr in case.get('corrections',[]):
                c.execute('''INSERT INTO rq_field_corrections(id,case_id,research_id,field,original_value,corrected_value,reason,evidence_url) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',
                  (db.uid(),cid,rid,corr['field'],db.Jsonb(corr['original_value']),db.Jsonb(corr['corrected_value']),corr['reason'],corr['evidence_url']));receipt['new_field_corrections']+=1
            if case.get('quantitative'):
                q={**case['quantitative'],**({'metric_scope':case['metric_scope']} if case.get('metric_scope') else {})}
                from wi_corpus_quality import archive_quantity_before_update
                archive_quantity_before_update(rid,c)
                old_quantity=c.execute('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,)).fetchone()
                for field in ('metric_type','value','unit','currency','statistical_year','geography','research_object','measurement_basis','is_estimate'):
                    prior=old_quantity.get(field) if old_quantity else None;updated=q.get(field)
                    if prior==updated:continue
                    if any(corr.get('field') in (field,'quantitative.'+field) and corr.get('original_value')==prior and corr.get('corrected_value')==updated for corr in case.get('corrections',[])):
                        continue  # The already-preserved explicit field correction is authoritative.
                    evidence_url=next((source['url'] for source,e in sources if source['access_status']=='READ'),c.execute('SELECT source_url FROM rq_claims WHERE research_id=%s',(rid,)).fetchone()['source_url'])
                    c.execute('INSERT INTO rq_field_corrections(id,case_id,research_id,field,original_value,corrected_value,reason,evidence_url) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',
                      (db.uid(),cid,rid,'quantitative.'+field,db.Jsonb(prior),db.Jsonb(updated),'逐字段原文/原始披露口径核对；原始observation保持不变，缺失信息不推断。',evidence_url));receipt['new_field_corrections']+=1
                c.execute("""INSERT INTO rq_quantities(research_id,metric_type,value,unit,currency,statistical_year,geography,research_object,source_expression,source_urls,measurement_basis,is_estimate,verification_status,fields)
                 VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                 ON CONFLICT(research_id) DO UPDATE SET metric_type=EXCLUDED.metric_type,value=EXCLUDED.value,unit=EXCLUDED.unit,currency=EXCLUDED.currency,statistical_year=EXCLUDED.statistical_year,geography=EXCLUDED.geography,research_object=EXCLUDED.research_object,source_expression=EXCLUDED.source_expression,source_urls=EXCLUDED.source_urls,measurement_basis=EXCLUDED.measurement_basis,is_estimate=EXCLUDED.is_estimate,fields=rq_quantities.fields||EXCLUDED.fields""",
                 (rid,q['metric_type'],str(q['value']),q.get('unit'),q.get('currency'),q.get('statistical_year'),q.get('geography'),q.get('research_object'),case.get('source_expression') or c.execute('SELECT original_evidence FROM rq_claims WHERE research_id=%s',(rid,)).fetchone()['original_evidence'],db.Jsonb(q.get('source_urls',[])),q.get('measurement_basis'),q.get('is_estimate'),outcome,db.Jsonb({'reviewed_field_context':q,'review_case_id':cid,'not_normalized_across_differing_scope':True})))
            old_kind=c.execute('SELECT claim_kind,observation_id FROM rq_claims WHERE research_id=%s',(rid,)).fetchone()
            original=c.execute('SELECT quote,assertion_kind FROM research_observations WHERE id=%s',(old_kind['observation_id'],)).fetchone()
            from wi_quantitative_scope import reviewed_claim_kind
            corrected_kind=reviewed_claim_kind({**original,'publisher':c.execute('SELECT publisher FROM research_documents WHERE id=(SELECT document_id FROM rq_claims WHERE research_id=%s)',(rid,)).fetchone()['publisher']},case,claim_kind)
            if old_kind['claim_kind']!=corrected_kind:
                c.execute('INSERT INTO rq_field_corrections(id,case_id,research_id,field,original_value,corrected_value,reason,evidence_url) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',
                  (db.uid(),cid,rid,'claim_kind',db.Jsonb(old_kind['claim_kind']),db.Jsonb(corrected_kind),('original-metric-scope-1.0：保留完整原文及不可变观察，仅当前数值按完整原文分句、明确对象期间及实际READ原始披露审阅；相邻未来指引不并入已实现字段。' if case.get('metric_scope') else 'quality-claim-kind-1.4：结构预测、具明确对照模型的抗体-抗原高精度预测及对照实验中的predictive performance/accuracy为技术任务性能，computational inference为计算术语；不能仅凭词根判未来预测或推断。保留expect/expected/will等真实未来语境保护，原始obs不改。'),(next((source['url'] for source,e in sources if source['access_status']=='READ' and source['source_type'] in PRIMARY),None) if case.get('metric_scope') else None) or c.execute('SELECT source_url FROM rq_claims WHERE research_id=%s',(rid,)).fetchone()['source_url']));receipt['new_field_corrections']+=1
            if case.get('parent_case_id'):
                prior=c.execute('SELECT verification_status FROM rq_claims WHERE research_id=%s',(rid,)).fetchone()['verification_status']
                if prior!=outcome:
                    primary_url=next((source['url'] for source,e in sources if source['access_status']=='READ' and source['source_type'] in PRIMARY),None)
                    c.execute('INSERT INTO rq_field_corrections(id,case_id,research_id,field,original_value,corrected_value,reason,evidence_url) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',(db.uid(),cid,rid,'verification_status',db.Jsonb(prior),db.Jsonb(outcome),case['conclusion'],primary_url or c.execute('SELECT source_url FROM rq_claims WHERE research_id=%s',(rid,)).fetchone()['source_url']));receipt['new_field_corrections']+=1
            c.execute('UPDATE rq_claims SET verification_status=%s,verified_at=%s,claim_kind=%s WHERE research_id=%s',(outcome,verified,corrected_kind,rid))
            c.execute('UPDATE rq_quantities SET verification_status=%s WHERE research_id=%s',(outcome,rid))
            from wi_corpus_quality import gate_verification
            gate_verification(cid,c)
            receipt['case_ids'].append(cid)
            c.execute("UPDATE rq_verification_backlog SET assigned_batch=NULL,lease_until=NULL,updated_at=now() WHERE research_id=%s AND (assigned_batch IS NULL OR assigned_batch=%s)",(rid,case.get('batch_id') or packet.get('batch_id')))
        receipt['database_row_deltas']={t:c.execute('SELECT count(*) n FROM '+t).fetchone()['n']-before[t] for t in tables}
        receipt['total_new_rows']=sum(receipt['database_row_deltas'].values())
        c.execute('UPDATE rq_imports SET receipt=%s WHERE id=%s',(db.Jsonb(receipt),iid))
    return receipt

# One overview statement shares the immutable source projection and canonical
# claims. JSON conversion is restricted to small aggregate rows, never raw q/r.
_OVERVIEW_SELECTS={'structure': "SELECT count(*) unique_source_records,\n count(*) FILTER(WHERE record_type IN ('ARTICLE','ARTICLE_LEAD')) unique_article_family,\n count(*) FILTER(WHERE record_type IN ('ARTICLE','ARTICLE_LEAD') AND industry_relevant) unique_research_articles,\n COALESCE(sum(jsonb_array_length(topics)),0) article_topic_links,\n COALESCE(sum(jsonb_array_length(technology_routes)),0) technology_route_records,\n count(*) FILTER(WHERE body_complete AND NOT metadata_only) body_supported_records,\n count(*) FILTER(WHERE metadata_only) metadata_candidates,\n count(*) FILTER(WHERE body_complete AND NOT metadata_only AND record_type IN ('ARTICLE','ARTICLE_LEAD')) fulltext_article_records,\n count(*) FILTER(WHERE body_complete AND NOT metadata_only AND record_type NOT IN ('ARTICLE','ARTICLE_LEAD')) fulltext_material_records,\n COALESCE(sum(jsonb_array_length(topics)) FILTER(WHERE record_type IN ('ARTICLE','ARTICLE_LEAD')),0) article_family_topic_links,\n COALESCE(sum(jsonb_array_length(topics)) FILTER(WHERE record_type NOT IN ('ARTICLE','ARTICLE_LEAD')),0) material_topic_links,\n COALESCE(sum(jsonb_array_length(topics)) FILTER(WHERE body_complete AND NOT metadata_only),0) body_supported_topic_links,\n COALESCE(sum(jsonb_array_length(topics)) FILTER(WHERE metadata_only),0) metadata_topic_links,\n COALESCE(sum(jsonb_array_length(technology_routes)) FILTER(WHERE body_complete AND NOT metadata_only),0) body_supported_technology_routes,\n COALESCE(sum(jsonb_array_length(technology_routes)) FILTER(WHERE metadata_only),0) metadata_technology_routes,\n count(*) FILTER(WHERE COALESCE(url,'') !~ '^https?://') missing_source_url_records,\n count(*) FILTER(WHERE metadata_only OR source_article_id IS NULL OR source_version IS NULL) missing_original_body_records\n FROM current", 'observations': "SELECT count(*) claim_records,\n count(*) FILTER(WHERE o.data ? 'raw_value') quantitative_records,\n count(DISTINCT o.document_id) FILTER(WHERE o.data ? 'raw_value') quantitative_source_documents,\n count(*) FILTER(WHERE current.body_complete AND NOT current.metadata_only) body_supported_claims,\n count(*) FILTER(WHERE current.metadata_only) metadata_generated_claims,\n count(*) FILTER(WHERE o.field='technology_route') technology_route_evidence_records,\n count(DISTINCT (current.identity_key,o.paragraph_id)) distinct_evidence_paragraphs,\n count(DISTINCT (current.identity_key,o.quote)) distinct_article_quotes\n FROM current JOIN cq_active_observations o ON o.document_id=current.id", 'quality': "SELECT count(*) FILTER(WHERE q.body_complete) body_supported_excerpts,\n          count(*) FILTER(WHERE q.body_complete AND q.eligibility='BODY_QUOTE_SUPPORTED') body_supported_knowledge,\n          count(*) FILTER(WHERE NOT q.body_complete) incomplete_body_candidate_excerpts,\n          count(*) FILTER(WHERE NOT q.body_complete AND n.research_id IS NOT NULL) incomplete_body_quantitative_candidates,\n          count(*) FILTER(WHERE q.body_complete AND q.verification_status IN ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED') AND n.research_id IS NOT NULL) verified_quantitative,\n          count(*) FILTER(WHERE q.body_complete AND q.verification_status='PRIMARY_DISCLOSURE_CONFIRMED' AND n.research_id IS NOT NULL) primary_disclosure_quantitative,\n          count(*) FILTER(WHERE q.body_complete AND q.verification_status='INDEPENDENTLY_CORROBORATED' AND n.research_id IS NOT NULL) independently_corroborated_quantitative,\n          count(*) FILTER(WHERE (NOT q.body_complete OR q.verification_status NOT IN ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED','CONFLICT')) AND n.research_id IS NOT NULL) unverified_quantitative,\n          count(*) FILTER(WHERE q.body_complete AND q.verification_status='CONFLICT' AND n.research_id IS NOT NULL) conflicting_quantitative,\n          count(*) FILTER(WHERE q.body_complete AND q.verification_status='FORECAST_SOURCE_CONFIRMED' AND n.research_id IS NOT NULL) attributed_forecast_quantitative,\n          count(*) FILTER(WHERE q.body_complete AND q.verification_status IN ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED') AND q.research_type IN ('technology_route','implementation','advantages','limitations','benchmarks','papers')) verified_technical_facts,\n          count(*) FILTER(WHERE q.eligibility<>'BODY_QUOTE_SUPPORTED') navigation_or_headline_candidates\n          FROM active_claims q LEFT JOIN cq_active_quantities n ON n.research_id=q.research_id", 'linked_primary_papers_reports': "SELECT count(DISTINCT s.url) n FROM cq_active_external_evidence e JOIN cq_active_sources s ON s.id=e.source_id JOIN cq_active_cases k ON k.id=e.case_id WHERE s.access_status='READ' AND COALESCE(e.evidence_source_role,s.source_type) IN ('original_paper','original_research_report')", 'linked_official_benchmarks': "SELECT count(DISTINCT s.url) n FROM cq_active_external_evidence e JOIN cq_active_sources s ON s.id=e.source_id JOIN cq_active_cases k ON k.id=e.case_id WHERE s.access_status='READ' AND COALESCE(e.evidence_source_role,s.source_type)='official_benchmark'", 'chain_quantitative_records': 'SELECT count(*) n FROM active_claims q JOIN cq_active_quantities n ON n.research_id=q.research_id', 'field_corrections': 'SELECT count(*) n FROM rq_field_corrections', 'eligibility_counts': 'SELECT eligibility,count(*) extracted_excerpts FROM active_claims GROUP BY eligibility', 'rule_field_corrections': 'SELECT count(*) n FROM rq_rule_audits', 'backlog': 'SELECT b.priority,b.status,count(*) tasks FROM rq_verification_backlog b JOIN active_claims q ON q.research_id=b.research_id GROUP BY b.priority,b.status ORDER BY b.priority,b.status', 'backlog_history': 'SELECT count(*) historical_backlog_rows,count(*) FILTER(WHERE q.research_id IS NOT NULL) active_backlog_rows,count(*) FILTER(WHERE q.research_id IS NULL) superseded_source_backlog_rows FROM rq_verification_backlog b LEFT JOIN active_claims q ON q.research_id=b.research_id', 'technical_route_confirmed_disclosures': "SELECT count(*) n FROM latest_cases WHERE current_body_complete AND cohort='technology_route' AND outcome IN ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED')", 'performance_confirmed_disclosures': "SELECT count(*) n FROM latest_cases WHERE current_body_complete AND cohort='performance_benchmark' AND outcome IN ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED')", 'pilot_cases': 'SELECT count(*) n FROM rq_cases', 'missing_primary_source_records': "SELECT count(*) n FROM active_claims q WHERE NOT EXISTS(SELECT 1 FROM cq_active_cases k JOIN cq_active_external_evidence e ON e.case_id=k.id JOIN cq_active_sources s ON s.id=e.source_id WHERE k.research_id=q.research_id AND s.access_status='READ' AND COALESCE(e.evidence_source_role,s.source_type) IN ('official_financial','official_product','original_paper','official_benchmark','government','original_research_report','original_interview','official_investor'))", 'observation_chain': "SELECT count(*) current_body_observations,\n count(*) FILTER(WHERE q.research_id IS NULL) unindexed_body_claims,\n count(*) FILTER(WHERE q.research_id IS NOT NULL AND q.document_id=o.document_id) direct_current_index_observations,\n count(*) FILTER(WHERE q.research_id IS NOT NULL AND q.document_id<>o.document_id) reused_immutable_body_observations\n FROM current JOIN cq_active_observations o ON o.document_id=current.id\n LEFT JOIN active_claims q ON q.projected_current_document_id=o.document_id\n AND q.canonical_paragraph_id=o.paragraph_id AND q.original_evidence=o.quote\n AND q.research_type=o.field AND q.canonical_literal IS NOT DISTINCT FROM o.data->>'raw_value'\n WHERE current.body_complete AND NOT current.metadata_only", 'cohorts': 'SELECT cohort,outcome,count(*) cases FROM latest_cases GROUP BY cohort,outcome ORDER BY cohort,outcome', 'current_statuses': 'SELECT outcome,count(*) unique_research_records FROM latest_cases GROUP BY outcome ORDER BY outcome', 'history_statuses': 'SELECT outcome,count(*) historical_case_rows FROM rq_cases GROUP BY outcome ORDER BY outcome', 'conflict_rechecks': 'SELECT count(*) historical_rechecks,count(DISTINCT parent_case_id) parent_conflicts_rechecked FROM rq_cases WHERE parent_case_id IS NOT NULL', 'quantities': 'SELECT n.metric_type,count(*) records FROM cq_active_quantities n JOIN active_claims q ON q.research_id=n.research_id GROUP BY n.metric_type ORDER BY records DESC'}

def _aggregate_row_json(sql):
    return '(SELECT to_jsonb(summary) FROM ('+sql+') summary)'

def _aggregate_rows_json(sql):
    return "(SELECT COALESCE(jsonb_agg(to_jsonb(summary)), '[]'::jsonb) FROM ("+sql+') summary)'

def _aggregate_scalar(sql):
    return '(SELECT n FROM ('+sql+') summary)'

_OVERVIEW_CURRENT_COLUMNS=('id','identity_key','source_article_id','source_version',
 'body_complete','metadata_only','record_type','industry_relevant','topics',
 'technology_routes','url','provenance')
_OVERVIEW_CURRENT=CURRENT.replace('current AS (SELECT r.* FROM cq_active_documents r',
 'current AS (SELECT '+','.join('r.'+name for name in _OVERVIEW_CURRENT_COLUMNS)+' FROM cq_active_documents r',1)
_OVERVIEW_CASE_CURRENT=CASE_CURRENT.replace(CURRENT,_OVERVIEW_CURRENT,1).replace(
 'SELECT DISTINCT ON(k.research_id) k.*,q.body_complete current_body_complete',
 'SELECT DISTINCT ON(k.research_id) k.research_id,k.cohort,k.outcome,q.body_complete current_body_complete',1)
# Role membership is shared across all aggregate consumers and any active case
# in history. The latest-case restriction belongs only to latest-case metrics.
_OVERVIEW_READ_EVIDENCE_CTES=""", overview_read_evidence AS MATERIALIZED (
 SELECT k.research_id,s.url,COALESCE(e.evidence_source_role,s.source_type) effective_source_role
 FROM cq_active_cases k JOIN cq_active_external_evidence e ON e.case_id=k.id
 JOIN cq_active_sources s ON s.id=e.source_id WHERE s.access_status='READ'),
 overview_primary_supported_rids AS MATERIALIZED (
 SELECT DISTINCT research_id FROM overview_read_evidence
 WHERE effective_source_role IN ('official_financial','official_product','original_paper',
 'official_benchmark','government','original_research_report','original_interview','official_investor')) """
_OVERVIEW_SELECTS['linked_primary_papers_reports']="SELECT count(DISTINCT url) n FROM overview_read_evidence WHERE effective_source_role IN ('original_paper','original_research_report')"
_OVERVIEW_SELECTS['linked_official_benchmarks']="SELECT count(DISTINCT url) n FROM overview_read_evidence WHERE effective_source_role='official_benchmark'"
_OVERVIEW_SELECTS['missing_primary_source_records']="SELECT count(*) n FROM active_claims q LEFT JOIN overview_primary_supported_rids p ON p.research_id=q.research_id WHERE p.research_id IS NULL"
# The overview consumes each formal observation/quantity set once. Only these
# small fields are required; original JSON and body evidence are not copied.
_OVERVIEW_RESEARCH_CTES=""", overview_current_observations AS MATERIALIZED (
 SELECT o.id,o.document_id,o.field,o.quote,o.paragraph_id,
 o.data ? 'raw_value' has_raw_value,o.data->>'raw_value' canonical_literal
 FROM cq_active_observations o JOIN current ON current.id=o.document_id),
 overview_quantities AS MATERIALIZED (
 SELECT research_id,metric_type FROM cq_active_quantities) """
_OVERVIEW_SELECTS['observations']=_OVERVIEW_SELECTS['observations'].replace(
 'JOIN cq_active_observations o','JOIN overview_current_observations o').replace(
 "o.data ? 'raw_value'",'o.has_raw_value')
_OVERVIEW_SELECTS['observation_chain']=_OVERVIEW_SELECTS['observation_chain'].replace(
 'JOIN cq_active_observations o','JOIN overview_current_observations o').replace(
 "o.data->>'raw_value'",'o.canonical_literal')
for _overview_quantity_key in ('quality','chain_quantitative_records','quantities'):
    _OVERVIEW_SELECTS[_overview_quantity_key]=_OVERVIEW_SELECTS[_overview_quantity_key].replace(
        'cq_active_quantities n','overview_quantities n')
_OVERVIEW_ARRAY_KEYS=('eligibility_counts','backlog')
_OVERVIEW_SCALAR_KEYS=('linked_primary_papers_reports','linked_official_benchmarks',
 'chain_quantitative_records','field_corrections','rule_field_corrections',
 'technical_route_confirmed_disclosures','performance_confirmed_disclosures',
 'pilot_cases','missing_primary_source_records')
OVERVIEW_SQL=_OVERVIEW_CASE_CURRENT+_OVERVIEW_READ_EVIDENCE_CTES+_OVERVIEW_RESEARCH_CTES+", overview_structure_counts AS MATERIALIZED ("+_OVERVIEW_SELECTS['structure']+"), overview_observation_counts AS MATERIALIZED ("+_OVERVIEW_SELECTS['observations']+"), overview_quality_counts AS MATERIALIZED ("+_OVERVIEW_SELECTS['quality']+"), overview_current_statuses AS MATERIALIZED ("+_OVERVIEW_SELECTS['current_statuses']+" ) SELECT jsonb_build_object("+ \
 "'statistics_computation',jsonb_build_object('as_of',statement_timestamp()),'structure',(SELECT to_jsonb(summary) FROM overview_structure_counts summary) || (SELECT to_jsonb(summary) FROM overview_observation_counts summary),"+ \
 "'quality',(SELECT to_jsonb(summary) FROM overview_quality_counts summary) || jsonb_build_object("+ \
 ','.join("'"+key+"',"+_aggregate_scalar(_OVERVIEW_SELECTS[key]) for key in _OVERVIEW_SCALAR_KEYS)+','+ \
 ','.join("'"+key+"',"+_aggregate_rows_json(_OVERVIEW_SELECTS[key]) for key in _OVERVIEW_ARRAY_KEYS)+ \
 ", 'backlog_history',"+_aggregate_row_json(_OVERVIEW_SELECTS['backlog_history'])+ \
 ", 'conflict_rechecks',"+_aggregate_row_json(_OVERVIEW_SELECTS['conflict_rechecks'])+ \
 ", 'metadata_candidates',(SELECT metadata_candidates FROM overview_structure_counts),"+ \
 "'current_reviewed_records',(SELECT COALESCE(sum(unique_research_records),0) FROM overview_current_statuses)) || "+_aggregate_row_json(_OVERVIEW_SELECTS['observation_chain'])+','+ \
 "'pilot_by_cohort',"+_aggregate_rows_json(_OVERVIEW_SELECTS['cohorts'])+','+ \
 "'current_by_status',"+_aggregate_rows_json('SELECT * FROM overview_current_statuses ORDER BY outcome')+','+ \
 "'historical_by_status',"+_aggregate_rows_json(_OVERVIEW_SELECTS['history_statuses'])+','+ \
 "'quantity_types',"+_aggregate_rows_json(_OVERVIEW_SELECTS['quantities'])+') payload'

# The background producer uses fixed bounded statements under one MVCC snapshot.
# Prefixes and consumer expressions remain the exact guarded overview expressions.
_OVERVIEW_BACKGROUND_PREFIX=_OVERVIEW_CASE_CURRENT+_OVERVIEW_READ_EVIDENCE_CTES+_OVERVIEW_RESEARCH_CTES

def _overview_group_sql(value_expression,extra_ctes=''):
    return _OVERVIEW_BACKGROUND_PREFIX+extra_ctes+" SELECT jsonb_build_object('as_of',transaction_timestamp(),'snapshot_token',pg_current_snapshot()::text,'value',"+value_expression+') result'

_OVERVIEW_BACKGROUND_GROUPS=[
 {'name':'structure_observations','sql':_overview_group_sql("jsonb_build_object('structure',"+_aggregate_row_json(_OVERVIEW_SELECTS['structure'])+' || '+_aggregate_row_json(_OVERVIEW_SELECTS['observations'])+')')},
 {'name':'quality_quantities','sql':_overview_group_sql("jsonb_build_object('quality',"+_aggregate_row_json(_OVERVIEW_SELECTS['quality'])+" || jsonb_build_object('chain_quantitative_records',"+_aggregate_scalar(_OVERVIEW_SELECTS['chain_quantitative_records'])+",'eligibility_counts',"+_aggregate_rows_json(_OVERVIEW_SELECTS['eligibility_counts'])+"),'quantity_types',"+_aggregate_rows_json(_OVERVIEW_SELECTS['quantities'])+')')},
 {'name':'source_evidence_coverage','sql':_overview_group_sql("jsonb_build_object('quality',jsonb_build_object("+','.join("'"+key+"',"+_aggregate_scalar(_OVERVIEW_SELECTS[key]) for key in ('linked_primary_papers_reports','linked_official_benchmarks','missing_primary_source_records'))+'))')},
 {'name':'verification_backlog','sql':_overview_group_sql("jsonb_build_object('quality',jsonb_build_object('backlog',"+_aggregate_rows_json(_OVERVIEW_SELECTS['backlog'])+",'backlog_history',"+_aggregate_row_json(_OVERVIEW_SELECTS['backlog_history'])+'))')},
 {'name':'latest_reviewed_cases','sql':_overview_group_sql("jsonb_build_object('quality',jsonb_build_object('technical_route_confirmed_disclosures',"+_aggregate_scalar(_OVERVIEW_SELECTS['technical_route_confirmed_disclosures'])+",'performance_confirmed_disclosures',"+_aggregate_scalar(_OVERVIEW_SELECTS['performance_confirmed_disclosures'])+",'current_reviewed_records',(SELECT COALESCE(sum(unique_research_records),0) FROM overview_current_statuses)),'pilot_by_cohort',"+_aggregate_rows_json(_OVERVIEW_SELECTS['cohorts'])+",'current_by_status',"+_aggregate_rows_json('SELECT * FROM overview_current_statuses ORDER BY outcome')+')',", overview_current_statuses AS MATERIALIZED ("+_OVERVIEW_SELECTS['current_statuses']+')')},
 {'name':'body_chain_coverage','sql':_overview_group_sql("jsonb_build_object('quality',"+_aggregate_row_json(_OVERVIEW_SELECTS['observation_chain'])+')')},
 {'name':'history_corrections','sql':_overview_group_sql("jsonb_build_object('quality',jsonb_build_object("+','.join("'"+key+"',"+_aggregate_scalar(_OVERVIEW_SELECTS[key]) for key in ('field_corrections','rule_field_corrections','pilot_cases'))+",'conflict_rechecks',"+_aggregate_row_json(_OVERVIEW_SELECTS['conflict_rechecks'])+"),'historical_by_status',"+_aggregate_rows_json(_OVERVIEW_SELECTS['history_statuses'])+')')}
]
_OVERVIEW_BACKGROUND_PLAN={'schema_version':'research-overview-rr-groups-1',
 'execution_mode':'GROUPED_REPEATABLE_READ','isolation_level':'REPEATABLE READ READ ONLY',
 'statement_timeout_ms':30000,'total_budget_ms':240000,
 'control_sql':'SELECT transaction_timestamp() as_of,pg_current_snapshot()::text snapshot_token',
 'groups':_OVERVIEW_BACKGROUND_GROUPS}

def overview_snapshot_plan():
    return json.loads(json.dumps(_OVERVIEW_BACKGROUND_PLAN,ensure_ascii=False))

def overview_snapshot_fingerprint():
    return hashlib.sha256(json.dumps(overview_snapshot_plan(),ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()

def overview_sql_fingerprint():
    """Version the exact guarded SQL, rather than a file replay or display number."""
    return hashlib.sha256(OVERVIEW_SQL.encode('utf-8')).hexdigest()

def overview_snapshot_contract():
    """Required field names, never fixed metric values, for this complete report."""
    return {'required_top_level': ['observed_at', 'structure', 'quality', 'pilot_by_cohort', 'current_by_status', 'historical_by_status', 'quantity_types', 'definitions', 'sql', 'statistics_computation', 'source_rows_modified', 'whole_article_verified_implied'], 'structure_counts': ['article_family_topic_links', 'article_topic_links', 'body_supported_claims', 'body_supported_records', 'body_supported_technology_routes', 'body_supported_topic_links', 'claim_records', 'distinct_article_quotes', 'distinct_evidence_paragraphs', 'fulltext_article_records', 'fulltext_material_records', 'material_topic_links', 'metadata_candidates', 'metadata_generated_claims', 'metadata_technology_routes', 'metadata_topic_links', 'missing_original_body_records', 'missing_source_url_records', 'quantitative_records', 'quantitative_source_documents', 'technology_route_evidence_records', 'technology_route_records', 'unique_article_family', 'unique_research_articles', 'unique_source_records'], 'quality_counts': ['attributed_forecast_quantitative', 'body_supported_excerpts', 'body_supported_knowledge', 'chain_quantitative_records', 'conflicting_quantitative', 'current_body_observations', 'current_reviewed_records', 'direct_current_index_observations', 'field_corrections', 'incomplete_body_candidate_excerpts', 'incomplete_body_quantitative_candidates', 'independently_corroborated_quantitative', 'linked_official_benchmarks', 'linked_primary_papers_reports', 'metadata_candidates', 'missing_primary_source_records', 'navigation_or_headline_candidates', 'performance_confirmed_disclosures', 'pilot_cases', 'primary_disclosure_quantitative', 'reused_immutable_body_observations', 'rule_field_corrections', 'technical_route_confirmed_disclosures', 'unindexed_body_claims', 'unverified_quantitative', 'verified_quantitative', 'verified_technical_facts'], 'quality_arrays': {'backlog': ['priority', 'status', 'tasks'], 'eligibility_counts': ['eligibility', 'extracted_excerpts']}, 'quality_objects': {'backlog_history': ['active_backlog_rows', 'historical_backlog_rows', 'superseded_source_backlog_rows'], 'conflict_rechecks': ['historical_rechecks', 'parent_conflicts_rechecked']}, 'report_arrays': {'pilot_by_cohort': ['cases', 'cohort', 'outcome'], 'current_by_status': ['outcome', 'unique_research_records'], 'historical_by_status': ['historical_case_rows', 'outcome'], 'quantity_types': ['metric_type', 'records']}}

def overview_snapshot():
    """Fast read of a complete database statistic snapshot; never run live SQL here."""
    from wi_research_overview_snapshot import get_overview_snapshot
    return get_overview_snapshot(sql_fingerprint=overview_snapshot_fingerprint())

def overview():
    with db.connection() as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        c.execute("SET LOCAL statement_timeout='30s'")
        payload=c.execute(OVERVIEW_SQL).fetchone()['payload']
    return _overview_report(payload)

def overview_background():
    """Compute all fixed groups on one read-only repeatable-read connection.

    No intermediate report is returned or published. A failed group discards the
    entire computation; the finite durable job determines whether to retry.
    """
    plan=overview_snapshot_plan();fingerprint=overview_snapshot_fingerprint()
    deadline=time.monotonic()+plan['total_budget_ms']/1000
    completed=[];payload={'quality':{}};stage='snapshot_control'
    try:
        with db.connection() as c:
            c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            c.execute("SET LOCAL statement_timeout='30s'")
            control=c.execute(plan['control_sql']).fetchone()
            as_of=control['as_of'];token=control['snapshot_token']
            if not isinstance(as_of,datetime) or as_of.tzinfo is None or not isinstance(token,str) or not token:raise ValueError('Actual repeatable-read snapshot metadata missing')
            for group in plan['groups']:
                stage=group['name'];remaining=deadline-time.monotonic()
                if remaining<=0:raise TimeoutError('Complete statistics total budget exhausted')
                limit=max(1,min(plan['statement_timeout_ms'],int(remaining*1000)))
                c.execute("SET LOCAL statement_timeout='"+str(limit)+"ms'")
                started=datetime.now(timezone.utc);tick=time.monotonic()
                part=c.execute(group['sql']).fetchone()['result']
                finished=datetime.now(timezone.utc)
                actual_time=datetime.fromisoformat(part['as_of'].replace('Z','+00:00'))
                if actual_time!=as_of or part.get('snapshot_token')!=token:raise ValueError('Statistics groups differ in actual database snapshot/time')
                value=part.get('value')
                if not isinstance(value,dict):raise ValueError('Statistics group lacks complete result object')
                for key,item in value.items():
                    if key=='quality':
                        if not isinstance(item,dict) or set(item)&set(payload['quality']):raise ValueError('Statistics quality group overlap/shape invalid')
                        payload['quality'].update(item)
                    elif key in payload:raise ValueError('Statistics report group duplicated')
                    else:payload[key]=item
                completed.append({'name':stage,'sql_sha256':hashlib.sha256(group['sql'].encode('utf-8')).hexdigest(),
                    'as_of':as_of.isoformat(),'snapshot_token':token,'started_at':started.isoformat(),
                    'completed_at':finished.isoformat(),'elapsed_seconds':round(time.monotonic()-tick,6)})
            if time.monotonic()>deadline:raise TimeoutError('Complete statistics total budget exhausted')
        if len(completed)!=len(plan['groups']):raise ValueError('Incomplete statistics execution plan')
        payload['quality']['metadata_candidates']=payload['structure']['metadata_candidates']
        payload['statistics_computation']={'as_of':as_of.isoformat()}
        contract=overview_snapshot_contract()
        if not set(contract['structure_counts']).issubset(payload['structure']):raise ValueError('Complete structure statistics missing')
        needed=set(contract['quality_counts'])|set(contract['quality_arrays'])|set(contract['quality_objects'])
        if not needed.issubset(payload['quality']):raise ValueError('Complete quality statistics missing')
        computation={'execution_mode':plan['execution_mode'],'sql_fingerprint':fingerprint,'plan_fingerprint':fingerprint,
            'as_of':as_of.isoformat(),'completed_at':datetime.now(timezone.utc).isoformat(),
            'snapshot_token':token,'executed_groups':completed,'statement_timeout_ms':plan['statement_timeout_ms'],
            'total_budget_ms':plan['total_budget_ms']}
        return _overview_report(payload,computation,{'overview_grouped_plan':plan,
            'overview_single_statement_reference_only':True,'executed_single_statement':False})
    except Exception as exc:
        raise RuntimeError('Grouped statistics failed at '+stage+' after '+str(len(completed))+'/'+str(len(plan['groups']))+' complete groups: '+type(exc).__name__+': '+str(exc)) from exc

def _overview_report(payload,computation=None,sql_evidence=None):
    structure=payload['structure'];quality=payload['quality'];cohorts=payload['pilot_by_cohort']
    current_statuses=payload['current_by_status'];history_statuses=payload['historical_by_status'];quantities=payload['quantity_types']
    report={'observed_at':datetime.now(timezone.utc).isoformat(),'statistics_computation':{**payload['statistics_computation'],'completed_at':datetime.now(timezone.utc).isoformat(),'sql_fingerprint':overview_sql_fingerprint()},'structure':structure,'quality':quality,'pilot_by_cohort':cohorts,'current_by_status':current_statuses,'historical_by_status':history_statuses,'quantity_types':quantities,
      'definitions':{'unique_source_records':'按规范identity_key取当前最佳版本；混合文章、研究文档及其它公开来源，仅为来源记录总数，不是知识条目数量',
       'unique_research_articles':'ARTICLE或ARTICLE_LEAD 且 industry_relevant 的唯一来源文章，全文和元数据候选分别展示',
       'article_topic_links':'当前来源记录topics数组关联数；多标签允许一篇多条，不与文章数相加',
       'technology_route_records':'当前technology_routes数组条目数；非独立文章或已验证事实',
       'claim_records':'当前索引 research_observations逐项原文摘录；不同于按不可变正文复用的声明链，同段可对应多个字段/数字，不当成独立文章',
       'unindexed_body_claims':'当前完整正文观察按文章版本、段落、整句、原始数值及摘录类型查无对应有效声明链的实际条数；非两个不同分母相减',
       'reused_immutable_body_observations':'同identity、文章ID与版本、非空正文及文档SHA关联到旧分析revision原声明链的当前观察；不复制或改写核验',
       'quantitative_records':'带raw_value的原文数值摘录条目，非1069篇来源文章数；可能有重复语义和导航标题，未默认清洗为可靠指标',
       'body_supported_excerpts':'声明历史缓存完整且当前来源正文完整、非元数据候选的摘录；来源降级即退出全文支持统计，历史原值保留',
       'body_supported_knowledge':'当前有效完整正文及不可变引句定位匹配，且已排除标题、导航、示例、代码的研究摘录；仍未代表客观事实正确',
       'incomplete_body_candidate_excerpts':'原声明保留可检索，但历史缓存或当前来源不完整/仅元数据；不计入全文支持或已核事实统计',
       'metadata_candidates':'仅标题/摘要支持的唯一来源候选，禁止生成技术或市场事实',
       'missing_original_body_records':'没有原始正文版本支持（含仅元数据）；与缺少公开URL分开统计',
       'verified_quantitative':'字段/口径审阅后原始披露确认或独立交叉印证；两者分开，预测来源确认不计入此数',
       'primary_disclosure_quantitative':'核对到原始企业/机构自披露，只确认其确有披露，不代表外部审计真实性',
       'independently_corroborated_quantitative':'不同原始证据链且有明确独立性说明；重复转载不计入',
       'verified_technical_facts':'技术相关字段在原始披露或独立来源中的对应陈述获确认；非整篇文章全部核验',
       'conflicts':'不同时间/地域/定义预测并存不自动判冲突；需可比口径及真实相反证据'},
      'sql':{'overview_single_statement':OVERVIEW_SQL,'structure':STRUCTURE_SQL,'observations':OBSERVATION_SQL,'active_claims':CLAIM_CURRENT,'quality_statuses':CLAIM_CURRENT+'SELECT verification_status,count(*) FROM active_claims GROUP BY verification_status','latest_cases':CASE_CURRENT+'SELECT cohort,outcome,count(*) FROM latest_cases GROUP BY cohort,outcome'},
      'source_rows_modified':False,'whole_article_verified_implied':False}
    if computation is not None:report['statistics_computation']=computation
    if sql_evidence is not None:report['sql'].update(sql_evidence)
    return report


def _case_view(row,conn):
    item=dict(row)
    from wi_corpus_quality import quality_state
    item['quality']=quality_state('CLAIM',row['research_id'],conn)
    item['quality_status']=item['quality']['quality_status']
    item['external_evidence']=conn.execute('''SELECT e.*,s.url,s.title,s.publisher,COALESCE(e.evidence_source_role,s.source_type) AS source_type,s.source_type AS physical_source_type,s.fetched_at,s.method,s.http_status,s.access_status,s.tool_reference,s.raw_path,s.raw_sha256,s.text_sha256
      FROM rq_external_evidence e JOIN rq_sources s ON s.id=e.source_id WHERE e.case_id=%s ORDER BY e.id''',(row['id'],)).fetchall()
    for evidence in item['external_evidence']:
        evidence['quality']=quality_state('EXTERNAL_EVIDENCE',evidence['id'],conn)
        evidence['quality_status']=evidence['quality']['quality_status']
        evidence['source_quality']=quality_state('EXTERNAL_SOURCE',evidence['source_id'],conn)
    item['corrections']=conn.execute('SELECT * FROM rq_field_corrections WHERE case_id=%s',(row['id'],)).fetchall()
    title_corrections=conn.execute("SELECT DISTINCT ON(evidence_url) id,evidence_url,original_value,corrected_value,reason FROM rq_field_corrections WHERE field='external_source.title' ORDER BY evidence_url,created_at DESC,id DESC").fetchall()
    by_url={r['evidence_url']:r for r in title_corrections}
    for evidence in item['external_evidence']:
        correction=by_url.get(evidence['url'])
        if correction:
            value=correction['corrected_value']
            if isinstance(value,str):
                evidence['original_title']=evidence['title']
                evidence['title']=value
                evidence['title_correction']={'correction_id':correction['id'],'reason':correction['reason'],'historical_source_row_unchanged':True}
    item.pop('packet_case',None)
    item['database_write_result']={'case_id':row['id'],'import_id':row['import_id'],'persisted':True,'evidence_rows':len(item['external_evidence']),'correction_rows':len(item['corrections'])}
    from wi_source_attribution import attach_sources
    return attach_sources([item],conn)[0]

def cases(limit=80,offset=0,cohort='',outcome=''):
    if not 1<=limit<=200 or offset<0:raise ValueError('Invalid pagination')
    where=[];args=[]
    for col,val in [('cohort',cohort),('outcome',outcome)]:
        if val:where.append('c.'+col+'=%s');args.append(val)
    sql=' FROM rq_cases c JOIN rq_claims q ON q.research_id=c.research_id'+(' WHERE '+' AND '.join(where) if where else '')
    with db.connection() as conn:
        total=conn.execute('SELECT count(*) n'+sql,args).fetchone()['n']
        rows=conn.execute('SELECT c.*,q.observation_id,q.document_id,q.article_id,q.research_type,q.claim_text,q.original_evidence,q.evidence_location,q.source_url,q.claim_kind'+sql+' ORDER BY c.created_at DESC,c.id LIMIT %s OFFSET %s',(*args,limit,offset)).fetchall()
        items=[_case_view(row,conn) for row in rows]
    return {'items':items,'total':total,'limit':limit,'offset':offset}

def _claim_view(row,conn,include_evidence=True):
    item=dict(row)
    if 'original_cached_body_complete' not in item:
        # Also protect callers supplying a raw historical rq_claims row.
        current=conn.execute(CURRENT+'SELECT '+_claim_projection('current')+', current.id projected_current_document_id FROM rq_claims q JOIN research_documents d ON d.id=q.document_id LEFT JOIN current ON '+_IMMUTABLE_CLAIM_CURRENT_MATCH+' WHERE q.research_id=%s',(row['research_id'],)).fetchone()
        item['original_cached_body_complete']=bool(row.get('body_complete'))
        item['body_complete']=bool(current and current['body_complete'])
        item['projected_current_document_id']=current['projected_current_document_id'] if current else None
    item['body_support_status']='BODY_SUPPORTED' if item['body_complete'] else 'INCOMPLETE_BODY_CANDIDATE'
    from wi_corpus_quality import quality_state
    item['quality']=quality_state('CLAIM',row['research_id'],conn)
    item['quality_status']=item['quality']['quality_status']
    item['quantitative_quality']=quality_state('QUANTITY',row['research_id'],conn)
    item['quantitative']=conn.execute('SELECT * FROM cq_active_quantities WHERE research_id=%s',(row['research_id'],)).fetchone()
    item['topics']=conn.execute('SELECT topic_id,topic_label FROM rq_claim_topics WHERE research_id=%s',(row['research_id'],)).fetchall()
    if include_evidence:
        item['verifications']=[_case_view(r,conn) for r in conn.execute('SELECT * FROM rq_cases WHERE research_id=%s ORDER BY review_sequence DESC',(row['research_id'],)).fetchall()]
    from wi_source_attribution import attach_sources
    return attach_sources([item],conn)[0]

def claims(limit=50,offset=0,document_id='',topic='',cohort='',status='',verification_status='',research_type='',body_complete=None):
    if not 1<=limit<=200 or offset<0:raise ValueError('Invalid pagination')
    where=[];args=[];status=status or verification_status
    if document_id:
        where.append('(q.document_id=%s OR q.projected_current_document_id=%s)');args.extend([document_id,document_id])
    for col,val in [('verification_status',status),('research_type',research_type)]:
        if val:where.append('q.'+col+'=%s');args.append(val)
    if topic:where.append('EXISTS(SELECT 1 FROM rq_claim_topics t WHERE t.research_id=q.research_id AND (t.topic_label ILIKE %s OR t.topic_id=%s))');args+=['%'+topic+'%',topic]
    if cohort:where.append('EXISTS(SELECT 1 FROM rq_cases c WHERE c.research_id=q.research_id AND c.cohort=%s)');args.append(cohort)
    if body_complete is not None:where.append('q.body_complete=%s');args.append(bool(body_complete))
    sql=' FROM active_claims q'+(' WHERE '+' AND '.join(where) if where else '')
    with db.connection() as conn:
        total=conn.execute(CLAIM_CURRENT+'SELECT count(*) n'+sql,args).fetchone()['n']
        rows=conn.execute(CLAIM_CURRENT+'SELECT q.*'+sql+' ORDER BY (q.verified_at IS NOT NULL) DESC,q.priority,q.research_id LIMIT %s OFFSET %s',(*args,limit,offset)).fetchall()
        items=[_claim_view(row,conn) for row in rows]
    return {'items':items,'total':total,'limit':limit,'offset':offset,
      'metadata_candidates_have_no_claims':False,'new_metadata_candidates_have_no_claims':True,
      'body_complete_is_current_effective':True,'downgraded_candidates_preserved':True}

def claim_detail(research_id):
    with db.connection() as conn:
        row=conn.execute(CURRENT+'SELECT '+_claim_projection('current')+', current.id projected_current_document_id FROM rq_claims q JOIN research_documents d ON d.id=q.document_id LEFT JOIN current ON '+_IMMUTABLE_CLAIM_CURRENT_MATCH+' WHERE q.research_id=%s',(research_id,)).fetchone()
        if not row:raise LookupError('Research claim missing')
        return _claim_view(row,conn)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['build-chain','sync-backlog','refresh-eligibility','refresh-metrics','overview','import','cases']);parser.add_argument('--packet');parser.add_argument('--limit',type=int);parser.add_argument('--output');args=parser.parse_args()
    if args.command=='build-chain':result=build_chain(args.limit)
    elif args.command=='refresh-metrics':result=refresh_metric_bindings()
    elif args.command=='refresh-eligibility':result=refresh_eligibility()
    elif args.command=='sync-backlog':result=sync_backlog()
    elif args.command=='overview':result=overview()
    elif args.command=='cases':result=cases()
    else:
        if not args.packet:raise ValueError('--packet required')
        result=import_packet(args.packet)
    text=json.dumps(result,ensure_ascii=False,default=str,indent=2)
    if args.output:
        path=Path(args.output)
        if path.exists():raise ValueError('Output already exists; choose new evidence path')
        path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text,encoding='utf-8')
    if args.output:print(json.dumps({'output':str(path.resolve()),**{k:v for k,v in result.items() if k not in ('changes','items','sql','definitions')}},ensure_ascii=False,default=str))
    else:print(text)
if __name__=='__main__':main()

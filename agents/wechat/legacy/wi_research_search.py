"""Reusable equal-track public query planning; this module never searches or spends quota."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
import re

VERSION = 'dual-track-research-search-1.0'
BJ = timezone(timedelta(hours=8))
STARTUP_TOPICS = ('AI Agent','RSI','自进化模型','自动化科研','AI for Science','大模型','推理模型','多模态',
    '具身智能','机器人','AI芯片','GPU','AI编译器','推理优化','AI Coding','金融AI','医疗AI','企业级AI应用','开源模型 Benchmark')
INDUSTRY_TOPICS = {
    'foundation_models': ('大语言模型','多模态与推理模型','世界模型','后训练与强化学习','模型压缩与合成数据','模型评估'),
    'agents_self_improvement': ('AI Agent','Multi-Agent','Agent Harness','RSI模型自进化','自动化科研','工具调用与记忆','智能体验证器奖励模型'),
    'compute_infrastructure': ('GPU与国产AI芯片','AI编译器与算子优化','推理优化','训练与推理基础设施','AI数据中心液冷电源','Token成本与模型部署'),
    'embodied_robotics': ('具身智能与VLA','机器人基础模型','机器人数据与仿真训练','灵巧手运动控制传感器','机器人供应链'),
    'ai_for_science': ('AI for Science','AI制药与蛋白质设计','材料发现与自动化实验室','科学智能体与物理仿真'),
    'vertical_ai': ('金融AI与医疗AI','教育AI与法律AI','工业AI与企业级Agent','AI SaaS与AI营销客服设计','AI Coding'),
    'industry_economics': ('AI市场规模','AI产业链与Token经济','模型API定价与收入模式','AI企业ARR毛利率与采购','AI商业化竞争格局'),
    'investment_research': ('AI行业投资逻辑','AI技术壁垒与价值分配','AI企业估值与投资风险','AI一级市场融资趋势'),
}
RESEARCH_DIMENSIONS = {
    'technology_progress': '研究进展 技术解读',
    'technology_comparison': '技术路线 技术比较',
    'industry_chain': '行业研究 产业链',
    'market_commercialization': '市场规模 商业化 商业模式',
    'competition': '竞争格局 企业比较',
    'investment_risk': '投资逻辑 估值 风险',
    'policy_environment': '政策 监管 产业环境',
    'papers_benchmarks': '研究论文 Benchmark 开源成果',
}
TOPIC_FAMILIES = {
    'RSI模型自进化': ('数据自生成与合成数据','模型参数更新','验证器与奖励模型','Harness自改进','自动化科研'),
    'AI算力': ('GPU与AI芯片','推理优化','算力与Token成本','AI电源与数据中心'),
}
FAMILY_ALIASES = {'RSI':'RSI模型自进化','自进化模型':'RSI模型自进化','模型自进化':'RSI模型自进化',
    '算力':'AI算力','GPU':'AI算力','AI芯片':'AI算力','推理优化':'AI算力'}


def related_topics(topic):
    """Search associations only, never evidence that papers agree or claims are true."""
    name=FAMILY_ALIASES.get(topic,topic)
    if name in TOPIC_FAMILIES:
        return list(dict.fromkeys((name,)+TOPIC_FAMILIES[name]))
    for parent,children in TOPIC_FAMILIES.items():
        if topic in children:return list(dict.fromkeys((parent,)+children))
    return [topic]


def _term(value):
    if not isinstance(value,str) or not value.strip() or '\x00' in value:
        raise ValueError('Search terms must be nonempty public text without NUL')
    if len(value)>300:raise ValueError('Search term too long')
    return ' '.join(value.replace('"','').split())


def _time(value):
    if isinstance(value,str):value=datetime.fromisoformat(value.replace('Z','+00:00'))
    if not isinstance(value,datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('Search windows require timezone-aware timestamps')
    return value


def build_query(*,topic,track,start,end,dimension=None,source=None,strict_wechat=False):
    """Return query text only. Date operators are hints, never publication evidence."""
    start,end=_time(start),_time(end)
    if start>=end:raise ValueError('Search start must precede end')
    topic=_term(topic)
    if track=='startup':terms='"'+topic+'" 融资 创业 人工智能'
    elif track=='industry':
        if not dimension:raise ValueError('Industry search requires a research dimension')
        words=RESEARCH_DIMENSIONS.get(dimension,dimension)
        terms='"'+topic+'" '+_term(words)
    else:raise ValueError('Unknown research track')
    if source:terms='"'+_term(source)+'" '+terms
    local_end=end.astimezone(BJ)
    exclusive_end=local_end.date()+timedelta(days=bool(local_end.hour or local_end.minute or local_end.second or local_end.microsecond))
    terms+=' after:'+start.astimezone(BJ).date().isoformat()+' before:'+exclusive_end.isoformat()
    if strict_wechat:terms+=' site:mp.weixin.qq.com/s'
    return terms


def balanced_topic_specs(startup_topics=STARTUP_TOPICS,config=None):
    """Plan equal unique topic×dimension slots while retaining legacy startup topics.

    Config supports industry_topics {domain:[topics]}, research_dimensions [codes],
    extra_startup_topics, and deterministic rotation. Invalid underspecified configs
    fail instead of manufacturing duplicate work to make equal-track counts.
    """
    config=dict(config or {})
    startups=list(dict.fromkeys(_term(t) for t in tuple(startup_topics)+tuple(config.get('extra_startup_topics') or ())))
    if not startups:raise ValueError('At least one startup topic is required')
    catalog=config.get('industry_topics') or INDUSTRY_TOPICS
    if not isinstance(catalog,dict) or not catalog:raise ValueError('Industry topic catalog must be an object')
    for domain,topics in catalog.items():
        if domain not in INDUSTRY_TOPICS or not isinstance(topics,(list,tuple)) or not topics:
            raise ValueError('Unknown industry domain or empty topics')
    dimensions=list(dict.fromkeys(config.get('research_dimensions') or RESEARCH_DIMENSIONS))
    if not dimensions or any(d not in RESEARCH_DIMENSIONS for d in dimensions):raise ValueError('Unknown research dimension')
    rotation=config.get('rotation',0)
    if not isinstance(rotation,int) or rotation<0:raise ValueError('Rotation must be a nonnegative integer')
    domains=list(catalog);queues={}
    for di,domain in enumerate(domains):
        topics=list(dict.fromkeys(_term(t) for t in catalog[domain]))
        pairs=[(ti,mi) for ti in range(len(topics)) for mi in range(len(dimensions))]
        pairs.sort(key=lambda x:((x[1]-x[0]-di-rotation)%len(dimensions),x[0]))
        queues[domain]=[{'track':'industry','domain':domain,'topic':topics[ti],
            'dimension':dimensions[mi],'article_types':[dimensions[mi]],'strategy_version':VERSION,
            'publication_date_from_query':False,'actual_search_executed':False} for ti,mi in pairs]
    industries=[];seen=set();offset=0
    while len(industries)<len(startups) and any(queues.values()):
        domain=domains[(offset+rotation)%len(domains)];offset+=1
        if not queues[domain]:continue
        candidate=queues[domain].pop(0);key=(candidate['topic'],candidate['dimension'])
        if key in seen:continue
        industries.append(candidate);seen.add(key)
    if len(industries)!=len(startups):raise ValueError('Not enough unique industry topic×dimension combinations for equal tracks')
    result=[]
    for topic,industry in zip(startups,industries):
        result.append({'track':'startup','domain':None,'topic':topic,'dimension':None,
            'article_types':['company_financing'],'strategy_version':VERSION,
            'publication_date_from_query':False,'actual_search_executed':False})
        result.append(industry)
    return result


def build_balanced_queries(start,end,*,source=None,startup_topics=STARTUP_TOPICS,config=None):
    return [{**spec,'query':build_query(topic=spec['topic'],track=spec['track'],start=start,end=end,
                dimension=spec['dimension'],source=source)} for spec in balanced_topic_specs(startup_topics,config)]


def classify_research_material(url, *, declared_type=None):
    """Classify resource format from publication URLs, never from an arbitrary flag.

    Journal news and ordinary deep industry articles remain article candidates.
    PDF format alone proves a document link, not that its claims are reliable.
    """
    from urllib.parse import urlsplit, parse_qs
    try:
        u=urlsplit(url);host=(u.hostname or '').lower();path=u.path
    except ValueError:return None
    if u.scheme not in ('http','https') or not host or u.username or u.password:return None
    domain=lambda name:host==name or host.endswith('.'+name)
    kind=None;rule=None
    if domain('arxiv.org') and re.match(r'^/(?:abs|html|pdf)/(?:\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+/\d{7}(?:v\d+)?)(?:\.pdf)?/?$',path,re.I):
        kind,rule='RESEARCH_PAPER','arxiv_explicit_paper_identifier'
    elif domain('openreview.net') and path in ('/forum','/pdf') and parse_qs(u.query).get('id'):
        kind,rule='RESEARCH_PAPER','openreview_paper_identifier'
    elif (domain('nature.com') and re.match(r'^/articles/(?:s\d{5}-|nature\d)',path)):
        kind,rule='RESEARCH_PAPER','nature_journal_paper_id_excluding_d_news'
    elif domain('science.org') and re.search(r'^/doi/(?:abs/|full/|pdf/|epdf/)?10\.',path):
        kind,rule='RESEARCH_PAPER','science_doi_publication'
    elif host=='doi.org' and re.match(r'^/10\.\d{4,}/',path):
        kind,rule='RESEARCH_PAPER','doi_identifier'
    elif domain('aclanthology.org') and re.match(r'^/\d{4}\.[\w-]+/',path):
        kind,rule='RESEARCH_PAPER','acl_anthology_paper_identifier'
    elif domain('proceedings.neurips.cc') and '/paper' in path:
        kind,rule='RESEARCH_PAPER','neurips_proceedings_paper'
    elif (domain('proceedings.mlr.press') or domain('jmlr.org')) and re.search(r'/(?:papers/)?v\d+/[^/]+\.(?:html|pdf)$',path):
        kind,rule='RESEARCH_PAPER','jmlr_proceedings_paper'
    elif re.match(r'^/index\.php/[^/]+/article/(?:view|download)/',path):
        kind,rule='RESEARCH_PAPER','ojs_journal_publication_download_or_view_path'
    elif host=='jcst.ict.ac.cn' and re.match(r'^/(?:cn|en)/article/(?:id|doi)/',path):
        kind,rule='RESEARCH_PAPER','jcst_journal_publication_identifier'
    elif host=='academ.us' and re.match(r'^/article/\d{4}\.\d{4,5}/?$',path):
        kind,rule='RESEARCH_PAPER','arxiv_identifier_reader_not_original_source_verified'
    elif host=='aipaper.jasonlin.tech' and re.search(r'^/p/[^/]*\d{4}\.\d{4,5}/?$',path):
        kind,rule='RESEARCH_PAPER','paper_identifier_reader_not_original_source_verified'
    elif host in ('www.canyam.com','canyam.com') and re.match(r'^/(?:en/)?article/.+/\d+/?$',path):
        kind,rule='RESEARCH_PAPER','paper_abstract_reader_not_original_source_verified'
    elif domain('pubmed.ncbi.nlm.nih.gov') and re.fullmatch(r'/\d+/?',path):
        kind,rule='RESEARCH_PAPER','pubmed_paper_identifier'
    elif domain('pmc.ncbi.nlm.nih.gov') and re.match(r'^/articles/PMC\d+',path):
        kind,rule='RESEARCH_PAPER','pmc_paper_identifier'
    elif (domain('biorxiv.org') or domain('medrxiv.org')) and re.match(r'^/content/10\.',path):
        kind,rule='RESEARCH_PAPER','preprint_doi_publication'
    elif (domain('link.springer.com') and path.startswith('/article/10.')) or (domain('sciencedirect.com') and re.match(r'^/science/article/(?:abs/)?pii/',path)):
        kind,rule='RESEARCH_PAPER','journal_publication_identifier'
    elif domain('ieeexplore.ieee.org') and re.match(r'^/document/\d+',path):
        kind,rule='RESEARCH_PAPER','ieee_document_identifier'
    elif domain('papers.ssrn.com') and path=='/sol3/papers.cfm' and parse_qs(u.query).get('abstract_id'):
        kind,rule='RESEARCH_PAPER','ssrn_paper_identifier'
    elif (domain('hai.stanford.edu') and ('ai-index' in path or 'ai_index' in path.lower())):
        kind,rule='REPORT','stanford_ai_index_report_path'
    elif host in ('stateof.ai','www.stateof.ai') and (path in ('','/') or re.search(r'(?:20\d{2}|report).*\.pdf$',path,re.I)):
        kind,rule='REPORT','state_of_ai_official_report'
    elif (domain('imf.org') and re.match(r'^/en/(?:Publications|publications)/',path)) or (domain('worldbank.org') and re.match(r'^/en/publication/',path)):
        kind,rule='REPORT','institutional_publication_path'
    elif path.lower().endswith('.pdf') and re.search(r'(?:^|[/_-])(?:reports?|whitepapers?|annual|ai[_-]?index)(?:[/_.-]|$)',path,re.I):
        kind,rule='REPORT','explicit_report_document_path'
    elif (host in ('swebench.com','www.swebench.com') and path in ('','/','/index.html')) or (host in ('lmarena.ai','arena.ai') and path.startswith('/leaderboard')) or (domain('artificialanalysis.ai') and path.startswith('/evaluations/')):
        kind,rule='BENCHMARK','official_benchmark_resource_path'
    elif path.lower().endswith('.pdf'):
        kind,rule='GENERIC_DOCUMENT','pdf_document_format_only'
    if not kind:return None
    declared=str(declared_type or '').upper()
    evidence={'method':'publication_url_structure','rule':rule,'url':url,
        'independent_content_verification':False,'declared_type_accepted_as_proof':False,
        'original_publication_identity_verified':False,'classifier_version':'research-material-url-1.1'}
    if declared:evidence['declared_type_hint']=declared
    return {'record_type':'DOCUMENT_LINK','research_material_type':kind,'original_source_url':url,
        'research_material_evidence':evidence,
        'research_body_candidate':kind in ('RESEARCH_PAPER','REPORT','BENCHMARK') or
            (kind=='GENERIC_DOCUMENT' and declared in ('RESEARCH_PAPER','REPORT','BENCHMARK'))}

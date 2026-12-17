"""Deterministic, evidence-bound AI industry classification and extraction.

No network, models, database, entity creation, or truth-verification side effects.
Known generated DOM regions may be matched against hash-verified local response archives.
Rules find reported observations; a quoted figure is never a verified figure.
"""
from __future__ import annotations
import hashlib
import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit
from wi_citation_quality_v11 import CITATION_RULE_VERSION, classify_citation

VERSION = 'industry-evidence-rules-1.5'
ARTICLE_TYPES = {
    'company_financing': '企业与融资情报',
    'technology_progress': '前沿技术进展',
    'technology_comparison': '技术路线与方法比较',
    'industry_chain': '行业研究与产业链分析',
    'market_commercialization': '市场规模与商业化研究',
    'competition': '竞争格局与企业比较',
    'investment_risk': '投资逻辑、估值与风险',
    'policy_environment': '政策、监管与产业环境',
    'papers_benchmarks': '研究论文、Benchmark与开源成果',
}
DOMAINS = {
    'foundation_models': 'AI基础模型与模型技术',
    'agents_self_improvement': 'AI Agent与模型自进化',
    'compute_infrastructure': 'AI算力与基础设施',
    'embodied_robotics': '具身智能与机器人',
    'ai_for_science': 'AI for Science',
    'vertical_ai': '垂直AI应用',
    'industry_economics': 'AI产业经济与商业模式',
    'investment_research': 'AI投资研究',
}
TYPE_PATTERNS = {
    'company_financing': r'融资|种子轮|天使轮|创始团队|创始人|商业合作|公司.{0,15}(?:收入|客户|增长)|funding|financing|series [a-f]|seed round|founder|startup|commercial partnership',
    'technology_progress': r'技术进展|技术突破|新架构|新方法|模型架构|训练方法|后训练|强化学习|推理模型|技术瓶颈|研究进展|新模型|technical advance|new architecture|post.training|reinforcement learning|training method|reasoning model',
    'technology_comparison': r'技术路线|方法比较|技术比较|架构比较|优势|局限|瓶颈|相比|对比|versus|\bvs\.?\b|comparison|compare|trade.off|limitation|bottleneck|techni(?:cal|que) approach',
    'industry_chain': r'行业研究|产业链|供应链|上游|中游|下游|产业研究|行业趋势|产业发展|产业结构|行业分析|行业报告|专题报告|年度报告|industry (?:analysis|report|research|trend)|supply chain|value chain|annual report',
    'market_commercialization': r'市场规模|市场空间|商业化|商业模式|成本结构|定价|毛利率|企业采购|收入模式|商业落地|市场增长|\bARR\b|market siz|market forecast|business model|commercialization|monetiz|unit economics|gross margin|pricing|procurement|revenue model',
    'competition': r'竞争格局|竞争优势|企业比较|市场份额|行业集中|竞争者|competitiv|market share|market leader|competitive landscape|company comparison',
    'investment_risk': r'投资逻辑|投资机会|投资风险|投资分析|估值分析|估值方法|估值逻辑|估值风险|估值比较|估值模型|价值分配|投资壁垒|行业投资|一级市场趋势|investment thesis|investment risk|investment opportunit|valuation (?:analysis|method|risk|comparison|model)|venture capital trend|value capture',
    'policy_environment': r'政策|监管|法规|合规|出口管制|产业环境|government|regulat|policy|export control|legislation|compliance',
    'papers_benchmarks': r'论文|基准测试|评测|开源|研究成果|\bbenchmark\b|arxiv|research paper|open.source|evaluation suite|leaderboard',
}
DOMAIN_PATTERNS = {
    'foundation_models': r'大语言模型|大模型|多模态|推理模型|世界模型|基础模型|模型架构|后训练|强化学习|合成数据|模型压缩|模型评估|模型训练|\bLLM\b|language model|multimodal|reasoning model|world model|foundation model|post.training|reinforcement learning|synthetic data|model compression',
    'agents_self_improvement': r'智能体|自进化|递归自我改进|自我改进|自动化科研|工具调用|奖励模型|验证器|记忆机制|智能体训练|\bRSI\b|\bagents?\b|multi.agent|agent harness|self.improv|self.evol|AI coding|tool call|reward model|verifier|agent benchmark',
    'compute_infrastructure': r'\bGPU\b|\bCUDA\b|\bTPU\b|AI芯片|AI编译器|算力|算子优化|推理加速|推理优化|推理基础设施|训练基础设施|AI数据中心|AI电源|液冷|模型部署|token成本|inference optimiz|AI chip|AI compiler|AI infrastructure|AI data cent|token cost|inference infra|training infra|liquid cooling',
    'embodied_robotics': r'具身智能|机器人|人形机器人|机器人基础模型|机器人数据|灵巧手|运动控制|机器人供应链|\bVLA\b|embodied|humanoid|robotic|vision.language.action|robot foundation|dexterous hand|robot simulation',
    'ai_for_science': r'AI\s*for\s*Science|AI制药|AI药物|蛋白质设计|材料发现|自动化实验室|科学智能体|科学基础模型|科研自动化|自动化科研|AI drug|protein design|AI material|autonomous lab|scientific agent|scientific foundation|automated science|AI.physics simulation',
    'vertical_ai': r'金融AI|医疗AI|教育AI|法律AI|工业AI|企业级AI|AI\s*SaaS|AI营销|AI客服|AI设计|AI\s*Coding|企业级Agent|medical AI|healthcare AI|financial AI|legal AI|industrial AI|enterprise AI|AI SaaS|AI marketing|AI customer|AI coding|AI education',
    'industry_economics': r'市场规模|产业链|商业模式|Token经济|模型API定价|收入模式|毛利率|算力成本|商业化|企业AI采购|\bARR\b|token econom|API pricing|unit economics|market siz|business model|gross margin|compute cost|commercialization|enterprise.*procurement',
    'investment_research': r'AI投资|投资逻辑|技术壁垒|价值分配|竞争格局|市场空间|企业估值|投资风险|一级市场|融资趋势|investment thesis|technical moat|value capture|competitive landscape|valuation|investment risk|venture capital trend',
}
TOPIC_PATTERNS = {
    'RSI模型自进化': r'\bRSI\b|递归自我改进|模型自进化|自进化模型|self.improv|self.evol',
    '数据自生成与合成数据': r'数据自生成|合成数据|synthetic data|self.generat.{0,12}data',
    '模型参数更新': r'模型参数更新|参数更新|parameter update|weight update',
    '验证器与奖励模型': r'验证器|奖励模型|verifier|reward model',
    'Harness自改进': r'harness.{0,20}(?:改进|自改|improv)|(?:self.improv|自改进).{0,20}harness',
    '自动化科研': r'自动化科研|科研自动化|自动化实验室|automated science|autonomous lab|AI for Science',
    'Agent工具调用与记忆': r'工具调用|记忆机制|tool call|agent memory',
    'Agent Benchmark': r'agent benchmark|智能体评测|智能体基准',
    'AI算力': DOMAIN_PATTERNS['compute_infrastructure'],
    'GPU与AI芯片': r'\bGPU\b|\bCUDA\b|AI芯片|AI chip',
    '推理优化': r'推理优化|推理加速|inference optimiz|inference accelerat',
    '算力与Token成本': r'算力成本|token成本|token cost|compute cost',
    'AI电源与数据中心': r'AI电源|AI数据中心|液冷|AI data cent|liquid cooling',
    '世界模型': r'世界模型|world model',
    '机器人数据与仿真': r'机器人数据|仿真训练|robot.{0,12}data|robot.{0,12}simulation',
    'AI Coding': r'AI coding|AI编程|代码智能体|coding agent',
}
FIELD_PATTERNS = {
    'core_question': r'核心问题|研究问题|本文(?:研究|探讨|分析)|如何|为什么|what (?:is|are)|how (?:can|do|does|to)|research question',
    'main_conclusion': r'研究(?:表明|发现)|我们(?:认为|发现)|本文(?:认为|得出)|主要结论|核心观点|综上|总体来看|we (?:find|conclude|argue)|our (?:findings|conclusion)|the study (?:finds|shows)|in conclusion',
    'technology_route': r'技术路线|技术路径|模型架构|架构设计|技术方案|technical approach|architecture|technology route|design choice',
    'implementation': r'实现方式|实现机制|实现方法|训练方法|训练流程|采用|通过.{0,60}(?:实现|优化|训练|生成)|implement|training method|training pipeline|by using',
    'advantages': r'技术优势|优势|优点|提升|降低|优势在于|advantage|benefit|improv|reduc',
    'limitations': r'局限|瓶颈|不足|限制|挑战|尚未|limitations?|bottleneck|drawback|challenge|fails? to',
    'supply_chain': r'产业链|供应链|上游|中游|下游|supply chain|value chain|upstream|downstream',
    'market_size': r'市场规模|市场空间|market siz|total addressable market|\bTAM\b',
    'growth_forecast': r'增长预测|增速|复合增长|年均增长|增长率|预计.{0,60}增长|CAGR|growth rate|project.{0,30}grow|forecast.{0,40}grow',
    'price_cost': r'成本|定价|价格|毛利率|cost|pricing|price|gross margin',
    'business_model': r'商业模式|收入模式|收费模式|商业化|商业落地|商业落地|business model|revenue model|monetiz|commercialization|subscription|按量付费',
    'competition': TYPE_PATTERNS['competition'],
    'technical_barrier': r'技术壁垒|数据壁垒|护城河|进入壁垒|technical moat|data moat|barrier to entry|technical barrier',
    'investment_opportunity': r'投资机会|投资逻辑|投资价值|investment opportunit|investment thesis|investment case',
    'investment_risk': r'投资风险|估值风险|商业化风险|风险因素|investment risk|valuation risk|risk factor|commercialization risk',
    'papers': r'论文|arxiv|research paper|published.{0,25}(?:Nature|Science|NeurIPS|ICLR|ICML)',
    'benchmarks': r'基准测试|基准评测|评测结果|benchmark|leaderboard|\b(?:MMLU|SWE.bench|GPQA|HumanEval|AIME)\b',
    'chart_sources': r'图\s*\d|表\s*\d|图表|数据来源|figure\s*\d|table\s*\d|source:',
}
FIELDS = tuple(FIELD_PATTERNS) + ('quantitative_data', 'company_cases')
AI_BASE = re.compile(r'人工智能|大模型|智能体|具身智能|(?<![A-Za-z0-9_])(?:AI|AGI|LLM|ML)(?![A-Za-z0-9_])', re.I)
NAV_TITLE = re.compile(r'^(?:关于我们|联系我们|加入我们|公司简介|投资组合|产品目录|隐私政策|用户协议|登录|首页|关于|contact(?: us)?|about(?: us)?|careers?|privacy(?: policy)?|terms(?: of use)?|login|sign in|home|portfolio)\s*$', re.I)
NAV_URL = re.compile(r'/(?:about(?:-us)?|contact(?:-us)?|careers?|privacy|terms|login|signin|portfolio|products|solutions|pricing)/?$', re.I)
# Context anchors are deliberately narrower than topic labels. A travel agent,
# RSI trading indicator, refrigerator cooling or market model is not AI evidence.
AI_TECH_ANCHORS = re.compile(
    r'多模态模型|推理模型|世界模型|基础模型|大语言模型|神经网络|机器学习|深度学习|'
    r'模型自进化|自进化模型|递归自我改进|奖励模型|后训练|合成数据|推理优化|推理加速|'
    r'AI芯片|AI编译器|AI数据中心|AI电源|自动化科研|科研自动化|科学智能体|'
    r'\b(?:SWE.bench|MMLU|GPQA|HumanEval|AlphaFold|ProteinMPNN|VLA)\b|'
    r'language model|multimodal model|reasoning model|world model|foundation model|'
    r'multi.agent|agent harness|coding agent|agent benchmark|tool.calling agent|'
    r'reward model|neural network|deep learning|machine learning|post.training|'
    r'self.improving model|self.evolving model|synthetic data|inference optimiz|inference accelerat|'
    r'AI chip|AI compiler|AI data cent|automated science|scientific agent', re.I)
ROBOT_TECH_CONTEXT = re.compile(r'技术|研究|产业|数据|仿真|控制|传感|算法|学习|训练|商业化|供应链|灵巧手|模型|architecture|control|sensor|simulation|training|learning|supply chain|commercial|robotic research|technical', re.I)
GPU_TECH_CONTEXT = re.compile(r'训练|推理|神经|深度学习|机器学习|数据中心|算力集群|张量|inference|neural|deep learning|machine learning|training|tensor|data cent|compute cluster', re.I)
ENTERTAINMENT_TITLE = re.compile(r'影评|电影|动画剧情|动漫剧情|影片|movie review|film review|movie trailer|cinema|box office', re.I)


def _has_ai_context(text):
    if AI_BASE.search(text) or AI_TECH_ANCHORS.search(text):
        return True
    if re.search(r'机器人|robotic|humanoid', text, re.I) and ROBOT_TECH_CONTEXT.search(text):
        return True
    if re.search(r'\b(?:GPU|TPU|CUDA)\b|液冷|算力', text, re.I) and GPU_TECH_CONTEXT.search(text):
        return True
    return False


FORECAST = re.compile(r'预计|预测|预期|有望|将达到|到20\d{2}年|展望|forecast|project(?:ed|ion|s)?|expect(?:ed|s)?|predict|estimated.{0,20}(?:20\d{2}|by )', re.I)
VIEWPOINT = re.compile(r'认为|我们|本文|观点|判断|建议|应当|应该|可能|we (?:believe|argue|think|suggest)|in our view|may |might |should ', re.I)
URL_RE = re.compile(r'https?://[^\s<>\[\]"\u3001\u3002\uff0c\uff1b]+')
# ASCII boundaries prevent INT4/BF16 and the "us" prefix of "using"
# from becoming quantitative observations; observed source text stays immutable.
# Keep numeric signs and prohibit matches starting inside dates, model names,
# exponents or signed literals. Range separators belong to two real numbers.
_CURRENCY = r'(?:US\$|USD|RMB|CNY|[¥￥$€])'
_SIGN = r'[+\-−]'
QUANTITY = re.compile(
    r'(?<![A-Za-z0-9_./+\-−])'
    rf'(?:{_CURRENCY}\s*(?:{_SIGN}\s*)?|{_SIGN}\s*(?:{_CURRENCY}\s*)?)?'
    r'\d[\d,]*(?:\.\d+)?(?:\s*万\s*\d[\d,]*(?:\.\d+)?(?=\s*亿))?(?:\s*[-–~至]\s*\d+(?:\.\d+)?)?\s*'
    r'(?P<unit>(?:万亿美元|万亿元|亿美元|亿元|万美元|万元|美元|人民币|港元|欧元|万亿|'
    r'亿参数|万参数|毫秒|微秒|千瓦时|个客户|家企业|家客户|名用户|倍|％|%|亿|万|元)'
    r'|(?:percentage points|tokens? per second|B parameters|M parameters|'
    r'trillion|billion|million|percent|tokens?/s|TFLOPS|PFLOPS|FLOPS|'
    r'GB/s|TB/s|GBps|TBps|kWh|MWh|MW|GW|GB|TB|ms|μs|us)(?![A-Za-z0-9_]))', re.I)



def _sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def _raw_paragraphs(document):
    result = []
    for i, p in enumerate(document.get('paragraphs') or [], 1):
        if isinstance(p, str):
            p = {'text': p}
        if isinstance(p, dict) and str(p.get('text') or '').strip():
            result.append({'id': str(p.get('id') or 'p' + str(i)), 'text': str(p['text']), 'kind': p.get('kind', 'p')})
    if not result and document.get('markdown'):
        result = [{'id': 'markdown-' + str(i), 'text': t, 'kind': 'p'} for i, t in enumerate(re.split(r'\n\s*\n', str(document['markdown'])), 1) if t.strip()]
    return result


PARAGRAPH_SCOPE_VERSION = 'source-footer-and-generated-boundary-2'
RESPONSE_ARCHIVE_ROOT = Path(__file__).resolve().parent/'runtime/public-responses'


@lru_cache(maxsize=64)
def _archived_generated_text(path, modified_ns, size, expected_hash, encoding):
    # Stat participates in cache identity; the bytes must still match the receipt.
    from bs4 import BeautifulSoup
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_hash:
        return ()
    soup = BeautifulSoup(raw.decode(encoding, errors='strict'), 'html.parser')
    return tuple(re.sub(r'\s+', ' ', node.get_text(' ', strip=True)).strip()
                 for node in soup.select('div#ai-summary') if node.get_text(strip=True))


def _generated_region_scope(document, host):
    if host not in ('www.huxiu.com', 'huxiu.com'):
        return (), None
    meta = document.get('metadata') or {}
    expected = str(meta.get('response_sha256') or '')
    if not re.fullmatch(r'[a-f0-9]{64}', expected):
        return (), None
    try:
        path = Path(str(meta.get('public_response_path') or '')).resolve()
        if not path.is_relative_to(RESPONSE_ARCHIVE_ROOT.resolve()) or not path.is_file():
            return (), None
        stat = path.stat()
        if stat.st_size > 4_000_000:
            return (), None
        texts = _archived_generated_text(str(path), stat.st_mtime_ns, stat.st_size,
                                        expected, str(meta.get('response_encoding') or 'utf-8'))
        return texts, {'selector': 'div#ai-summary', 'response_sha256': expected,
                       'method': 'HASH_VERIFIED_LOCAL_HTML_EXACT_TEXT', 'network_requests': 0}
    except (OSError, UnicodeError, LookupError, ValueError):
        return (), None


def _paragraph_scope(document):
    """Exclude known site chrome; keep every admitted quote/id byte-identical.

    A marker must occupy a paragraph on its own (or an explicit site footer
    prefix), and its host must match. Ordinary article discussion of an archive,
    recommendations or copyright must not truncate unrelated research.
    """
    original = _raw_paragraphs(document)
    try:
        host = (urlsplit(str(document.get('url') or document.get('source_url') or '')).hostname or '').lower()
    except ValueError:
        host = ''
    boundary = None
    for i, p in enumerate(original):
        text = re.sub(r'^#{1,6}\s*', '', p['text'].strip())
        marker = None
        if host in ('finance.sina.com.cn', 'finance.sina.cn') and text == '海量资讯、精准解读，尽在新浪财经APP':
            marker = 'SINA_FINANCE_APP_FOOTER'
        elif (host == 'pedaily.cn' or host.endswith('.pedaily.cn')) and text in ('Copyright 版权与免责声明', 'Read Next 推荐阅读'):
            marker = 'PEDAILY_COPYRIGHT_OR_RECOMMENDATIONS'
        elif (host == 'infodocket.com' or host.endswith('.infodocket.com')) and text.startswith('Filed under:'):
            marker = 'INFODOCKET_POST_METADATA_AND_ARCHIVES'
        if marker:
            boundary = {'paragraph_id': p['id'], 'marker': marker, 'marker_text': p['text'], 'index': i}
            break
    kept = original if boundary is None else original[:boundary['index']]
    excluded = [] if boundary is None else original[boundary['index']:]
    generated_texts, generated_proof = _generated_region_scope(document, host)
    generated = [p for p in kept if re.sub(r'\s+', ' ', p['text']).strip() in generated_texts]
    generated_ids = {p['id'] for p in generated}
    kept = [p for p in kept if p['id'] not in generated_ids]
    excluded.extend(generated)
    return kept, {'version': PARAGRAPH_SCOPE_VERSION,
        'original_paragraph_count': len(original), 'admitted_paragraph_count': len(kept),
        'excluded_paragraph_ids': [p['id'] for p in excluded],
        'boundary': boundary, 'generated_region_proof': generated_proof,
        'generated_region_paragraph_ids': sorted(generated_ids), 'original_document_mutated': False}


def _paragraphs(document):
    return _paragraph_scope(document)[0]


def _sentences(text):
    # Do not split decimal values or currency thousands separators.
    for part in re.split(r'(?<=[。！？!?])|\n|(?<=[.])\s+(?=[A-Z])', text):
        part = part.strip()
        if part:
            yield part


def _urls(text):
    result = []
    for m in URL_RE.finditer(text):
        value = m.group().rstrip(').,;:，。；）')
        try:
            u = urlsplit(value)
            if u.scheme in ('https', 'http') and u.hostname and not u.username and not u.password:
                result.append(value)
        except ValueError:
            pass
    return list(dict.fromkeys(result))


def _kind(quote):
    if FORECAST.search(quote):
        return 'FORECAST'
    return 'AUTHOR_VIEWPOINT' if VIEWPOINT.search(quote) else 'REPORTED_FACT'


def _matched(pattern, parts, limit=6):
    rx = re.compile(pattern, re.I)
    return [{'paragraph_id': p['id'], 'quote': p['text'], 'matched_text': rx.search(p['text']).group()} for p in parts if rx.search(p['text'])][:limit]


def _metric_role(sentence, start, end):
    patterns = {
        'VALUATION': r'估值|valuation|valued at|post.money|pre.money',
        'FUNDING': r'融资|募集|funding|financing|raised|raises|round',
        'MARKET_SIZE': r'市场规模|市场空间|market siz|addressable market|\bTAM\b',
        'REVENUE': r'收入|营收|\bARR\b|revenue|sales',
        'COST_OR_PRICE': r'成本|定价|价格|cost|price|pricing',
        'PERFORMANCE': r'性能|准确率|精度|吞吐|延迟|推理|得分|提升|accuracy|latency|throughput|score|benchmark',
        'GROWTH': r'增长|增速|CAGR|growth|grow',
    }
    candidates = []
    for role, rx in patterns.items():
        for m in re.finditer(rx, sentence, re.I):
            distance = max(start - m.end(), m.start() - end, 0)
            candidates.append((distance, role))
    if not candidates:
        return 'UNSPECIFIED_REPORTED_QUANTITY'
    candidates.sort()
    near = [role for distance, role in candidates if distance == candidates[0][0]]
    return near[0] if len(set(near)) == 1 else 'AMBIGUOUS_REPORTED_QUANTITY'


def literal_year_mentions(text):
    """Reported year mentions; a measurement period still requires review."""
    found=[]
    for match in re.finditer(r'(?<![\dA-Za-z])(20\d{2})(?!\d)',str(text)):
        suffix=str(text)[match.end():];prefix=str(text)[max(0,match.start()-12):match.start()]
        if re.match(r'\s*(?:亿|万|千|元|美元|欧元|英镑|港元|日元|瑞士法郎|人|户|家|次|台|片|个|倍|[%％]|USD|CNY|RMB|EUR|GBP|HKD|JPY|CHF|TOPS|FLOPS|tokens?|GB|TB|PB)(?![A-Za-z])',suffix,re.I):continue
        if re.search(r'(?:US\$|HK\$|[$€£¥￥]|(?<![A-Za-z])(?:USD|CNY|RMB|EUR|GBP|HKD|JPY|CHF))\s*$',prefix,re.I):continue
        year=int(match[1])
        if year not in found:found.append(year)
    return found


def analyze_research(document: dict, *, metadata_only: bool = False) -> dict:
    """Classify candidate relevance and extract only literal article observations.

    Missing fields mean NOT_EXTRACTED, never that the article did not discuss it.
    A source URL is an unresolved citation candidate, not independent verification.
    """
    document = dict(document or {})
    metadata = document.get('metadata') or {}
    title = str(document.get('title') or '')
    url = str(document.get('url') or document.get('source_url') or '')
    paragraphs, extraction_scope = _paragraph_scope(document)
    blocked = document.get('analysis_allowed') is False or document.get('integrity_status') in {'TITLE_ONLY', 'ACCESS_RESTRICTED', 'PARSE_FAILED'}
    metadata_only = bool(metadata_only or blocked or not paragraphs)
    source = {k: document.get(k) for k in ('title', 'url', 'publisher', 'author', 'published_at', 'source_kind', 'integrity_status', 'acquisition_method', 'content_hash')}
    source.update(url=url, document_sha256=_sha(document), article_id=document.get('article_id') or document.get('id'), article_version=document.get('article_version') or document.get('version'), body_available=not metadata_only)
    snippet = str(document.get('snippet') or metadata.get('search_snippet') or document.get('description') or document.get('summary') or '')
    parts = [{'id': '_title', 'text': title}]
    if metadata_only:
        if snippet:
            parts.append({'id': '_snippet', 'text': snippet})
    else:
        parts.extend(paragraphs)
    all_text = '\n'.join(p['text'] for p in parts)
    navigation = bool(NAV_TITLE.fullmatch(title.strip()))
    try:
        navigation = navigation or bool(NAV_URL.search(urlsplit(url).path))
    except ValueError:
        pass
    entertainment = bool(ENTERTAINMENT_TITLE.search(title) and not ROBOT_TECH_CONTEXT.search(title))
    ai_context = _has_ai_context(all_text) and not entertainment
    domains = []
    topics = []
    article_types = []
    if ai_context and not navigation:
        for code, rx in DOMAIN_PATTERNS.items():
            evidence = _matched(rx, parts)
            if evidence:
                domains.append({'code': code, 'label': DOMAINS[code], 'evidence': evidence, 'provisional': metadata_only})
        for code, rx in TYPE_PATTERNS.items():
            evidence = _matched(rx, parts)
            if evidence:
                article_types.append({'code': code, 'label': ARTICLE_TYPES[code], 'evidence': evidence, 'provisional': metadata_only})
        for label, rx in TOPIC_PATTERNS.items():
            evidence = _matched(rx, parts)
            if evidence:
                topics.append({'topic': label, 'label': label, 'evidence': evidence, 'provisional': metadata_only})
    fields = {f: {'state': 'NOT_ANALYZED_METADATA_ONLY' if metadata_only else 'NOT_EXTRACTED', 'observations': []} for f in FIELDS}
    observations = []
    observed_ids = set()
    quantities = []
    quantity_ids = set()
    company_cases = []
    company_case_ids = set()
    identity = source['document_sha256']

    def emit(field, paragraph, quote, **extra):
        assert quote in paragraph['text']
        years = literal_year_mentions(quote)
        observation = {
            'id': _sha([VERSION, identity, field, paragraph['id'], quote, extra]),
            'field': field, 'quote': quote, 'paragraph_id': paragraph['id'],
            'assertion_kind': _kind(quote), 'verification_status': 'UNVERIFIED',
            'independently_verified': False, 'data_years': years,
            'data_year': years[0] if len(years) == 1 else None,
            'unit': None, 'scope': [], 'source_urls': _urls(quote),
            'article_url': url, 'document_sha256': identity, 'method': VERSION,
            **extra,
        }
        if observation['id'] not in observed_ids:
            observed_ids.add(observation['id'])
            observations.append(observation)
            fields[field]['observations'].append(observation)
            fields[field]['state'] = 'REPORTED_EVIDENCE_FOUND'
        return observation

    if not metadata_only and ai_context and not navigation:
        explicit_names = metadata.get('company_names') or document.get('company_names') or []
        explicit_names = [x for x in explicit_names if isinstance(x, str) and len(x.strip()) >= 2]
        for paragraph in paragraphs:
            for quote in _sentences(paragraph['text']):
                for field, pattern in FIELD_PATTERNS.items():
                    if re.search(pattern, quote, re.I):
                        emit(field, paragraph, quote)
                for match in QUANTITY.finditer(quote):
                    raw_value = match.group().strip()
                    unit = match.group('unit')
                    quantity = emit('quantitative_data', paragraph, quote,
                        raw_value=raw_value, unit=unit, metric_role=_metric_role(quote, match.start(), match.end()),
                        scope=[quote], statistical_scope_status='REPORTED_SCOPE_NOT_NORMALIZED',
                        reliability_status='UNVERIFIED_REPORTED_NUMBER')
                    if quantity['id'] not in quantity_ids:
                        quantity_ids.add(quantity['id'])
                        quantities.append(quantity)
                names = [n for n in explicit_names if n in quote]
                for match in re.finditer(r'([A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){0,3}\s+(?:Inc\.?|Ltd\.?|Corporation|Corp\.))', quote):
                    names.append(match.group(1))
                for name in dict.fromkeys(names):
                    observation = emit('company_cases', paragraph, quote, company_name=name,
                        entity_status='EXPLICIT_NAME_CANDIDATE_NOT_IDENTITY_VERIFIED')
                    if observation['id'] not in company_case_ids:
                        company_case_ids.add(observation['id'])
                        company_cases.append(observation)
    citations = []
    citation_link_reviews = []
    citation_seen = set()
    def add_citation(candidate):
        decision = classify_citation(candidate, document_url=url)
        reviewed = {**candidate, **decision}
        citation_link_reviews.append(reviewed)
        if decision['quality_status'] != 'REMOVED':
            citations.append(reviewed)
    if not metadata_only:
        for paragraph in paragraphs:
            for candidate in _urls(paragraph['text']):
                if candidate not in citation_seen:
                    add_citation({'url': candidate, 'paragraph_id': paragraph['id'], 'quote': paragraph['text'],
                        'verification_status': 'UNVERIFIED', 'relation': 'ARTICLE_REFERENCE_CANDIDATE',
                        'independent_access_performed': False, 'supports_claim_verified': False})
                    citation_seen.add(candidate)
        for item in document.get('links') or []:
            if not isinstance(item, dict):
                continue
            candidate = item.get('url') or item.get('href') or ''
            if candidate not in citation_seen and _urls(str(candidate)) == [candidate]:
                add_citation({'url': candidate, 'paragraph_id': None, 'quote': None, 'anchor_text': item.get('text') or '',
                    'verification_status': 'UNVERIFIED', 'relation': 'UNLOCATED_ARTICLE_LINK_CANDIDATE',
                    'independent_access_performed': False, 'supports_claim_verified': False})
                citation_seen.add(candidate)
    body_fields = {key for key, value in fields.items() if value['observations'] and key not in ('quantitative_data', 'company_cases', 'chart_sources')}
    industry_codes = {v['code'] for v in article_types} - {'company_financing'}
    startup_evidence = next((v['evidence'] for v in article_types if v['code'] == 'company_financing'), [])
    industry_evidence = [e for v in article_types if v['code'] != 'company_financing' for e in v['evidence']][:12]
    mode = 'METADATA_CANDIDATE' if metadata_only else 'BODY_RULE_EVIDENCE'
    tracks = {
        'startup': {'status': 'CANDIDATE' if startup_evidence and metadata_only else 'RELATED' if startup_evidence else 'PENDING',
            'related': bool(startup_evidence), 'score': min(100, len(startup_evidence) * 20), 'basis': mode, 'evidence': startup_evidence},
        'industry': {'status': 'CANDIDATE' if industry_evidence and metadata_only else 'RELATED' if industry_evidence else 'PENDING',
            'related': bool(industry_evidence), 'score': min(100, len(industry_codes) * 15 + len(body_fields) * 5), 'basis': mode,
            'evidence': industry_evidence, 'company_or_funding_required': False},
    }
    for track in tracks.values():
        track['relevant'] = track['related']
        track['relevance'] = track['status']
    return {
        'version': VERSION, 'metadata_only': metadata_only, 'source': source,
        'paragraph_extraction_scope': extraction_scope,
        'classification_status': 'NAVIGATION_NOT_RESEARCH' if navigation else 'ENTERTAINMENT_NOT_RESEARCH' if entertainment else 'RULE_CANDIDATE' if article_types else 'NEEDS_REVIEW',
        'ai_context_found': ai_context, 'article_types': article_types, 'domains': domains,
        'topics': topics, 'technology_routes': fields['technology_route']['observations'],
        'tracks': tracks, 'fields': fields, 'observations': observations,
        'quantitative_observations': quantities, 'citation_candidates': citations,
        'citation_rule_version': CITATION_RULE_VERSION, 'citation_link_reviews': citation_link_reviews,
        'citation_quality_counts': dict(Counter(item['quality_status'] for item in citation_link_reviews)),
        'company_cases': company_cases, 'companies': list(dict.fromkeys(o['company_name'] for o in company_cases)),
        'data_years': sorted({year for o in observations for year in o['data_years']}),
        'reliable_quantitative_data': False, 'key_facts_verified': False,
        'verification_status': 'NOT_INDEPENDENTLY_VERIFIED',
        'quality_assessment': {'method': 'transparent_rule_evidence_features_not_research_quality_verification',
            'metadata_candidate_only': metadata_only, 'body_evidence_field_count': len(body_fields),
            'quantitative_observation_count': len(quantities), 'unresolved_reference_count': len(citations),
            'high_value_candidate': bool(not metadata_only and len(body_fields) >= 3 and len(all_text) >= 350),
            'independent_verification_performed': False},
        'needs_review': not article_types or metadata_only,
        'limitations': ['规则命中是可追溯候选，不代表研究结论正确、原创或独立核验通过。',
            '未抽取字段不等于原文未讨论；不同文章和统计口径并列保留。',
            '数值不自动换算、不将估值当融资、不将出处链接当支持关系核验。'],
    }

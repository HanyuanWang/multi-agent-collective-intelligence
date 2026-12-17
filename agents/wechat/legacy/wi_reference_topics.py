"""Editable research vocabulary. Expansions are retrieval hints, never factual claims."""
from __future__ import annotations
import re

VERSION='reference-topics-3'
from wi_reference_query import contains,query_hints
def _topic(code,name,aliases,english,subtopics,related=(),negative=()):
    return {'topic_id':code,'topic_name':name,'aliases':list(aliases),'english_terms':list(english),'subtopics':list(subtopics),'related_topics':list(related),'negative_terms':list(negative)}

# Cross-language retrieval equivalents supplement legacy persisted dictionaries;
# these are search hints only and never normalize evidence or factual values.
RETRIEVAL_SYNONYMS={'ai_for_science':['world model of biology','biological world model',
    'protein design','materials discovery','AI-driven drug discovery']}

DEFAULT_TOPICS=[
 _topic('rsi','RSI递归自我改进',['RSI','递归自我改进','自进化模型','模型自进化'],['Recursive Self-Improvement','Self-Evolving Agents','Self-Evolving Models','Self-Improvement','Meta-Improvement'],['Harness','Verifier','验证器','Harness自进化','自动化科研','参数更新','合成数据'],['ai_agents','ai_for_science'],['相对强弱指标','Relative Strength Index','超买超卖']),
 _topic('embodied_ai','具身智能',['具身智能','机器人','VLA','人形机器人'],['Embodied AI','Robot Foundation Model','Robot Learning','Imitation Learning'],['机器人数据','仿真训练','世界模型','数据壁垒','运动控制','灵巧手','机器人供应链']),
 _topic('ai_for_science','AI for Science',['AI for Science','AI4Science','科学智能体','AI制药','科研自动化'],['Scientific Discovery','Scientific Agents','Autonomous Laboratory','AI for Biology','AI for Materials','AI for Chemistry'],['蛋白质设计','材料发现','自动化实验室','物理仿真','产业化','生物模型']),
 _topic('ai_compute','AI算力',['AI算力','AI芯片','GPU','推理优化','AI编译器','算力基础设施'],['AI Chips','Inference Optimization','AI Compiler','AI Data Center','Power Infrastructure'],['算力成本','推理加速','AI电源','液冷','算力集群','Token成本']),
 _topic('ai_agents','AI Agent',['AI Agent','智能体','Multi-Agent','企业级Agent','AI Coding'],['Agent Harness','Tool Use','Agent Benchmark','Multi-Agent'],['工具调用','记忆机制','验证器','智能体训练','自动化科研','商业模式']),
 _topic('foundation_models','基础模型',['大模型','多模态','推理模型','基础模型','世界模型'],['Foundation Model','Reasoning Model','Post-Training','Reinforcement Learning'],['模型训练','模型压缩','后训练','强化学习','合成数据','模型评估']),
 _topic('ai_venture','AI企业与融资',['融资','初创企业','创投','创业公司','投资机构'],['Venture Capital','Seed Funding','Series A','Financing'],['创始团队','种子轮','天使轮','Pre-A','商业化','收入增长','融资金额']),
 _topic('ai_economics','AI产业经济与投资研究',['产业链','市场规模','竞争格局','投资逻辑','商业化'],['Token Economics','Market Size','Commercialization','ARR'],['技术壁垒','商业模式','估值','投资风险','毛利率','市场空间']),
]

def list_topics(conn=None):
    if conn is None:
        import wi_db as db
        with db.connection() as connection:return list_topics(connection)
    return conn.execute('SELECT topic_id,topic_name,aliases,english_terms,subtopics,related_topics,negative_terms,updated_at FROM research_topics ORDER BY topic_id').fetchall()

def _contains(text,term):
    return contains(text,term)

def resolve_topics(query,requested_topics=None,catalog=None,entity_catalog=()):
    catalog=DEFAULT_TOPICS if catalog is None else catalog
    requested_topics=requested_topics or []
    if isinstance(requested_topics,str):requested_topics=[requested_topics]
    query=str(query or '').strip(); resolved=[];notes=[]
    explicit=set(str(x).casefold() for x in requested_topics)
    financial=bool(re.search(r'相对强弱|Relative Strength Index|超买|超卖|股票技术指标|股价指标',query,re.I))
    ai_rsi=bool(re.search(r'递归|自我改进|自进化|harness|verifier|recursive self|self.evolving',query,re.I))
    for row in catalog:
        names=[row['topic_id'],row['topic_name']]+list(row.get('aliases') or [])+list(row.get('english_terms') or [])
        selected=any(str(n).casefold() in explicit for n in names)
        matched=any(_contains(query,n) for n in names[1:])
        if row['topic_id']=='rsi' and financial and not ai_rsi:
            notes.append('RSI在该输入中表示金融相对强弱指标；未扩展为递归自我改进。')
            continue
        if selected or matched:
            copied=dict(row)
            copied['english_terms']=list(dict.fromkeys(list(row.get('english_terms') or [])+RETRIEVAL_SYNONYMS.get(row['topic_id'],[])))
            resolved.append(copied)
    recognized={str(n).casefold() for r in resolved for n in [r['topic_id'],r['topic_name']]+list(r.get('aliases') or [])}
    for name in explicit-recognized:notes.append('主题未按已配置词典识别：'+name)
    terms=[]
    for row in resolved:
        terms.extend(list(row.get('aliases') or [])+list(row.get('english_terms') or [])+list(row.get('subtopics') or []))
    # Preserve discriminating query words before broad dictionary expansions.
    hints=query_hints(query,entity_catalog)
    generic={str(n).casefold() for row in catalog for n in
        [row['topic_name']]+list(row.get('aliases') or [])+list(row.get('english_terms') or [])+list(row.get('subtopics') or [])}
    generic.update(('ai','for','science','research','研究','融资','情况','近两年','技术','行业'))
    hints['precision_terms']=list(dict.fromkeys(hints['entity_terms']+[t for t in hints['literal_terms'] if t.casefold() not in generic]))
    terms=list(dict.fromkeys(hints['query_terms']+terms))[:48]
    if not terms and query:terms=[query]
    return {'resolved_topics':[{'topic_id':r['topic_id'],'topic_name':r['topic_name'],'subtopics':r.get('subtopics',[]),'anchor_terms':list(r.get('aliases') or [])+list(r.get('english_terms') or [])+[x for x in r.get('subtopics',[]) if x not in ('商业模式','商业化','产业化','产业化进展','投资风险','收入增长','融资金额')]} for r in resolved],
            'terms':terms,'query_hints':hints,'negative_terms':list(dict.fromkeys(n for r in resolved for n in r.get('negative_terms',[]))),
            'coverage_notes':notes,'llm_calls':0,'llm_tokens':0,'dictionary_version':VERSION,
            'interpretation':'Recursive Self-Improvement' if any(r['topic_id']=='rsi' for r in resolved) else None}

"""Conservative business-evidence screening; company names never enter scoring."""
from datetime import date

SECTOR_RULES = {
 '具身智能': ('具身智能','视觉语言动作','embodied intelligence','vla模型'),
 'AI for Science': ('ai for science','ai制药','ai药物','人工智能药物','材料发现','科学智能'),
 'AI Agent与自进化': ('自主智能体','ai agent','模型自进化','自进化智能体'),
 'AI基础模型': ('基础模型','大语言模型','通用大模型','foundation model'),
 'AI芯片与基础设施': ('ai芯片','人工智能芯片','推理芯片','ai算力','训练芯片'),
 'AI开发工具': ('ai编程','代码生成','ai开发工具','ai coding','coding agent'),
 '企业级AI应用': ('企业级ai','企业智能体','企业知识库','智能办公'),
 '垂直行业AI': ('医疗ai','金融ai','智能诊断','工业视觉检测'),
 '其他AI技术': ('人工智能技术','机器学习技术'),
}

def classify_business(evidence_fields):
    usable=[e for k,e in evidence_fields.items() if k in ('core_product','core_technology','main_business')
            and isinstance(e,dict) and e.get('source_url') and e.get('quote')]
    text=' '.join(str(e['quote']) for e in usable).lower()
    matches={sector:[term for term in terms if term in text] for sector,terms in SECTOR_RULES.items()}
    matches={sector:terms for sector,terms in matches.items() if terms}
    # Generic AI does not override a specific business. Multiple specific
    # sectors remain pending; do not manufacture a primary business priority.
    if len(matches)>1:matches.pop('其他AI技术',None)
    primary=next(iter(matches)) if len(matches)==1 else None
    return {'primary_sector':primary,'technology_tags':sorted({t for v in matches.values() for t in v}),
            'classification_status':'EVIDENCE_BACKED' if primary else 'PRIMARY_SECTOR_PENDING',
            'ai_relevance':'evidence_candidate' if matches else 'unknown',
            'matched_rules':matches,'rule_version':'event-business-v1'}

def screen_event(event, profile, query, *, max_age_years=10):
    value=event.get(query.date_basis)
    if not value:return {'eligible':False,'reason':'DATE_PENDING'}
    day=date.fromisoformat(str(value)[:10])
    if not query.date_start<=day<=query.date_end:return {'eligible':False,'reason':'OUTSIDE_WINDOW'}
    round_name=event.get('financing_round')
    extended=round_name in ('B轮','战略融资')
    if round_name not in query.rounds and not (query.include_extended and extended):
        return {'eligible':False,'reason':'ROUND_PENDING' if not round_name else 'ROUND_OUTSIDE_SCOPE'}
    fields=profile.get('fields',{})
    if profile.get('country_verified')!='CN':return {'eligible':False,'reason':'REGION_PENDING'}
    founded=fields.get('founded_on')
    if not founded:return {'eligible':False,'reason':'FOUNDING_DATE_PENDING'}
    founded=date.fromisoformat(str(founded)[:10])
    years=query.date_end.year-founded.year-((query.date_end.month,query.date_end.day)<(founded.month,founded.day))
    if years<0 or years>max_age_years:return {'eligible':False,'reason':'AGE_OUTSIDE_SCOPE'}
    if profile.get('classification_status')!='EVIDENCE_BACKED':
        return {'eligible':False,'reason':'PRIMARY_SECTOR_PENDING'}
    return {'eligible':True,'round_scope':'extended' if extended else 'early'}

"""Literal-context entity and money assessments, never external verification.

No network calls, fuzzy entity merges or knowledge-derived company identities
occur here. A cleaned name is a proposal for the verification layer only.
"""
from __future__ import annotations
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation

VERSION='literal-entity-assessment-2.1'
ENTITY_TYPES={'Company','Investor','Person','Product','ResearchLab','Media','University','Other'}
FUNCTION_WORDS=set('the a an and of to for by with from this that these those there here is are was were it its our we they their then than in on at as if or but'.split())
GENERIC_TERMS={'公司','企业','团队','数据','身体','训练','自动化','智能体','人形机器人','多模态','价值工程','商务拓展','客户上下文','系统上下文','提示词缓存','新云厂商','双轨赋能战略','空间时空组学及AI虚拟细胞','年折旧','吉瓦','范例参考','首席财务官','人工智能','AI','AGI','SaaS','B2B公司的'}
MEDIA_NAMES={'极客公园','红杉汇','36氪','界面新闻','财联社','投中网','创业邦','投资界','机器之心','量子位','晚点LatePost','APPSO'}
CLAUSE_MARKERS=re.compile(r'正是在|不到.{0,6}月前|即便在|就能以|他特意|我接触过|摸索出|很容易误以为|基于测试时|这种背景|这同样是|这位|这个|那位|每位|并质疑|在第\d+届|第\d+届|说要让|拟收购其|决定了一位|其电源使用效率|宇树正在|它似乎|成功让|^(?:如果说|以及|这是|转任|下放|时任|找到|正来自)|董事长兼$|^(?:电动重卡企业|美国第二大网约车平台)')
EN_TOKEN=r'[A-Z][A-Za-z0-9&\-]*(?:\.[A-Za-z0-9&\-]+)*'
EN_NAME=EN_TOKEN+r'(?:\s+(?:'+EN_TOKEN+r'|of|the)){0,4}'
CN_NAME=r'[\u4e00-\u9fffA-Za-z0-9·&.\-]{2,35}'


def _contexts(contexts):
    if isinstance(contexts,str):return [contexts]
    result=[]
    for item in contexts or ():
        if isinstance(item,str):result.append(item)
        elif isinstance(item,dict):
            value=item.get('quote') or item.get('text') or item.get('context') or ''
            if value:result.append(str(value))
    return result


def extract_context_entities(contexts):
    """Propose only names literally linked to explicit roles in supplied text."""
    result=[]
    patterns=(
        (r'(?:创立|创办|联合创办)的?\s*(?P<n>'+EN_NAME+r')(?=发布|推出|是|，|。|[（(])','Company','company_owner'),
        (r'(?:co-founder|founder|CEO|CTO)\s+of\s+(?P<n>'+EN_NAME+r')(?=[.,，。;；]|\s+(?:is|has|was|and)\b|$)','Company','corporate_entity'),
        (r'(?<![A-Za-z])(?P<n>'+EN_NAME+r')\s+(?:(?:has|have|just)\s+)*(?:raised|raises|secured|closed)\b','Company','funding_recipient'),
        (r'(?:融资|资金)的\s*(?P<n>'+CN_NAME+r')\s*(?=[。；;！!]|$)','Company','funding_recipient'),
        (r'(?:公司|企业|创业公司|初创公司)[“「](?P<n>[^”」\n]{2,40})[”」]','Company','reported_company'),
    )
    for text in _contexts(contexts):
        for pattern,kind,role in patterns:
            for match in re.finditer(pattern,text,re.I if role=='corporate_entity' else 0):
                name=match['n'].strip()
                if name.casefold() in FUNCTION_WORDS or name in GENERIC_TERMS:continue
                if len(name)>60 or re.search(r'融资|完成|是前|创始人|首款模型',name):continue
                result.append({'name':name,'entity_type':kind,'role':role,'evidence':match[0],
                               'identity_verified':False,'source':'literal_role_context'})
    return list({(x['name'],x['entity_type'],x['role']):x for x in result}.values())


def assess_entity(raw_name, contexts=()):
    raw=str(raw_name or '')
    name=re.sub(r'\s+',' ',raw.strip(' \t\r\n“”「」《》,，:：'))
    texts=_contexts(contexts);combined='\n'.join(texts)
    proposals=extract_context_entities(texts)
    result={'raw_name':raw,'raw_mentions':[raw],'normalized_name':name or None,'standard_name':name or None,
        'chinese_name':name if re.search(r'[\u4e00-\u9fff]',name) else None,
        'english_name':name if re.fullmatch(r'[A-Za-z0-9&.\- ]+',name or '') else None,
        'verified_aliases':[],'reported_aliases':[],'entity_type':'Company','role':'candidate_company',
        'status':'CANDIDATE','reason':'名称仅为原文候选，须外部身份核验','reasons':[],
        'confidence':0.35,'identity_verified':False,'review_status':'PENDING',
        'context_entity_proposals':proposals,'assessment_version':VERSION,'auto_merge_allowed':False}
    def finish(kind,status,reason,confidence=0.9,normalized=None,role=None):
        result.update(entity_type=kind,status=status,reason=reason,confidence=confidence)
        result['reasons'].append(reason)
        if normalized is not None:result.update(normalized_name=normalized,standard_name=normalized)
        if role:result['role']=role
        if status=='INVALID_CANDIDATE':result.update(normalized_name=None,standard_name=None)
        result['normalization_proposal']=result['normalized_name'] if result['normalized_name']!=raw else None
        return result
    if not name or name.casefold() in FUNCTION_WORDS:
        return finish('Other','INVALID_CANDIDATE','普通功能词或空值，不是可唯一识别的企业提及',role='non_entity')
    if re.match(r'^(?:已累计|累计|总计|合计|在经历|将重心|把重心)', name):
        return finish('Other','INVALID_CANDIDATE','累计表述或过程从句，不能作为企业名称',role='contaminated_span')
    if len(name)>60 or CLAUSE_MARKERS.search(name) or re.search(r'是前[A-Za-z]|的想法源于|及联合$|作为传奇|有限公司的',name):
        return finish('Other','INVALID_CANDIDATE','候选包含时间、完整语句或关系从句；保留上下文字面实体建议，不猜测归并',role='contaminated_span')
    if name in GENERIC_TERMS or re.fullmatch(r'(?:过去|不到|超过)?\d+(?:年|月|天)|\d+年(?:\d+月)?',name):
        return finish('Other','NEEDS_REVIEW','普通概念或时间单位，现有上下文不足以确认唯一企业；未知不等于虚假',0.45,role='generic_or_ambiguous')
    if re.match(r'^(?:知名|领先|热门|著名|头部)?\s*(?:AI|人工智能)?\s*(?:代码编辑器|编程编辑器|编辑器|编程工具|代码助手|编程助手|聊天工具|搜索工具)\s*[^\s]{2,}', name, re.I):
        return finish('Product','ROLE_MISMATCH','候选包含产品类别和修饰语；即使新闻用其代指融资主体，也不能直接当作公司法定身份',0.9,role='product_description')
    # A corporate recipient can itself sell investment technology. Event role
    # overrides a capital-like name only when a real closed round is explicit.
    escaped=re.escape(name)
    named=escaped+r'(?:[（(][^）)\n]{1,60}[）)])?'
    recipient=any(re.search(named+r'\s*(?:近日|日前|近期|宣布|已|已经|还|又|刚刚|has|just|announced|that|it|has\s+raised|\s)*(?:完成|获得|获投|raised|raises|secured|closed)[^。；;\n]{0,90}(?:融资|轮|funding|Series|seed)',t,re.I) for t in texts)
    recipient=recipient or any(p['name']==name and p['role']=='funding_recipient' for p in proposals)
    fund_scope=any(re.search(escaped+r'[^。；;\n]{0,40}(?:基金募集|新基金|基金募资|fund\s+(?:closed|raising))',t,re.I) for t in texts)
    if recipient and not fund_scope:
        return finish('Company','CANDIDATE','原文将其明确作为已披露融资轮次的融资主体；企业身份仍须外证',0.78,role='funding_recipient')
    person=re.search(r'(?:合伙人|在读博士生|博士生|首席财务官|董事长兼)([\u4e00-\u9fff·]{2,5})$',name)
    if person:
        return finish('Person','ROLE_MISMATCH','原候选包含机构或职务及人物姓名，不能作为融资企业',0.9,person[1],'person')
    person_context=any(re.search(r'(?:创始人|CEO|CTO|合伙人|教授|博士生)\s*'+escaped+r'(?=[，,。；;\s]|$)',t,re.I) for t in texts)
    company_context=any(re.search(named+r'\s*(?:的)?(?:联合创始人|创始人|CEO|CTO|董事长|首席执行官|首席技术官|公司|成立|研发|发布|推出)',t,re.I) for t in texts)
    if person_context and not company_context:
        return finish('Person','ROLE_MISMATCH','原文将该名称置于人物职务之后，并非企业主体',0.85,role='person')
    if name in MEDIA_NAMES or re.search(r'新闻|报社|电视台|媒体$',name):
        return finish('Media','ROLE_MISMATCH','原文候选属于媒体/发布账号；未见其作为此融资事件主体的证据',0.8,role='publisher')
    if re.search(r'大学|学院|University|College',name,re.I):
        return finish('University','ROLE_MISMATCH','大学/院校与公司实体分型，不能直接作为初创融资主体',0.85,role='institution')
    investor_role=any(re.search(escaped+r'\s*(?:联合领投|领投|跟投|参投|参与投资|投资了)'
        r'|由[^。；;\n]{0,80}'+escaped+r'[^。；;\n]{0,80}(?:联合领投|领投|跟投|参投|参与投资|独家投资)'
        r'|investors?[,\s]+(?:include|including)\s+'+escaped,t,re.I) for t in texts)
    if investor_role or fund_scope or re.search(r'资本|创投|基金|Ventures?|Capital|Partners',name,re.I):
        return finish('Investor','ROLE_MISMATCH','该事件上下文为投资方或基金管理方；不将投资方自动当融资主体',0.8,role='fund_manager' if fund_scope else 'investor')
    if re.search(r'实验室|研究院|研究所|Research\s+Lab|Laboratory',name,re.I) and not company_context:
        return finish('ResearchLab','NEEDS_REVIEW','实验室/研究机构候选，需外部证据区分公司主体',0.65,role='research_institution')
    if any(re.search(escaped+r'[^。；;\n]{0,80}(?:首款模型|产品|模型名称|开源模型)',t,re.I) and re.search(escaped+r'\s*是',t,re.I) for t in texts) and not company_context:
        return finish('Product','ROLE_MISMATCH','原文把该名称描述为模型或产品，不能直接作为公司身份',0.8,role='product')
    if re.search(r'(?:的|联合|兼|新)$',name):
        clean=re.sub(r'(?:的|联合|兼|新)$','',name)
        if clean and clean not in GENERIC_TERMS:
            return finish('Company','NORMALIZATION_PROPOSED','提及包含关系或职务后缀；清洗仅作字面建议，尚未核实或归并',0.55,clean,'candidate_company')
    if re.search(r'[，,。；;！？!?：:]|\b(?:is|was|has|have|will)\b',name):
        return finish('Other','INVALID_CANDIDATE','名称含语句分隔或谓语，保留原始记录等待上下文纠正',role='contaminated_span')
    if company_context or any(p['name']==name for p in proposals):
        return finish('Company','CANDIDATE','存在明确企业角色字面上下文，但不等于外部企业身份已核实',0.65,role='corporate_entity')
    return finish('Company','NEEDS_REVIEW','名称形式可能是企业，但上下文缺少唯一身份标识；不据相似度自动合并',0.35)


def _chinese_number(value):
    digits={'零':0,'〇':0,'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}
    small={'十':10,'百':100,'千':1000};total=section=number=0
    for char in value:
        if char in digits:number=digits[char]
        elif char in small:section+=(number or 1)*small[char];number=0
        elif char in ('万','亿'):
            section+=number;number=0
            if char=='万':section=(section or 1)*10000;total+=section;section=0
            else:total=(total+section or 1)*100000000;section=0
        else:raise ValueError('not a Chinese number')
    return Decimal(total+section+number)


def normalize_money(text):
    raw=str(text or '').strip()
    result={'original':raw,'amount_base':None,'currency':None,'scale':None,'qualifier':None,
            'precision':'unknown','lower_bound':None,'upper_bound':None,'issues':[]}
    if not raw:return result
    for pattern,code in ((r'美元|美金|US\$|USD|US dollars','USD'),(r'人民币|RMB|CNY|元人民币','CNY'),
                         (r'港元|港币|HKD','HKD'),(r'欧元|EUR','EUR'),(r'英镑|GBP','GBP'),(r'日元|JPY','JPY')):
        if re.search(pattern,raw,re.I):result['currency']=code;break
    if '$' in raw and result['currency'] is None:result['issues'].append('ambiguous_dollar_symbol')
    qualifier=re.search(r'超过|不低于|至少|不到|近|约|超|逾|余|多|more than|over|about|approximately',raw,re.I)
    result['qualifier']=qualifier[0] if qualifier else None
    scale_match=re.search(r'billion|million|(?<=\d)\s*[MB]\b|亿|千万|百万|十万|万',raw,re.I)
    scale_text=scale_match[0].strip() if scale_match else ''
    scales={'billion':1000000000,'million':1000000,'b':1000000000,'m':1000000,'亿':100000000,'千万':10000000,'百万':1000000,'十万':100000,'万':10000}
    scale=Decimal(scales.get(scale_text.casefold(),1));result['scale']=str(scale)
    if re.search(r'数|several|hundreds|millions|billions',raw,re.I):
        result['precision']='vague';result['issues'].append('non_exact_disclosure');return result
    number=re.search(r'\d[\d,]*(?:\.\d+)?',raw)
    number_end=number.end() if number else 0
    try:
        if number:
            coefficient=Decimal(number[0].replace(',',''))
            if re.search(r'[-—至~]\s*\d',raw[number_end:]):
                result['precision']='range';result['issues'].append('amount_range_preserved_not_collapsed');return result
        else:
            prefix=raw[:scale_match.start()] if scale_match else raw
            cn=re.search(r'[零〇一二两三四五六七八九十百千]+$',prefix)
            # Near-one-unit idioms (近亿元) stay approximate, while a bare
            # denomination or 亿元级 does not disclose a numeric coefficient.
            if scale_match and (re.search(r'级', raw) or (not cn and not qualifier)):
                result['precision']='vague' if '级' in raw else 'unknown'
                result['issues'].append('missing_numeric_coefficient')
                return result
            coefficient=_chinese_number(cn[0]) if cn else Decimal(1) if scale_match and qualifier else None
        if coefficient is None:return result
        amount=coefficient*scale
        result['amount_base']=format(amount,'f').rstrip('0').rstrip('.') if '.' in format(amount,'f') else format(amount,'f')
        result['precision']='approximate' if qualifier else 'exact_reported'
        if not qualifier:result['lower_bound']=result['upper_bound']=result['amount_base']
        elif qualifier[0] in ('超过','不低于','至少','超','逾','more than','over'):result['lower_bound']=result['amount_base']
        elif qualifier[0] in ('不到','近'):result['upper_bound']=result['amount_base']
    except (InvalidOperation,ValueError):result['issues'].append('unparsed_numeric_value')
    return result


def funding_claims(raw_event,contexts=()):
    original=dict(raw_event or {})
    data=original.get('data') if isinstance(original.get('data'),dict) else original
    texts=_contexts(contexts);text='\n'.join(texts)
    money=normalize_money(data.get('amount_original') or original.get('amount_original'))
    issues=[];kind='reported_single_round';status='PENDING_VERIFICATION'
    if re.search(r'项目融资|项目贷款|银团贷款|project\s+financ(?:e|ing)|debt\s+(?:facility|financing)',text,re.I):
        kind='project_financing';issues.append('project_or_debt_financing_is_not_venture_round')
    elif re.search(r'基金募集|基金募资|新基金|fund\s*(?:raise|raising|closed)',text,re.I):kind='fund_raise';issues.append('fund_size_is_not_company_financing')
    elif assess_entity(original.get('company_name') or data.get('company_name'), texts)['entity_type']=='Product':
        kind='product_linked_financing';issues.append('product_mention_is_not_verified_corporate_recipient')
    elif money['original'] and any(
        re.search(r'(?:连续|先后|相继)?\s*(?:两|多|数|[2-9]|\d{2,})\s*轮(?:的)?(?:融资|投资)', source)
        and re.sub(r'\s+','',money['original']) in re.sub(r'\s+','',source) for source in texts):
        kind='aggregate_financing';issues.append('multiple_round_total_is_not_single_round')
    elif re.fullmatch(r'第[一二三四五六七八九十\d]+轮', str(data.get('round') or original.get('round') or '')) and re.search(r'(?:今年|年内|本年)[^。；;\n]{0,30}第[一二三四五六七八九十\d]+轮融资', text):
        kind='funding_sequence';issues.append('yearly_round_ordinal_is_not_series_label')
    elif re.search(r'累计融资|融资总额|累计募集|total funding|funding to date',text,re.I) and not re.search(r'本轮|此轮|Series|[A-F]轮|种子轮',text,re.I):
        kind='cumulative_financing';issues.append('cumulative_is_not_single_round')
    elif re.search(r'拟融资|计划融资|寻求融资|拟完成|计划完成|尚未完成|否认完成',text):kind='planned_or_unconfirmed';issues.append('not_a_closed_funding_event')
    amount_raw=money['original'];amount_proposal=None
    if amount_raw:
        for source in texts:
            for match in re.finditer(re.escape(amount_raw),source):
                adjacent=source[max(0,match.start()-12):match.end()+10]
                if re.search(r'估值(?:约为|为|已达|达|达到|约|超过)?\s*'+re.escape(amount_raw)+r'|'+re.escape(amount_raw)+r'\s*估值',adjacent):
                    issues.append('reported_amount_is_valuation_in_original_context')
                omitted=re.match(r'\s*(亿|千万|百万|十万|万|million\b|billion\b)',source[match.end():],re.I)
                if omitted and re.search(r'\d$',amount_raw):
                    full=amount_raw+omitted[0]
                    amount_proposal={'original':full,'normalized':normalize_money(full),
                                     'basis':'same_literal_numeric_token_plus_source_unit','verification_status':'UNVERIFIED'}
                    issues.append('raw_amount_missing_disclosed_scale')
    if 'missing_numeric_coefficient' in money['issues']:issues.append('missing_numeric_coefficient')
    for investor in data.get('investors') or []:
        name=investor.get('reported_name','') if isinstance(investor,dict) else str(investor)
        if re.search(r'20\d{2}年|\d{1,2}月\d{1,2}日|今年|去年|近日', name):
            issues.append('investor_name_contains_time_phrase')
    if data.get('event_kind') and data['event_kind']!='reported_single_round':issues.append('raw_event_not_single_round')
    normalized={'company_name':original.get('company_name') or data.get('company_name'),
        'round':data.get('round') or original.get('round'),'amount':money,
        'amount_original':amount_raw or None,'currency':data.get('currency') or money['currency'],
        'event_date':data.get('event_date'),'investors':data.get('investors') or [],
        'pre_money_valuation':normalize_money(data.get('pre_money_valuation')),
        'post_money_valuation':normalize_money(data.get('post_money_valuation')),
        'event_date_inferred':False,'identity_verified':False}
    if amount_proposal:normalized['amount_proposal_from_context']=amount_proposal
    if issues:status='NEEDS_REVIEW'
    return {'original':original,'claim_kind':kind,'normalized':normalized,'issues':list(dict.fromkeys(issues)),
        'status':status,'reason':'；'.join(dict.fromkeys(issues)) if issues else '原始披露仍需字段级外部核验',
        'verification_status':'UNVERIFIED','agent_version':VERSION,'auto_merge_allowed':False}


def funding_event_key(entity_id, event, source_group=None):
    """A repeatable exact key; missing identity/date cannot merge across reports."""
    date=event.get('event_date');round_name=event.get('round')
    if not entity_id:raise ValueError('Event grouping requires a stable entity ID; names alone cannot merge entities')
    if (not date or not round_name) and not source_group:
        raise ValueError('Uncertain round/date requires an explicit source group; cross-report merging is not permitted')
    data={'entity_id':entity_id,'round':round_name,'event_date':date,
          'source_group':None if entity_id and date and round_name else source_group,
          'amount_original':None if entity_id and date and round_name else event.get('amount_original')}
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

"""Normalize explicit financing disclosures without inferring missing fields."""
import re
from wi_extract import ROUND as LEGACY_ROUND
ROUND=rf'(?:Pre\s*[-－]?\s*[A-Z]\+?\s*轮|[A-Z]\+?\s*轮|{LEGACY_ROUND})'

VERSION='split-disclosure-rules-10'
AMOUNT=re.compile(r'(?:约|近|超|逾)?\s*亿元(?:级)?|(?:约|近|超|逾)?\s*(?:(?:\d[\d,]*(?:\.\d+)?|数|几|上百|上千|千|百|十)\s*(?:万亿|千亿|百亿|十亿|亿|千万|百万|十万|万)(?:级)?)(?:\s*(?:美元|美金|人民币|港元|欧元|元))?',re.I)
VERB=re.compile(r'(?:还|已|已经|便|近日|日前|近期|宣布|官宣|正式|成功|刚刚|顺利|再度|再次|于近日|于日前|于近期|\s)*(?:完成|获得|获投)(?:了)?')

def company_before(quote,verb_start,title,publisher):
    prefix=quote[:verb_start]
    explicit=re.search(r'(?:公司|创企)\s*([\u3400-\u9fffA-Za-z0-9·]{2,30})\s*宣布[,，]\s*公司(?:近日|日前|近期)?\s*$',prefix)
    if explicit:return explicit.group(1)
    segment=re.split(r'[，,。；;：:！!？?]',prefix)[-1].strip()
    segment=re.sub(r'^(?:今日凌晨|今日|近日|近期|日前|据悉|消息称)[，,\s]*','',segment)
    # Explicit descriptor boundary, not fuzzy company guessing.
    segment=re.split(r'(?:公司|创企|初创企业|创业企业|创业公司|初创公司|厂商|提供商|供应商)',segment)[-1].strip()
    segment=segment.strip('「」“”\"\' ')
    # Publisher narration and congratulatory predicates are not legal names.
    if publisher and segment.startswith(publisher+'在'):
        segment=segment[len(publisher)+1:]
    narration=re.fullmatch(r'[\u3400-\u9fff]{2,12}在([\u3400-\u9fffA-Za-z0-9·]{2,20})',segment)
    if narration and '第一时间' in quote and re.search(re.escape(narration[1])+r'(?:联合)?创始人',quote):segment=narration[1]
    segment=re.sub(r'^(?:[\u3400-\u9fff]{1,12})?祝贺','',segment)
    # A compact newsletter can concatenate a sector heading and the name.
    # Strip only when the same sentence repeats the bare name with its gloss.
    heading=re.fullmatch(r'(?:生物医药|集成电路)([\u3400-\u9fffA-Za-z0-9·]{2,20})',segment)
    if heading and re.search(r'(?:日|[，,\s])'+re.escape(heading[1])+r'[（(]',quote):segment=heading[1]
    # A parenthesized Latin brand attached directly to the named Chinese
    # subject is an alias, not part of the legal/name token. Keep the quote.
    bilingual=re.fullmatch(r'([\u3400-\u9fff]{2,20})\s*[（(]([A-Za-z][A-Za-z0-9 .&_-]{1,60})[）)]',segment)
    if bilingual:segment=bilingual[1]
    # Remove an enumeration only when the same quote explicitly states its alias.
    aliases=re.findall(r'简称[“「\"]([^”」\"]+)[”」\"]',quote)
    for alias in aliases:
        if re.fullmatch(r'0[1-9]'+re.escape(alias),segment):segment=alias;break
    incubation=re.fullmatch(r'([\u3400-\u9fffA-Za-z0-9·]{2,25})由[^，,。；;]{2,35}孵化并',segment)
    if incubation:segment=incubation[1]
    if not segment or segment in {publisher,'公司','该公司','团队','其','我们','你们','他们','她们','它们','它','本次','此次','同期','期间','披露','对外','同步','宣布','成立数月'}:return None
    if re.search(r'^(?:其中|担心|才得以|因此|从而|才能|有望|有助于|使得)|不乏|以较低|用较低|成本$',segment):return None
    # Temporal/deictic phrases and valuation clauses are not company names.
    if re.search(r'不久前|此前|此时|这也是|这是|其近|半年内|年内|月内|估值|美元|人民币|港元|欧元|^(?:这家|该家|一家|目前|最近|当时)',segment):return None
    # Require a named subject, not temporal/adverbial clauses or aggregate sectors.
    if re.search(r'^(?:而在|在|今年|去年|本年|本月|前三季度|前[一二三四]季度|一位|该企业|共有|全球资本|最具代表性|不到|已)|(?:接连|连续|相继|阶段|以来|近期|领域|方向|管理层|企业|又|亦|共|在|即可)$',segment):return None
    # Descriptive prefixes cannot be silently stored as a company's legal identity.
    if re.search(r'企业|硬科技|大健康|天使项目|早期项目|种子项目',segment):return None
    if len(segment)>45 or re.search(r'获悉|了解到|报道|投资方|融资|基金募集|\d+个?月|\d+年|之前|此前|至今|迄今|先后|累计|刚|创办的|成立的|成立(?:仅|于|不足|不到)|旗下|团队|实验室|的.*(?:芯片|产品|模型)',segment):return None
    if re.fullmatch(r'[A-Za-z][A-Za-z0-9 .&_-]{1,43}|[\u3400-\u9fffA-Za-z0-9·]{2,30}',segment):return segment
    return None

def normalize(fact,title,publisher):
    q=fact['quote'].strip();fact={**fact,'quote':q}
    if re.search(r'截至目前|迄今|至今|累计',q) and re.search(r'完成(?:了)?多轮融资',q):return None
    # A recommended-link list is not a new event reported by this article.
    if re.search(r'[｜|]\s*蓝驰家族',q) and q.count('融资')>=2:return None
    if re.sub(r'\s+','',q).strip('。')==re.sub(r'\s+','',title).strip('。'):return None
    # Legacy rules sometimes give an entire paragraph. Select a real event
    # sentence before parsing; preserve its exact text for offset validation.
    sentences=re.findall(r'[^。！？\n]+[。！？]?',q)
    if len(sentences)>1:
        for sentence in sentences:
            candidate=normalize({**fact,'quote':sentence},title,publisher)
            if candidate:return candidate
        return None
    if len(q)>1200:return None # Whole-article fallback is not a reliable event-level anchor.
    verbs=list(VERB.finditer(q))
    if not verbs:return None
    selected=None
    for verb in verbs:
        if re.search(r'拟|计划|预计|尚未|否认|寻求|很快会|即将|将要|将于',q[max(0,verb.start()-12):verb.start()]):continue
        name=company_before(q,verb.start(),title,publisher)
        tail=q[verb.end():]
        event_clause=re.split(r'[，,。；;]',tail,1)[0]
        if name and '融资' in event_clause and not re.search(r'累计.*融资|融资.*合计|融资.*评级|评级.*融资|授信额度|^的|优惠融资',event_clause):selected=(name,verb,tail);break
    if not selected:return None
    name,verb,tail=selected
    tail=re.split(r'[，,；;。]',tail,1)[0]
    rounds=list(dict.fromkeys(re.sub(r'\s+','',m.group()) for m in re.finditer(ROUND,tail,re.I)))
    combined=len(rounds)>1
    value=dict(fact['value']);value.update(round='及'.join(rounds) or None,round_normalized='及'.join(rounds) or None,
       disclosed_rounds=rounds,event_kind='combined_round_disclosure' if combined else 'reported_single_round',
       amount_original=None,currency=None,amount_normalized=None)
    for m in AMOUNT.finditer(tail):
        before=tail[max(0,m.start()-20):m.start()]
        role='valuation' if re.search(r'估值|市值',before) else 'registered_capital' if '注册资本' in before else 'cumulative_financing' if re.search(r'累计|总融资|融资总额',before) else 'financing'
        if role!='financing':value[role]=m.group().strip();continue
        if value['amount_original'] is None:
            amount=m.group().strip()
            # A number without a money unit remains an untyped figure.
            if not re.search(r'美元|美金|人民币|港元|欧元|元|融资',amount+tail[m.end():m.end()+12]):continue
            value['amount_original']=amount
            money=amount+tail[m.end():m.end()+5]
            value['currency']='USD' if re.search(r'美元|美金',money) else 'CNY' if '人民币' in money else 'HKD' if '港元' in money else 'EUR' if '欧元' in money else None
    value['combined_amount_original']=value['amount_original'] if combined else None
    if combined:value['amount_original']=None # Never assign the combined amount to a single round.
    local=q[max(0,q.find(name)-35):q.find(name)+len(name)+30]
    geography='FOREIGN_REPORTED' if re.search(r'美国|英国|以色列|加拿大|新加坡|法国|德国',local) else 'CHINA_REPORTED' if re.search(r'中国|国内|北京|上海|深圳|杭州|广州|苏州|成都',local) else 'IDENTITY_PENDING'
    investors=[]
    for m in re.finditer(r'(?:投资方为|投资方包括|由)([^。；;]{2,260})',q):
        clause=m.group(1)
        role='UNSPECIFIED'
        if '领投' in clause:role='LEAD'
        elif '跟投' in clause:role='FOLLOW'
        for token in re.split(r'、|，|,|和|及',re.split(r'等|共同投资|领投|跟投',clause)[0]):
            token=token.strip()
            named=bool(re.search(r'资本$|创投$|Capital$|Ventures$|Venture Group$|Investments$|\bVC$|^NEA$|^英伟达$|^Snowflake$',token,re.I))
            if 2<=len(token)<=60 and named and not re.search(r'融资|完成|本轮|亿元|股东|国家级|多家',token):investors.append({'name':token,'role':role})
    value['investors']=investors
    if re.search(r'20\d{2}\s*年\s*\d{1,2}\s*月.{0,35}公司成立后不久',q):
        value['temporal_context']='HISTORICAL_REFERENCE'
        value['event_date']=re.search(r'20\d{2}\s*年\s*\d{1,2}\s*月',q).group()
    value['investor_roles']=investors;value['geography_status']=geography
    return {**fact,'entity_name':name,'value':value,'method':VERSION,'verification_status':'source_reported'}

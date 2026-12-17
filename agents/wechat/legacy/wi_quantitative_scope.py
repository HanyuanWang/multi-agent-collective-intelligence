"""Conservative per-number interpretation of complete original clauses.

No text, number, qualifier, or source version is rewritten. Source proof and
primary/independence requirements remain the importer's responsibility.
"""
import re

VERSION='original-metric-scope-1.2'
MAJOR=set(';；。!?！？\n')
FUTURE=re.compile(r'\bexpect(?:ed|s)?\b|\bwill\b|forecast|projected|estimated?|预计|预期|有望|估计|指引|预测|明年|下一季度|\bnext year\b|\bnext quarter\b|将(?:达到|实现|增长|增加|获得|产生)|未来(?!采购承诺|合同|合约|义务)',re.I)
COMPARATIVE=re.compile(r'(?:低于|高于|超出|超过|相较|相比|对比|\bvs\.?|\bversus|\bbelow|\babove|\bbeat|\bmiss|\bcompared\s+(?:to|with))\s*$',re.I)
NUMBER=re.compile(r'[-+]?\d[\d,]*(?:\.\d+)?')

def _number_token(value):
    m=NUMBER.search(str(value));return m.group(0).replace(',','').lstrip('+') if m else None

def _separate_financial_consensus(text, match, value, target_start, target_end):
    """Identify only an explicit adjacent earnings-consensus comparator.

    Keep the complete original clause. This never verifies a number or exempts
    the consensus target, a governing forecast, or another future expression.
    """
    if match.group(0) != '预期' or target_start < 0:
        return False
    if not re.search(r'[,，]\s*(?:市场)?$', text[:match.start()]):
        return False
    money = r'([-+]?\d[\d,]*(?:\.\d+)?)\s*((?:万|亿)?(?:美元|人民币|港元|欧元|日元|元))'
    expected = re.match(r'\s*' + money, text[match.end():])
    target_money = re.fullmatch(money, str(value).strip())
    if not expected or not target_money or expected.group(2) != target_money.group(2):
        return False
    if expected.group(1).replace(',', '') == target_money.group(1).replace(',', ''):
        return False
    financial = r'(?:营业收入|营收|收入|净利润)(?:为|达|达到|实现|录得)?\s*$'
    if target_end <= match.start():
        return bool(re.search(financial, text[:target_start]))
    expected_end = match.end() + expected.end()
    prior_period = r'[,，]\s*(?:上年|去年)同期(?:为)?\s*$'
    return (target_start >= expected_end
            and bool(re.search(prior_period, text[expected_end:target_start]))
            and bool(re.search(financial[:-1], text[:match.start()])))


def _reported_financial_comparator(text, match, value, target_start, target_end):
    # The target must precede the comparator token. Otherwise a second forecast
    # number (e.g. 291 and 98) could incorrectly inherit actual-result status.
    if match.group(0) not in ('预期','预测') or target_start < 0 or target_end > match.start():
        return False
    if not re.search(r'(?:高于|低于|超出|超过)(?:(?:华尔街|分析师|市场)(?:的)?)?$',text[:match.start()]):
        return False
    return bool(re.search(r'(?:营业收入|营收|收入|每股净利润|每股收益|净利润|利润|EPS)(?:为|达|达到|实现|录得)?\s*$',text[:target_start],re.I))


def _future_qualifies_value(text,value):
    target=_number_token(value)
    target_start=text.find(str(value));target_end=target_start+len(str(value))
    for m in FUTURE.finditer(text):
        # Existing named computational tasks remain measurements of those tasks.
        if re.search(r'(?:structure|trajectory|action)\s+prediction$',text[max(0,m.start()-15):m.end()],re.I):continue
        # Accounting "expected credit loss" is a reported balance, not guidance.
        if re.match(r'expected\s+credit\s+loss',text[m.start():],re.I):continue
        # Capitalized Will in a one-word organization alias is a proper name,
        # not a future auxiliary. Preserve the original text and all other future tokens.
        if m.group(0)=='Will' and re.search(r'(?:实验室|资本|基金|创投|公司|Labs|Capital|Ventures)\s*[（(]\s*$',text[:m.start()]) and re.match(r'\s*[)）]',text[m.end():]):continue
        if _separate_financial_consensus(text,m,value,target_start,target_end):continue
        if _reported_financial_comparator(text,m,value,target_start,target_end):continue
        before=text[max(0,m.start()-35):m.start()]
        # A reported past growth rate can be compared with a different industry's
        # forecast without turning the company's realized value into guidance.
        # Only the explicit past-tense ratio-to-sector construction is admitted.
        if re.fullmatch(r'forecast',m.group(0),re.I) and target_start>=0 and target_end<=m.start():
            reported=text[:m.start()]
            past_comparison=re.search(r'\bwas\s+(?:double|twice|triple|three times)\s+the\s*$',reported,re.I)
            actual_subject=re.search(r'\b(?:growth rate|grew|revenue growth)\b',reported,re.I)
            other_sector=re.match(r'\s+for\s+(?:the\s+)?[A-Za-z -]{0,60}\b(?:sector|industry|market)\b',text[m.end():],re.I)
            if past_comparison and actual_subject and other_sector:continue
        following=NUMBER.search(text[m.end():])
        if following:
            compared=following.group(0).replace(',','').lstrip('+')
            if COMPARATIVE.search(before) and compared!=target and target_end<=m.start():continue
            # A distinct parenthesized consensus number does not convert the
            # actual value outside those parentheses into that forecast.
            # Never use this for the expected value inside the parentheses.
            if re.fullmatch(r'expect(?:ed|s)?|预期',m.group(0),re.I):
                opening=max(text.rfind('(',0,m.start()),text.rfind('（',0,m.start()))
                if opening>=0:
                    closing_char=')' if text[opening]=='(' else '）'
                    closing=text.find(closing_char,m.end())
                    outside=closing>m.end() and (target_end<=opening or target_start>closing)
                    if outside and compared!=target:continue
        return True
    return False

def _quarter_guidance_boundary(quote, start, end, quantitative):
    """One complete reported-quarter earnings prefix before another quarter's guidance."""
    if start != 0 or quantitative.get('metric_type') not in ('revenue_arr_profit','market_growth','other_reported_quantity'):
        return False
    prefix=quote[:end];tail=quote[end:]
    quarter=r'(?:第([一二三四])季度|Q([1-4]))'
    actual=re.search(r'20\d\d\s*年?\s*'+quarter+r'.{0,12}(?:财报|业绩报告).{0,5}(?:显示|公布|披露|发布)',prefix,re.I)
    guidance=re.match(r'[,，]\s*但\s*'+quarter+r'.{0,10}(?:指引|预期|预计)',tail,re.I)
    if not actual or not guidance or not re.search(r'营收|营业收入|净利润|收入',prefix):
        return False
    def number(match):
        return match.group(2) or str('一二三四'.index(match.group(1))+1)
    return number(actual) != number(guidance)


def reviewed_claim_kind(row,case,kind_fn):
    scope=case.get('metric_scope')
    if not scope:
        if case.get('outcome')=='FORECAST_SOURCE_CONFIRMED':return 'FORECAST'
        if case.get('outcome')=='OPINION_ATTRIBUTED':return 'AUTHOR_OPINION'
        return kind_fn(row)
    if case.get('outcome') not in ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED'):
        raise ValueError('Metric scope override is restricted to source-verified factual values')
    q=case.get('quantitative') or {}
    if not q.get('value') or not q.get('research_object') or not q.get('measurement_basis'):
        raise ValueError('Scoped metric needs literal value, explicit object and basis')
    if scope.get('interpretation')!='ACTUAL_REPORTED_METRIC' or not scope.get('scope_reason'):
        raise ValueError('Scoped actual metric requires explicit interpretation and reason')
    quote=row['quote'];start=scope.get('start');end=scope.get('end')
    if type(start) is not int or type(end) is not int or not (0<=start<end<=len(quote)):
        raise ValueError('Metric scope character bounds invalid')
    if scope.get('text')!=quote[start:end]:raise ValueError('Metric scope must exactly preserve original substring')
    if scope.get('complete_delimited_clause') is not True:raise ValueError('Metric scope must be a complete delimited clause')
    if start and quote[start-1] not in MAJOR:raise ValueError('Cannot strip a governing qualifier from the original clause')
    if end<len(quote) and quote[end] not in MAJOR and not _quarter_guidance_boundary(quote,start,end,q):raise ValueError('Cannot truncate a clause before its qualifiers')
    if any(c in MAJOR for c in quote[start:end]):raise ValueError('Use one complete original clause, not selectively combined clauses')
    text=quote[start:end]
    if text.count(str(q['value']))!=1:raise ValueError('Scoped metric must identify exactly one occurrence of its literal value')
    if _future_qualifies_value(text,q['value']):raise ValueError('Forecast, guidance or expected comparison value cannot be promoted to an observed metric')
    # Parent observation type may describe another clause; retain it unchanged.
    # Only this exact quantitative record gets a scoped, audited interpretation.
    scoped_row={**row,'quote':text,'assertion_kind':'REPORTED_FACT'}
    result=kind_fn(scoped_row)
    if result in ('AUTHOR_OPINION','INFERENCE'):
        raise ValueError('Scoped author opinion/inference cannot be promoted')
    if result=='FORECAST':
        # All remaining future tokens were independently checked above; only a
        # comparison with a different expected value or accounting term remains.
        safe=dict(scoped_row)
        safe['quote']=FUTURE.sub('',text)
        result=kind_fn(safe)
    if result in ('FORECAST','AUTHOR_OPINION','INFERENCE'):
        raise ValueError('Metric scope does not establish an observed assertion')
    return result
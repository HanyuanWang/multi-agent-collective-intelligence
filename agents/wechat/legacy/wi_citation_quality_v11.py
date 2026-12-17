
"""Conservative future pricing boundary; frozen citation-quality-1.0 stays immutable."""
from __future__ import annotations
import re
from urllib.parse import urlsplit, unquote
from wi_citation_quality import classify_citation as _classify_v10
from wi_citation_quality import CITATION_RULE_VERSION as BASE_CITATION_RULE_VERSION

CITATION_RULE_VERSION = 'citation-quality-1.1'
_PRICING = re.compile(r'/(?:pricing|prices?|api-pricing|pricing-calculator)(?:/|$|\.(?:html?|shtml))',re.I)
_ANCHORS = {'pricing','api pricing','model pricing','定价','价格','api定价','模型定价','产品定价'}

def classify_citation(record: dict, document_url: str = '') -> dict:
    decision = _classify_v10(record,document_url=document_url)
    checks = {**decision['checks'],'citation_rule_version':CITATION_RULE_VERSION,
              'base_rule_version':BASE_CITATION_RULE_VERSION}
    result = {**decision,'checks':checks}
    data=record.get('data') if isinstance(record.get('data'),dict) else record
    anchor=re.sub(r'\s+',' ',str(data.get('anchor_text') or record.get('anchor_text') or '')).strip().casefold()
    try:
        path=unquote(urlsplit(str(record.get('url') or data.get('url') or '')).path)
    except ValueError:
        return result
    pricing=bool(_PRICING.search(path) or anchor in _ANCHORS)
    checks['pricing_source_pointer']=pricing
    if not pricing or decision['reason_code']=='BODY_LOCATED_REFERENCE_CANDIDATE':
        return result
    # Auth/share/legal endpoints stay functional UI; a Pricing menu alone cannot
    # turn a potentially authoritative cost source into deleted navigation.
    if decision['reason_code'] in {'AUTH_OR_SIGNUP_UI','SOCIAL_SHARE_ACTION','LEGAL_COOKIE_FOOTER','CITATION_INVALID_URL'}:
        return result
    return {**result,'quality_status':'QUARANTINED','reason_code':'PRICING_POINTER_REQUIRES_REVIEW',
            'reason':'定价或成本页面是潜在原始数据来源；缺少正文引用位置时保留待核，不能仅凭Pricing菜单字样删除'}


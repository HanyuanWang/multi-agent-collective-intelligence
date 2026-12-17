"""Conservative name gate before creating a candidate, never a legal-identity verifier."""
import re
NOISE={'团队已','公司已在两个月内','最近刚','目前','近日','公司','团队','创业团队','创业公司','初创公司','初创企业','一家','我们','他们','项目','AI公司','AI创业公司','融资','投资人','投资机构'}
def name_gate(name):
 if not isinstance(name,str) or not 2<=len(name.strip())<=60:return 'invalid_length'
 if name.strip() in NOISE:return 'generic_or_temporal'
 if re.search(r'^(这也是|这是我们|我们在)|(?:初创公司|AI公司).*(?:近日|刚|刚刚|目前)$',name,re.I):return 'needs_manual_name_review'
 if re.search(r'[，。！？；：\n]|20\d{2}年|完成.*融资|宣布.*融资|是一家|正在融资|刚刚完成|^公司已|^团队已',name):return 'sentence_or_time_phrase'
 if re.fullmatch(r'[\u4e00-\u9fff]+',name) and len(name)>22:return 'needs_manual_name_review'
 return None

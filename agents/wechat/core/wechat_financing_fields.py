from wechat_investor_names import clean_disclosure
"""Extract event-linked roles and fund use from literal adjacent disclosures."""
import re
from wechat_financing_rules import AMOUNT
METHOD='event-adjacent-disclosures-1'
def named_investors(text):
 text=re.sub(r'^.*?(?:本轮融资由|本轮由|投资方包括|投资方为|由)\s*','',text)
 text=re.sub(r'等(?:多家机构|机构|产业资本)?\s*$','',text.strip())
 out=[]
 for token in re.split(r'、|\s+和\s+|\s+与\s+|和(?=[A-Z])|(?<=资本)和|(?<=基金)和|(?<=创投)和|(?<=投资)和|(?<=控股)和|(?<=集团)和',text):
  token=token.strip();token=re.sub(r'^(?:老股东|新股东|以及|并由)\s*','',token)
  if not 2<=len(token)<=60 or re.search(r'融资|亿元|完成|部分|多家|超比例|股东|战略资源方|投资机构|国家级|央企|产业方|汽车制造商|知名|提供|长期|顾问',token):continue
  if re.fullmatch(r'[A-Za-z][A-Za-z0-9 .&-]+|[\u3400-\u9fff0-9]{2,25}',token):out.append(token)
 return out
def enrich(body,event):
 value=dict(event['value']);start=event['start_offset'];end=event['end_offset']
 spans=[(start,end,body[start:end])]
 # Only explicit continuation sentences may extend the event's evidence.
 for m in list(re.finditer(r'[^。！？\n]+[。！？]?',body[end:end+1800]))[:2]:
  if not re.match(r'^\s*(?:本轮|该轮|此次|本次|融资资金|募集资金|官方表示[，,]本轮)',m.group()):break
  spans.append((end+m.start(),end+m.end(),m.group()))
 roles=[];field_evidence=[];money_seen=set()
 for a,b,quote in spans:
  own=re.split(r'反超|相比|对比',quote,1)[0]
  for field,label in [('valuation',r'(?:投前|投后)?估值'),('cumulative_financing',r'累计(?:融资|募资)(?:金额)?'),('registered_capital',r'注册资本')]:
   m=re.search(label+r'(?:已经|已达|达到|约为|为|达|超过|接近|至|\s)*(?P<amount>'+AMOUNT.pattern+r')',own)
   if m and field not in money_seen:
    value[field]=m['amount'].strip();money_seen.add(field)
    field_evidence.append({'field':field,'quote':m.group(),'start_offset':a+m.start(),'end_offset':a+m.end(),'value':value[field]})
  for m in re.finditer(r'([^，,。；;]{2,260}?)(领投|跟投|共同投资|参与投资|成为战略投资者|参与)',quote):
   role={'领投':'LEAD','跟投':'FOLLOW','共同投资':'PARTICIPANT','参与投资':'PARTICIPANT','参与':'PARTICIPANT','成为战略投资者':'STRATEGIC'}[m[2]]
   for name in named_investors(m[1]):
    entry={'name':name,'role':role}
    if entry not in roles:roles.append(entry)
    field_evidence.append({'field':'investor_role','quote':m.group(),'start_offset':a+m.start(),'end_offset':a+m.end(),'value':entry})
  if re.search(r'投资方(?:为|包括)',quote):
   section=re.search(r'投资方(?:为|包括)([^。；;]+)',quote)
   for name in named_investors(section[1]):
    if not any(x['name']==name for x in roles):roles.append({'name':name,'role':'UNSPECIFIED'})
  if re.search(r'(?:融资资金|募集资金|本轮资金|本轮融资).{0,12}(?:用于|投入)',quote):
   m=re.search(r'(?:融资资金|募集资金|本轮资金|本轮融资).{0,12}(?:用于|投入)\s*(.+?)[。]?$' ,quote)
   if m:
    value['fund_use']=m[1].strip();field_evidence.append({'field':'fund_use','quote':quote,'start_offset':a,'end_offset':b,'value':value['fund_use']})
 if roles:value['investor_roles']=roles;value['investors']=roles
 return {**event,'value':clean_disclosure(value),'field_evidence':field_evidence}

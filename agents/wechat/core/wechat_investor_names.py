"""Separate unnamed investor categories from identifiable investor entities."""
import re
GROUPS={'国家级基金','央企','汽车制造商','产业资本','产业方','战略投资者','财务投资机构','国资战略引导基金及智能制造领域产业资本'}
def is_group(name):
 name=re.sub(r'\s+','',name or '')
 return name in GROUPS or bool(re.fullmatch(r'(?:多家|部分|知名|国内|海外)(?:产业资本|基金|机构|投资机构|财务投资机构|产业方|企业)',name))
def clean_disclosure(value):
 value=dict(value or {});groups=list(value.get('unnamed_investor_descriptions') or [])
 for field in ('investors','investor_roles'):
  if field not in value:continue
  kept=[]
  for item in value[field] or []:
   if isinstance(item,dict) and is_group(item.get('name')):
    if item not in groups:groups.append(item)
   else:kept.append(item)
  value[field]=kept
 if groups:value['unnamed_investor_descriptions']=groups
 return value

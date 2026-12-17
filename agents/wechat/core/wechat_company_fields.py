"""Stable field contract; unknown values remain null, evidence stays explicit."""
FIELDS={
 'company_description':'企业简介','founded_at':'成立时间','headquarters_city':'总部所在地',
 'registered_city':'注册所在地','official_website':'企业官网','public_business_contact':'公开业务联系方式',
 'founder_names':'创始人','cofounder_names':'联合创始人','founder_background':'创始人背景','core_team':'核心团队',
 'core_product':'核心产品','core_technology':'核心技术','application_scenario':'应用场景',
 'proprietary_assets':'专利与自有资产','product_differentiation':'产品差异',
 'commercial_progress':'商业化进展','competitive_evidence':'竞争力原始证据',
}

def field_contract(company):
 profile=company.get('profile') or {};structured=profile.get('structured_field_evidence') or {}
 sources={r['evidence_id']:r for r in company.get('profile_evidence',[]) if r.get('current_version')}
 out={}
 for field,label in FIELDS.items():
  source_field='product' if field=='core_product' else field
  observations=[]
  for v in structured.get(source_field,[]):
   source=sources.get(v.get('evidence_id'))
   if not source or v.get('article_id')!=source.get('article_id') or v.get('quote')!=source.get('quote'):continue
   observations.append({**v,'source_url':source['url'],'publisher':source['publisher'],
    'start_offset':source['start_offset'],'end_offset':source['end_offset'],'content_hash':source['content_hash']})
  values=list(dict.fromkeys(v['value'] for v in observations if v.get('value')))
  # Date/location conflicts stay observations; never collapse competing values.
  conflicts=list((profile.get('literal_attribute_conflicts') or {}).get(field,[]))
  if field in ('founded_at','headquarters_city','registered_city') and len(values)>1:
   conflicts=list(dict.fromkeys(conflicts+values))
  if field in ('founded_at','headquarters_city','registered_city'):
   value=values[0] if len(values)==1 and not conflicts else None
  else:value=values or None
  out[field]={'label':label,'value':value,'evidence':observations,
   'status':'CONFLICT' if conflicts else 'SOURCE_OBSERVATION' if observations else 'NOT_EXTRACTED',
   'missing_reason':None if observations else 'NO_CURRENT_BODY_EVIDENCE',
   'conflicting_values':conflicts}
 return out

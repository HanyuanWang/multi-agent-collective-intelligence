"""Save primary-source company disclosures; never merge a seed round into an angel round."""
import json,uuid
import pg_store as s
from public_verify import fetch,source
from public_evidence_review import save_field
TARGETS=[{'company':'厘清智能','url':'https://www.litchibot.com/','type':'company_official_website','required':['Physical AI'],'fields':{'business_self_description':'Physical AI'}},{'company':'厘清智能','url':'https://shunwei.com/news/2751','type':'investor_official_statement','required':['种子轮','数亿元'],'fields':{'round_disclosed':'种子轮','amount_disclosed_text':'数亿元','investor_disclosed':'顺为资本'}}]
for target in TARGETS:
 try:
  with s.db() as c:companies=c.execute('SELECT id FROM companies WHERE name=%s AND merged_into IS NULL',(target['company'],)).fetchall()
  if len(companies)!=1:
   print(json.dumps({'status':'ambiguous_company','company':target['company']},ensure_ascii=True));continue
  title,content,soup=fetch(target['url'])
  paragraphs=[p.get_text(' ',strip=True) for p in soup.select('p')]
  quote=next((p for p in paragraphs if target['company'] in p and all(term in p for term in target['required'])),None)
  if not quote:
   print(json.dumps({'status':'direct_quote_unavailable','url':target['url']}));continue
  if len(quote)>1800:raise ValueError('EVIDENCE_EXCERPT_TOO_LARGE')
  cid=companies[0]['id'];added=0
  with s.db() as c:
   sid=source(c,target['url'],target['type'],title,quote)
   added+=save_field(c,cid,None,'name',target['company'],target['company'],'primary_company_context_identity_pending',sid,quote)
   for field,value in target['fields'].items():
    if value in quote:added+=save_field(c,cid,None,field,None,value,'primary_source_disclosed_not_event_verified',sid,quote)
   c.execute("INSERT INTO job_logs(status,detail) VALUES('primary_disclosure_review',%s)",(json.dumps({'company':target['company'],'url':target['url'],'fields_added':added,'round_separation':'Seed statement is not evidence for later angel or angel-plus round','event_verified':False},ensure_ascii=False),))
  print(json.dumps({'status':'primary_disclosure_saved','company':target['company'],'fields_added':added,'event_verified':False},ensure_ascii=True),flush=True)
 except Exception as error:
  with s.db() as c:c.execute("INSERT INTO job_logs(status,detail) VALUES('primary_disclosure_restricted',%s)",(json.dumps({'url':target['url'],'error_type':type(error).__name__}),))
  print(json.dumps({'status':'source_unavailable','url':target['url'],'reason':type(error).__name__}),flush=True)
"""Field-level comparisons to selected real primary sources; no whole-event approval."""
import decimal,json,re,uuid,hashlib
import pg_store as s
from public_verify import fetch,source

def money_signature(value):
 text=value or ''
 currency='USD' if re.search(r'美元|USD|\$',text,re.I) else 'CNY' if re.search(r'人民币|RMB|CNY',text,re.I) else None
 match=re.search(r'(\d[\d,]*(?:\.\d+)?)\s*(亿|万|billion|million|[MB]\b)?',text,re.I)
 if not currency or not match:return None
 number=decimal.Decimal(match[1].replace(',',''))
 number*= {'亿':decimal.Decimal(100000000),'万':decimal.Decimal(10000),'billion':decimal.Decimal(1000000000),'b':decimal.Decimal(1000000000),'million':decimal.Decimal(1000000),'m':decimal.Decimal(1000000)}.get((match[2] or '').lower(),decimal.Decimal(1))
 return number,currency

from funding_rounds import round_signature

def save_field(c,company,event,field,claimed,observed,status,sid,quote):
 exists=c.execute('SELECT id FROM field_verifications WHERE company_id=%s AND event_id IS NOT DISTINCT FROM %s AND field=%s AND claimed_value IS NOT DISTINCT FROM %s AND source_id=%s',(company,event,field,claimed,sid)).fetchone()
 if exists:return False
 c.execute('INSERT INTO field_verifications(id,company_id,event_id,field,claimed_value,observed_value,status,source_id,quote,locator) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(uuid.uuid4(),company,event,field,claimed,observed,status,sid,quote,'public_html:funding_paragraph'))
 return True

def review(target):
 with s.db() as c:
  companies=c.execute('SELECT id FROM companies WHERE name=%s AND merged_into IS NULL',(target['company'],)).fetchall()
 if len(companies)!=1:return {'status':'ambiguous_or_missing_existing_company','company':target['company']}
 title,content,soup=fetch(target['url'])
 if target['company'].casefold() not in content.casefold():return {'status':'name_context_missing'}
 paragraphs=[p.get_text(' ',strip=True) for p in soup.select('p')]
 funding=[p for p in paragraphs if 30<=len(p)<=2500 and round_signature(p) and money_signature(p) and re.search('funding|融资|raised',p,re.I)]
 if not funding:return {'status':'funding_paragraph_unavailable'}
 quote=max(funding,key=lambda p:('led the round' in p)*10000+len(p))
 observed_money=money_signature(quote);observed_round=round_signature(quote)
 context=next((p for p in paragraphs if target['company'].casefold() in p.casefold()),target['company'])
 # Retain a short primary-source evidence excerpt and original fetch hash.
 excerpt=title+'\n'+context+'\n'+quote
 count=0;cid=companies[0]['id']
 with s.db() as c:
  sid=source(c,target['url'],target['source_type'],title,excerpt)
  count+=save_field(c,cid,None,'name',target['company'],target['company'],'primary_name_context_identity_pending',sid,context)
  events=c.execute("SELECT * FROM investment_events WHERE company_id=%s AND announcement_status NOT LIKE 'duplicate_of:%%'",(cid,)).fetchall()
  for event in events:
   if money_signature(event['amount_text'])!=observed_money or round_signature(event['round'])!=observed_round:continue
   for field,claimed,observed in [('round',event['round'],observed_round),('amount_text',event['amount_text'],str(observed_money[0])),('currency',event['currency'],observed_money[1])]:
    count+=save_field(c,cid,event['id'],field,claimed,observed,'primary_statement_match_identity_pending',sid,quote)
   for investor in event['investors'] or []:
    if not isinstance(investor,str):continue
    present=investor.casefold() in quote.casefold()
    count+=save_field(c,cid,event['id'],'investor',investor,investor if present else None,'primary_statement_match_identity_pending' if present else 'not_confirmed_by_this_source',sid,quote)
    if present and 'who led the round' in quote and quote.casefold().find(investor.casefold())<quote.index('who led the round'):
     count+=save_field(c,cid,event['id'],'investor_role',investor,'lead','primary_statement_match_identity_pending',sid,quote)
  c.execute("INSERT INTO job_logs(status,detail) VALUES('public_field_review',%s)",(json.dumps({'company':target['company'],'url':target['url'],'source_hash':hashlib.sha256(content.encode()).hexdigest(),'excerpt_hash':hashlib.sha256(excerpt.encode()).hexdigest(),'lineage':target['lineage'],'fields_added':count,'whole_event_verified':False},ensure_ascii=False),))
 return {'status':'primary_fields_reviewed','company':target['company'],'fields_added':count,'whole_event_verified':False}

if __name__=='__main__':
 for target in json.loads((s.ROOT/'public-evidence-targets.json').read_text(encoding='utf-8')):
  try:print(json.dumps(review(target),ensure_ascii=False),flush=True)
  except Exception as e:print(json.dumps({'status':'source_unavailable','reason':type(e).__name__},ensure_ascii=False),flush=True)

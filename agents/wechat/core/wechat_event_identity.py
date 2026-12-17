"""Event identity needs a literal disclosure or explicit date and investor set.

Publication month is not an event date; same-round closings remain separate.
"""
import re,hashlib
from decimal import Decimal
def exact_amount(value):
 text=re.sub(r'[\s,]','',value or '')
 m=re.fullmatch(r'(\d+(?:\.\d+)?)(万亿|亿|千万|百万|万)(?:美元|美金|人民币|港元|欧元|元)',text)
 if not m:return None
 return str((Decimal(m[1])*{'万亿':10**12,'亿':10**8,'千万':10**7,'百万':10**6,'万':10**4}[m[2]]).normalize())
def event_day(value,published_at):
 text=str(value or '');pub=str(published_at or '')
 if not text:return pub[:10] if re.match(r'20\d{2}-\d{2}-\d{2}',pub) else None
 iso=re.fullmatch(r'(20\d{2})-(\d{2})-(\d{2})',text)
 if iso:return text
 chinese=re.fullmatch(r'(?:(20\d{2})\s*年)?\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日',text)
 if chinese and re.match(r'20\d{2}',pub):
  return f'{int(chinese[1] or pub[:4]):04d}-{int(chinese[2]):02d}-{int(chinese[3]):02d}'
 return None
def token(*parts):return hashlib.sha256('|'.join(str(v or '') for v in parts).encode()).hexdigest()[:32]
def normalized_round(value):
 text=re.sub(r'\s+','',value or '').replace('＋','+').replace('－','-').upper().replace('PRE-','PRE')
 return text if re.fullmatch(r'(?:PRE-?[A-Z]\+*|[A-Z]\+*|种子|天使)轮',text) else None
def period(event_date,published_at):
 value=str(event_date or '');pub=str(published_at or '')
 explicit=re.search(r'(20\d{2})\s*(?:年|-)\s*(\d{1,2})(?:月|-|$)',value)
 if explicit:year,month=map(int,explicit.groups())
 else:
  month_only=re.search(r'(\d{1,2})\s*月',value)
  publication=re.match(r'(20\d{2})-(\d{2})',pub)
  if not publication:return None
  year=int(publication[1]);month=int(month_only[1]) if month_only else int(publication[2])
  # An ambiguous month later than the publication month may mean last year.
  # Do not invent that year or merge an event on this weak basis.
  if month_only and month>int(publication[2]):return None
 if not 1<=month<=12:return None
 return f'{year:04d}-{month:02d}'
def identity(company_id,value,published_at,quote):
 round_name=normalized_round(value.get('round_normalized') or value.get('round'))
 explicit=str(value.get('event_date') or '')
 # Do not supply the article date as a financing date or infer a missing year.
 day=event_day(explicit,published_at) if re.fullmatch(r'20\d{2}[-年]\s*\d{1,2}[-月]\s*\d{1,2}日?',explicit) else None
 investors=sorted({re.sub(r'\s+','',i.get('name','')).casefold() for i in value.get('investor_roles',[]) if i.get('name')})
 separate_closing=bool(re.search(r'分批|交割|追加|加轮|首期|第二期|首笔|第二笔',quote))
 if round_name and day and investors and not separate_closing:
  return token('explicit-date-round-investors-v2',company_id,round_name,day,','.join(investors))
 return token('literal-disclosure',company_id,re.sub(r'\s+','',quote))
def resolve(conn,company_id,value,published_at,quote):
 key=identity(company_id,value,published_at,quote)
 alias=conn.execute("SELECT e.event_id,e.dedupe_key FROM wechat_agent_business.financing_event_aliases a JOIN wechat_agent_business.financing_events e ON e.event_id=a.canonical_event_id WHERE a.alias_dedupe_key=%s AND e.company_id=%s",(key,company_id)).fetchone()
 if alias:return alias['event_id'],alias['dedupe_key']
 candidates=conn.execute("SELECT e.event_id,e.dedupe_key,e.round,e.event_date,e.announcement_date,e.disclosure,(SELECT array_agg(f.quote) FROM wechat_agent_business.financing_evidence f WHERE f.event_id=e.event_id AND f.field_name='funding_event') quotes FROM wechat_agent_business.financing_events e WHERE company_id=%s AND verification_status='SOURCE_REPORTED'",(company_id,)).fetchall()
 matches=[]
 for e in candidates:
  old_value={**(e['disclosure'] or {}),'round':e['round'],'round_normalized':e['round'],'event_date':e['event_date']}
  if e['dedupe_key']==key:matches.append(e)
  elif any(identity(company_id,old_value,e['announcement_date'],q)==key for q in e['quotes'] or []):matches.append(e)
 if len(matches)==1:return matches[0]['event_id'],matches[0]['dedupe_key']
 if len(matches)>1:raise ValueError('EVENT_IDENTITY_CONFLICT: existing duplicate specific-round candidates require review')
 return token('event',key),key

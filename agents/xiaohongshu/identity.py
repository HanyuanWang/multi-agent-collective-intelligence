"""Evidence-gated identity and event matching. Names never establish legal identity."""
import hashlib,json,re,unicodedata,uuid
from urllib.parse import urlsplit

def normalize_name(s):return re.sub(r'\s+','',unicodedata.normalize('NFKC',s)).casefold()
def identity_key(kind,value):
 if kind=='registration':
  if not re.fullmatch(r'[0-9A-Z]{18}',value):raise ValueError('18 character registration identifier required')
  return 'registration:'+value
 if kind=='domain':
  host=urlsplit(value if '://' in value else 'https://'+value).hostname
  if not host or '.' not in host:raise ValueError('valid official domain required')
  return 'domain:'+host.lower().removeprefix('www.')
 raise ValueError('Use registration or domain identity evidence')
def event_key(company_id,status,round_name,event_date,amount_text,currency,investors):
 # Missing amount/currency/date/round yields a review candidate, never a confident match.
 if not all([company_id,round_name,event_date,amount_text,currency]) or status!='completion_claim':return None
 data=[str(company_id),status,normalize_name(round_name),str(event_date),normalize_name(amount_text),currency.upper(),sorted(normalize_name(x) for x in investors)]
 return hashlib.sha256(json.dumps(data,ensure_ascii=False).encode()).hexdigest()
def resolve_candidate(c,name):
 matches=c.execute('SELECT DISTINCT co.id FROM companies co JOIN company_aliases a ON a.company_id=co.id WHERE co.merged_into IS NULL AND a.alias=%s AND a.verified=true',(name,)).fetchall()
 if len(matches)==1:return matches[0]['id']
 candidates=c.execute("SELECT id FROM companies WHERE name=%s AND status='candidate' AND merged_into IS NULL",(name,)).fetchall()
 if len(candidates)==1:return candidates[0]['id']
 cid=uuid.uuid4();c.execute('INSERT INTO companies(id,name) VALUES(%s,%s)',(cid,name));c.execute('INSERT INTO company_aliases(company_id,alias) VALUES(%s,%s)',(cid,name));return cid

def verify_identity(c,company_id,kind,value,evidence_id):
 key=identity_key(kind,value)
 c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",(key,))
 evidence=c.execute('SELECT quote FROM evidence_records WHERE id=%s',(evidence_id,)).fetchone()
 if not evidence or value not in evidence['quote']:raise ValueError('Identity value must occur in cited evidence')
 current=c.execute('SELECT * FROM companies WHERE id=%s FOR UPDATE',(company_id,)).fetchone()
 if not current or current['merged_into']:raise ValueError('Active company required')
 if current['verified_identity_key'] and current['verified_identity_key']!=key:raise ValueError('Identity conflict; manual review required')
 owner=c.execute('SELECT id FROM companies WHERE verified_identity_key=%s',(key,)).fetchone()
 canonical=owner['id'] if owner else company_id
 if canonical!=company_id:
  for table in ['investment_events','technology_events','company_aliases']:
   # Alias rows are copied without deleting original audit history.
   if table=='company_aliases':
    c.execute('INSERT INTO company_aliases(company_id,alias,verified) SELECT %s,alias,verified FROM company_aliases WHERE company_id=%s ON CONFLICT DO NOTHING',(canonical,company_id))
   else:c.execute('UPDATE '+table+' SET company_id=%s WHERE company_id=%s',(canonical,company_id))
  c.execute("UPDATE companies SET merged_into=%s,status='merged' WHERE id=%s",(canonical,company_id))
 else:c.execute("UPDATE companies SET verified_identity_key=%s,status='identity_verified' WHERE id=%s",(key,company_id))
 c.execute('UPDATE company_aliases SET verified=true WHERE company_id=%s',(canonical,))
 c.execute('INSERT INTO identity_audit(company_id,action,evidence_id,details) VALUES(%s,%s,%s,%s)',(company_id,'verify_or_link',evidence_id,__import__('psycopg').types.json.Jsonb({'key':key,'canonical':str(canonical)})))
 return str(canonical)

def reconcile_event(c,event_id,round_name,event_date,amount_text,currency,investors,evidence_id):
 # Explicit review action; proposed numeric and relationship fields must be evidenced.
 e=c.execute('SELECT * FROM investment_events WHERE id=%s FOR UPDATE',(event_id,)).fetchone()
 proof=c.execute('SELECT quote FROM evidence_records WHERE id=%s',(evidence_id,)).fetchone()
 if not e or not proof:raise ValueError('Event and evidence required')
 if not all(x in proof['quote'] for x in [round_name,amount_text,str(event_date),currency,*investors]):raise ValueError('Round, amount and investors must appear in cited quote')
 co=c.execute('SELECT verified_identity_key FROM companies WHERE id=%s',(e['company_id'],)).fetchone()
 if not co or not co['verified_identity_key']:raise ValueError('Company identity must be resolved first')
 key=event_key(e['company_id'],e['announcement_status'],round_name,event_date,amount_text,currency,investors)
 if not key:raise ValueError('Insufficient event identity; review required')
 c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(key,))
 existing=c.execute('SELECT id FROM investment_events WHERE event_key=%s',(key,)).fetchone()
 canonical=existing['id'] if existing else event_id
 if canonical==event_id:c.execute('UPDATE investment_events SET event_key=%s,round=%s,event_date=%s,amount_text=%s,currency=%s,investors=%s WHERE id=%s',(key,round_name,event_date,amount_text,currency,__import__('psycopg').types.json.Jsonb(investors),event_id))
 else:
  c.execute('UPDATE investment_events SET announcement_status=%s WHERE id=%s',('duplicate_of:'+str(canonical),event_id))
  c.execute('INSERT INTO event_evidence(event_id,evidence_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(canonical,e['evidence_id']))
 c.execute('INSERT INTO event_evidence(event_id,evidence_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(canonical,evidence_id))
 return str(canonical)

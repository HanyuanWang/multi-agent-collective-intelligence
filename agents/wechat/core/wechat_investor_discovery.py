"""Discover source candidates from literal, repeated early-stage AI investments."""
import re,hashlib
from collections import defaultdict
from psycopg.types.json import Jsonb
import wi_db as db

def uid(*parts):return hashlib.sha256('|'.join(str(x) for x in parts).encode()).hexdigest()[:32]
def eligible(row):
 if not row.get('primary_sector'):return False
 if not re.fullmatch(r'(?:种子|天使\+?|Pre[- ]?A|A\+?)轮',row.get('round') or '',re.I):return False
 name=row['name']
 if re.search(r'多家|产业资本|战略资源|国资|等机构|某|投资方|股东',name):return False
 body=row['body'] or '';start=row['start_offset'];end=row['end_offset']
 return (name in row['quote'] and body[start:end]==row['quote'] and row['content_hash']==row['raw_hash'])

def discover():
 report={'checked_evidence':0,'valid_evidence':0,'new_evidence':0,'new_candidates':0,'candidates':[]}
 with db.connection() as c:
  c.execute("SELECT pg_advisory_xact_lock(hashtext('investment-source-discovery'))")
  rows=c.execute('''SELECT i.investor_id,i.name,e.event_id,e.company_id,e.round,co.primary_sector,
   f.article_id,f.quote,f.start_offset,f.end_offset,f.content_hash,a.content_hash raw_hash,a.document->>'markdown' body
   FROM (SELECT * FROM wechat_agent_business.company_investors WHERE entity_status=$$NAMED_ENTITY$$) ci JOIN wechat_agent_business.investors i USING(investor_id)
   JOIN wechat_agent_business.financing_events e ON e.event_id=ci.event_id
   JOIN wechat_agent_business.companies co ON co.company_id=e.company_id
   JOIN wechat_agent_business.financing_evidence f ON f.event_id=e.event_id
   JOIN articles a ON a.id=f.article_id
   WHERE e.verification_status='SOURCE_REPORTED' AND f.field_name IN ('funding_event','investor_role')''').fetchall()
  companies=defaultdict(set)
  for r in rows:
   report['checked_evidence']+=1
   if not eligible(r):continue
   report['valid_evidence']+=1
   companies[r['investor_id']].add(r['company_id'])
   saved=c.execute('''INSERT INTO wechat_agent_business.source_discovery_evidence(investor_id,article_id,event_id,evidence_text,start_offset,end_offset,content_hash)
    VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING investor_id''',
    (r['investor_id'],r['article_id'],r['event_id'],r['quote'],r['start_offset'],r['end_offset'],r['content_hash'])).fetchone()
   report['new_evidence']+=bool(saved)
  for iid,company_ids in companies.items():
   # Reposts and repeated same-company rounds cannot satisfy source expansion.
   if len(company_ids)<2:continue
   investor=c.execute('SELECT name FROM wechat_agent_business.investors WHERE investor_id=%s',(iid,)).fetchone()
   old=c.execute('''SELECT 1 FROM wechat_agent_business.investment_sources s
    JOIN wechat_agent_business.investors i USING(investor_id)
    WHERE s.investor_id=%s OR i.name=%s OR s.investor_aliases ? %s''',(iid,investor['name'],investor['name'])).fetchone()
   if old:continue
   sid=uid('source-candidate',iid)
   c.execute("INSERT INTO wechat_agent_business.investment_sources(source_id,investor_id,origin,priority,candidate_account_name) VALUES(%s,%s,'REPEATED_AI_EARLY_INVESTMENTS','P1',%s)",(sid,iid,investor['name']))
   c.execute("INSERT INTO wechat_agent_business.source_verification_logs(log_id,source_id,action,evidence,result) VALUES(%s,%s,'AUTO_DISCOVERY',%s,'IDENTITY_PENDING')",(uid('discovery',sid),sid,Jsonb({'company_ids':sorted(company_ids),'minimum_distinct_ai_companies':2,'basis':'实际原文中的早期投资关系；不等于官方账号身份确认'})))
   report['new_candidates']+=1;report['candidates'].append(investor['name'])
 return report

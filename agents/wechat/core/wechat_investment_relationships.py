"""Portfolio observations are not new financing rounds."""
import re,hashlib
VERSION='portfolio-relationships-1'
def extract(text,aliases,investor_name):
 out=[]
 for sentence in re.finditer(r'[^。！？\n]+[。！？]?',text):
  q=sentence.group()
  if len(q)>900:continue
  names=set()
  for name in aliases:
   # Direct portfolio qualifier must bind this company, not any company in the sentence.
   pattern=r'(?:被投企业|所投企业)\s*[「“]?\s*'+re.escape(name)+r'(?=[」”\s，,。]|旗下|创始人|完成|$)'
   if re.search(pattern,q):names.add(name)
  for m in re.finditer(r'(?:被投企业|所投企业)\s*[「“]\s*([^「」“”\n]{2,35}?)\s*[」”]',q):names.add(m[1].strip())
  for m in re.finditer(re.escape(investor_name)+r'\s*(?:被投企业|所投企业)\s+([\u3400-\u9fffA-Za-z0-9]{2,30}?)\s+(?:旗下|创始人|完成)',q):names.add(m[1])
  for name in sorted(names):
   if re.search(r'^(?:近期动态|产品|多家|若干|我们|其他)',name):continue
   direct=bool(re.search(re.escape(investor_name)+r'\s*(?:被投企业|所投企业)\s*[「“]?\s*'+re.escape(name),q))
   out.append({'company_name':name,'company_id':aliases.get(name),'quote':q,'start_offset':sentence.start(),'end_offset':sentence.end(),
    'attribution_status':'SOURCE_REPORTED' if direct else 'INVESTOR_ATTRIBUTION_PENDING'})
 return out
def persist(conn,row):
 sources=conn.execute('''SELECT s.investor_id,i.name FROM wechat_agent_business.investment_sources s
 JOIN wechat_agent_business.investors i USING(investor_id) JOIN alpha_whitelist_accounts a USING(whitelist_id)
 WHERE a.matched_name=%s AND s.official_identity_status='VERIFIED' ''',(row['publisher'],)).fetchall()
 if len(sources)!=1:return 0
 source=sources[0];text=(row['document'] or {}).get('markdown','')
 aliases={r['alias']:r['company_id'] for r in conn.execute('SELECT alias,company_id FROM wechat_agent_business.company_aliases').fetchall()}
 count=0
 for item in extract(text,aliases,source['name']):
  assert text[item['start_offset']:item['end_offset']]==item['quote']
  key=hashlib.sha256(f"{row['id']}|{row['content_hash']}|{item['start_offset']}|{item['company_name']}".encode()).hexdigest()[:32]
  r=conn.execute('''INSERT INTO wechat_agent_business.investment_relationship_evidence
   (relationship_id,article_id,company_id,company_name,investor_id,candidate_investor_id,attribution_status,evidence_text,start_offset,end_offset,content_hash,extraction_method)
   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING relationship_id''',
   (key,row['id'],item['company_id'],item['company_name'],source['investor_id'] if item['attribution_status']=='SOURCE_REPORTED' else None,source['investor_id'],item['attribution_status'],item['quote'],item['start_offset'],item['end_offset'],row['content_hash'],VERSION)).fetchone()
  count+=bool(r)
 return count

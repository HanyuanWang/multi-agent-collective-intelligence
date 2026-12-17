"""Literal, company-named profile observations; no implicit entity resolution."""
import re,hashlib
from wechat_company_sector import claims,ai_statement,VERSION as SECTOR_METHOD
from psycopg.types.json import Jsonb
VERSION='company-profile-literal-5'
TECHNICAL_PATTERNS={
 'core_technology':r'(?:核心技术(?:为|是)|技术路线(?:为|是)|采用|自主研发了|自主研发的)',
 'application_scenario':r'(?:产品(?:主要)?应用于|产品(?:主要)?用于|解决方案(?:主要)?面向|主要服务于)',
 'proprietary_assets':r'(?:(?:已)?拥有[^。；;]{0,50}(?:专利|自有数据集|自主知识产权)|(?:已)?申请[^。；;]{0,30}专利)',
 'commercial_progress':r'(?:已服务|已交付|实现营收|获得订单|客户包括|合作客户包括|(?:已)?与[^。；;]{2,50}达成合作)',
 'product_differentiation':r'(?:产品区别于|与[^。；;]{2,40}的区别在于)',
 'competitive_evidence':r'(?:在[^。；;]{1,80}(?:Benchmark|基准测试|性能测试)[^。；;]{0,30}(?:达到|取得|实现))',
}
PATTERNS={
 'team':r'创始人|联合创始人|创始团队|CEO|CTO|首席执行官|首席技术官',
 'product':r'推出|研发|开发|产品|平台|主营|专注|致力于|技术路线|解决方案',
 'ai_track':r'人工智能|AI|大模型|机器人|具身智能|智能体|机器学习|芯片|扩散模型|多模态|脑机接口',
 'founded_at':r'成立于',
 'headquarters_city':r'总部位于',
 'registered_city':r'注册地位于',
 'company_lifecycle':r'挂牌上市|登陆港交所|登陆纳斯达克|登陆纽交所|递交上市申请',
}
PATTERNS.update(TECHNICAL_PATTERNS)

def lifecycle_attributes(name,quote):
 subject=re.escape(name)+r'[”」]?[）)]?\s*'
 exchange=r'(?:港交所|纳斯达克|纽交所|上交所|深交所)'
 if re.search(subject+r'(?:(?:已|正式)?登陆'+exchange+r'|在'+exchange+r'(?:主板|科创板|创业板)?挂牌上市)',quote):
  return [('company_lifecycle','LISTED_SOURCE_REPORTED')]
 if re.search(subject+r'向'+exchange+r'递交上市申请',quote):return [('company_lifecycle','IPO_APPLICATION_REPORTED')]
 return []

def technical_attributes(name,quote):
 """Typed source statements, not conclusions or independently verified facts."""
 subject=re.escape(name)+r'\s*(?:的)?\s*(?:目前)?\s*'
 out=[]
 for field,pattern in TECHNICAL_PATTERNS.items():
  m=re.search(subject+pattern+r'[^。；;]{0,260}[。；;]?',quote,re.I)
  if m:
   if field=='core_technology' and not re.search(r'技术|模型|架构|算法|芯片|处理器|数据平台|神经网络',m.group(),re.I):continue
   out.append((field,m.group().strip()))
 return out

def founder_attributes(name,quote):
 """Founder role must be explicit and directly attached to this company."""
 subject=re.escape(name)
 role=r'(?:CEO|CTO|总经理|首席执行官|首席技术官|首席科学家|董事长)'
 prefix=subject+r'\s*(?:的)?(?P<role>联合创始人|创始人)\s*(?:(?:兼|[、，,])\s*'+role+r'\s*)?'
 person=r'(?P<person>[\u3400-\u9fff]{2,4}?|[A-Z][a-z]+(?:[ -][A-Z][a-z]+){1,3})'
 end=r'(?=\s|[,，。；;：(（]|博士|教授|透露|表示|告诉|分享|官宣|的|是|$)'
 out=[]
 for m in re.finditer(prefix+person+end,quote):
  value=m['person']
  if re.search(r'团队|表示|透露|认为|董事|兼任|分别|之一|我们|他们',value):continue
  out.append(('cofounder_names' if m['role']=='联合创始人' else 'founder_names',value))
 return list(dict.fromkeys(out))

def literal_attributes(name,quote):
 """Extract only direct named-subject disclosures, preserving date precision."""
 from datetime import date
 subject=re.escape(name)
 out=[]
 dt=r'((?:19|20)\d{2})\s*年(?:\s*(\d{1,2})\s*月)?(?:\s*(\d{1,2})\s*日)?'
 m=re.search(subject+r'\s*成立于\s*'+dt,quote)
 if m:
  year,month,day=(int(v) if v else None for v in m.groups())
  try:
   date(year,month or 1,day or 1)
   value=str(year)+(f'-{month:02}' if month else '')+(f'-{day:02}' if day else '')
   out.append(('founded_at',value))
  except ValueError:pass
 # An immediately preceding founding clause may share the same subject.
 prefix=subject+r'\s*(?:成立于\s*'+dt+r'\s*[,，]\s*)?'
 for field,label in [('headquarters_city','总部位于'),('registered_city','注册地位于')]:
  m=re.search(prefix+label+r'\s*([\u3400-\u9fff]{2,12})(?=[,，。；;]|$)',quote)
  if m:out.append((field,m.groups()[-1]))
 return out
def observations(row,name):
 text=(row.get('document') or {}).get('markdown','');out=[]
 for m in re.finditer(r'[^。！？\n]+[。！？]?',text):
  quote=m.group();start=m.start()
  if name not in quote or len(quote)>600:continue
  for field,pattern in PATTERNS.items():
   if not re.search(pattern,quote,re.I):continue
   if field in TECHNICAL_PATTERNS and not any(k==field for k,v in technical_attributes(name,quote)):continue
   # Broad context remains a source observation, never an independently
   # verified company attribute or inferred founder identity.
   out.append({'field':field,'quote':quote,'start_offset':start,'end_offset':m.end(),
     'article_id':row['id'],'content_hash':hashlib.sha256(text.encode()).hexdigest(),
     'method':VERSION,'verification_status':'SOURCE_OBSERVATION'})
 return out
def persist_profile(conn,row,company_id,name):
 values=observations(row,name)
 for v in values:
  key=hashlib.sha256(f"{company_id}|{row['id']}|{v['field']}|{v['start_offset']}|{v['content_hash']}".encode()).hexdigest()
  conn.execute('''INSERT INTO wechat_agent_business.company_profile_evidence
   (evidence_id,company_id,article_id,field_name,quote,start_offset,end_offset,content_hash,extraction_method)
   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
   (key,company_id,row['id'],v['field'],v['quote'],v['start_offset'],v['end_offset'],v['content_hash'],VERSION))
 materialize_profile(conn,company_id,name)
 return values

def materialize_profile(conn,company_id,name):
 """Only explicit company-subject phrases become structured source disclosures."""
 rows=conn.execute('''SELECT p.* FROM wechat_agent_business.company_profile_evidence p
 JOIN articles a ON a.id=p.article_id AND a.content_hash=p.content_hash
 WHERE p.company_id=%s ORDER BY p.created_at,p.evidence_id''',(company_id,)).fetchall()
 fields={k:[] for k in (*('team','product','ai_track','founded_at','headquarters_city','registered_city','founder_names','cofounder_names','company_lifecycle'),*TECHNICAL_PATTERNS)};subject=re.escape(name)
 for row in rows:
  quote=row['quote'];found=[]
  if row['field_name']=='team':
   for field,value in founder_attributes(name,quote):
    found.extend([(field,value),('team',value)])
  if row['field_name']=='product':
   if name in quote:
    m=re.search(r'主营业务包括\s*([^,，。]{4,180})',quote)
    if m:found.append(('product',m[1].strip()))
   for m in re.finditer(subject+r'\s*(?:采用|推出|发布|已经形成)\s*([^。]{4,220})',quote):found.append(('product',m[1].strip()))
  if row['field_name']=='ai_track':
   m=re.search(r'(制造业AI|AI营销|大模型|脑机接口|具身智能|机器人|AI自进化)(?:科技)?(?:公司|创企|企业)\s*'+subject,quote,re.I)
   if m:found.append(('ai_track',m[1]))
   for claim in claims(name,quote):found.append(('ai_track',claim['value']))
  for field,value in literal_attributes(name,quote):
   if row['field_name']==field:found.append((field,value))
  for field,value in technical_attributes(name,quote):
   if row['field_name']==field:found.append((field,value))
  if row['field_name']=='company_lifecycle':found.extend(lifecycle_attributes(name,quote))
  for field,value in found:
   if any(x['value']==value and x['evidence_id']==row['evidence_id'] for x in fields[field]):continue
   fields[field].append({'value':value,'evidence_id':row['evidence_id'],'article_id':row['article_id'],
     'quote':quote,'verification_status':'SOURCE_OBSERVATION' if field in TECHNICAL_PATTERNS else 'SOURCE_REPORTED','extraction_method':'explicit-company-subject-3'})
 flattened={k:'；'.join(dict.fromkeys(x['value'] for x in v)) or None for k,v in fields.items()}
 attributes={};conflicts={}
 for field in ('founded_at','headquarters_city','registered_city'):
  values=list(dict.fromkeys(x['value'] for x in fields[field]))
  if len(values)==1:attributes[field]=values[0]
  elif values:conflicts[field]=values
 current=conn.execute('SELECT profile FROM wechat_agent_business.companies WHERE company_id=%s',(company_id,)).fetchone()['profile'] or {}
 # Preserve externally supplied values; disagreements remain visible evidence.
 for field in list(attributes):
  if current.get(field) and current[field]!=attributes[field]:
   conflicts[field]=list(dict.fromkeys([current[field],attributes.pop(field)]))
 attributes['literal_attribute_conflicts']=conflicts
 lifecycle_values={v['value'] for v in fields['company_lifecycle']}
 if lifecycle_values:attributes['company_lifecycle']='LISTED_SOURCE_REPORTED' if 'LISTED_SOURCE_REPORTED' in lifecycle_values else 'IPO_APPLICATION_REPORTED'
 for field in ('founder_names','cofounder_names'):
  attributes[field]=list(dict.fromkeys(v['value'] for v in fields[field]))
 conn.execute('''UPDATE wechat_agent_business.companies SET
 team=CASE WHEN team IS NULL OR profile ? 'structured_field_evidence' THEN %s ELSE team END,
 product=CASE WHEN product IS NULL OR profile ? 'structured_field_evidence' THEN %s ELSE product END,
 ai_track=CASE WHEN ai_track IS NULL OR profile ? 'structured_field_evidence' THEN %s ELSE ai_track END,
 profile=profile || %s WHERE company_id=%s''',
 (flattened['team'],flattened['product'],flattened['ai_track'],Jsonb({**attributes,'structured_field_evidence':fields,'ai_relevance':{'status':'SOURCE_REPORTED' if any(ai_statement(name,r['quote']) for r in rows) else 'PENDING','method':SECTOR_METHOD,'evidence':[{'evidence_id':r['evidence_id'],'article_id':r['article_id'],'quote':r['quote']} for r in rows if ai_statement(name,r['quote'])]}}),company_id))
 from wechat_company_sector import persist_assignment
 persist_assignment(conn,company_id)
 return fields

"""Company-bound source descriptions, never whole-article topic inference."""
import re
VERSION='company-bound-sector-6'
TRACKS={
 'embodied':r'具身智能|人形机器人|机器人|物理\s*AI|自动驾驶|无人驾驶|具身大脑|灵巧手|Physical\s*(?:AI|AGI)|无人配送车|通用飞行AI',
 'science':r'AI\s*for\s*Science|AI\s*制药|人工智能药物研发|AI\s*蛋白质设计|科学智能|AI\s*驱动蛋白质|AI\s*生物技术|设计分子的AI模型|AI原生\s*TechBio',
 'agent':r'AI\s*Agent|Personal\s*Agent|Agent\s*Harness|自进化AI|AI自进化|递归自我改进|(?<![A-Za-z])RSI(?![A-Za-z])|企业级智能体|智能体|AI助理',
 'models':r'基础大模型|大模型|基础模型|多模态模型|世界模型',
 'infrastructure':r'AI\s*芯片|人工智能芯片|AI云计算|AI算力|AI推理基础设施|AI\s*基础设施|人工智能基础设施|算力芯片|端侧AI推理|端侧推理基础设施|AI\s*数据中心|AI训练与评测|AI\s*训练数据|AI\s*数据服务|AI\s*Token生产',
 'devtools':r'AI编程|AI开发工具|AI\s*Coding|LLM应用开发',
 'enterprise':r'企业(?:级)?\s*AI(?:应用)?(?!编程|开发工具|芯片|智能体|机器人|模型|数据)|AI安全|AI\s*营销|AI\s*客服|AI跨境采购',
 'vertical':r'医疗AI|金融AI|教育AI|法律AI|制造业AI|工业AI|AI\s*音乐|AI影视|AI约会|AI母婴|涉医法务AI|脑机接口|超声脑机|AI\s*(?:互动娱乐|体育|宠物|视觉交互|3D)',
}
from pathlib import Path as _TaxPath
import importlib.util as _tax_util
_tax_file=_TaxPath(__file__).resolve().parents[1]/'shared_company_taxonomy.py'
_tax_spec=_tax_util.spec_from_file_location('yanxu_shared_company_taxonomy',_tax_file)
_taxonomy=_tax_util.module_from_spec(_tax_spec);_tax_spec.loader.exec_module(_taxonomy)
LABELS=_taxonomy.LABELS
TAXONOMY_VERSION=_taxonomy.VERSION
def claims(name,quote):
 if name.strip() in {'披露','对外','同步','近日','近期','宣布','完成','获得','公司','企业','成立数月','不到半年又'}:return []
 # A category immediately modifying the target company is usable evidence.
 # Product comparisons, founders' past employers and clients are not.
 target=re.escape(name);out=[]
 name_end=r'(?=[」”\"（(\s，,。；;]|宣布|官宣|完成|获得|近日|近期|日前|已|融资|$)'
 for sector,pattern in TRACKS.items():
  prefix=rf'(?P<descriptor>{pattern})(?:科技|技术|创业|初创|服务)?(?:公司|企业|创企|厂商)\s*[「“]?{target}{name_end}'
  suffix=rf'{target}\s*(?:是一家|是一家专注于|主营|专注于|致力于)(?P<descriptor>{pattern})(?:研发|技术|业务|领域|服务|产品|[，,。])'
  for m in re.finditer(prefix+'|'+suffix.replace('(?P<descriptor>','(?:'),quote,re.I):
   if re.search(r'并非|不是|不属于',quote[max(0,m.start()-8):m.start()]):continue
   role='BUSINESS_ACTIVITY' if m.group().startswith(name) and re.search(r'主营|专注|致力于',m.group()) else ('COMPANY_DEFINITION' if m.group().startswith(name) else 'CATEGORY_LABEL')
   out.append({'sector':sector,'value':LABELS[sector],'evidence_text':m.group(),'method':VERSION,'evidence_role':role})
 # Explicit company definitions can contain attributes before the sector name.
 # Stop at the company-type noun, so customers and downstream uses cannot vote.
 founding=r'(?:成立于[^，,。；;]{1,35}[，,]\s*)?(?:注册地位于[^，,。；;]{1,30}[，,]\s*)?'
 definition=rf'{target}\s*{founding}(?:是一家|是一套|是|为)(?P<body>[^。；;！？\n]{{2,120}}?)(?:公司|企业|厂商|服务商|供应商|提供商|平台)[，,。；;\s]'
 prefix_definition=rf'(?P<body>[^，,。；;！？\n]{{2,60}}?)(?:公司|企业|厂商|服务商|供应商|提供商)\s*[「“\"]?{target}(?=[」”\"（(，,。；;\s]|宣布|完成|获得|$)'
 activity=rf'{target}\s*{founding}(?:专注(?:于|做|打造)?|致力于(?:打造|研发|开发)?|主营(?:业务为|业务是)?|聚焦(?:于)?|(?:自身)?定位为)(?P<body>[^，,。；;！？\n]{{2,100}}(?:[，,]\s*为(?:用户|客户)提供[^。；;！？\n]{{2,100}})?)(?=[，,。；;！？\n]|$)'
 offering=rf'{target}\s*(?:正式)?(?:开源|推出|发布)(?P<body>[^，,。；;！？\n]{{2,100}})(?=[，,。；;！？\n]|$)'
 for pattern in (definition,prefix_definition,activity,offering):
  for match in re.finditer(pattern,quote,re.I):
   body=match['body']
   if pattern==prefix_definition:
    boundaries=list(re.finditer(r'预测|调用量|领跑|公布|消息|据报|将于|订阅|收购|融资|完成|扩大|担任|上线|毁灭|驳斥',body))
    if boundaries:body=body[boundaries[-1].end():].strip()
   role='BUSINESS_ACTIVITY' if pattern==activity else ('COMPANY_DEFINITION' if pattern==definition else ('PRODUCT_OFFERING' if pattern==offering else 'CATEGORY_LABEL'))
   if re.search(r'客户|合作|曾任|前雇主|希望|计划|未来|并非|不是|不属于|不做|不研发|投资于|投资了|被投',body):continue
   # A model/robotics chip vendor sells infrastructure, not a foundation model
   # or a robot. Preserve the descriptive span as the classification evidence.
   chip=bool(re.search(r'芯片|CPU|GPU|处理器',body,re.I) and re.search(r'AI|人工智能|大模型|智能体|具身|算力',body,re.I))
   if chip:
    out.append({'sector':'infrastructure','value':LABELS['infrastructure'],'evidence_text':match.group(),'method':VERSION,'evidence_role':role})
    continue
   science_model=bool(re.search(r'生命系统|蛋白质|分子|药物|材料发现|科学研发|科研自动化|自动化实验室',body) and re.search(r'AI|人工智能|模型',body,re.I))
   if science_model:
    out.append({'sector':'science','value':LABELS['science'],'evidence_text':match.group(),'method':VERSION,'evidence_role':role})
    continue
   for sector,sector_pattern in TRACKS.items():
    if re.search(sector_pattern,body,re.I):
     out.append({'sector':sector,'value':LABELS[sector],'evidence_text':match.group(),'method':VERSION,'evidence_role':role})
 return [x for x in out if not (x['sector']=='agent' and any(y['sector']=='devtools' and x['evidence_text'] in y['evidence_text'] and x['evidence_role']==y['evidence_role'] for y in out))]
def ai_statement(name,quote):
 if claims(name,quote):return True
 return bool(re.search(r'(?:AI|人工智能)(?:创业|初创|科技)?(?:公司|企业|创企)\s*[「“]?'+re.escape(name)+r'(?![A-Za-z0-9])',quote,re.I))

def persist_assignment(conn,company_id):
 """Assign one supported sector in the company transaction; conflicts stay explicit.

 Only evidence belonging to the current article version is admissible. Historical
 assignments are retained in the audit log, never treated as fresh evidence.
 """
 from psycopg.types.json import Jsonb
 company=conn.execute('SELECT * FROM wechat_agent_business.companies WHERE company_id=%s FOR UPDATE',(company_id,)).fetchone()
 rows=conn.execute('''SELECT p.*,a.document,a.url FROM wechat_agent_business.company_profile_evidence p
 JOIN articles a ON a.id=p.article_id AND a.content_hash=p.content_hash
 WHERE p.company_id=%s ORDER BY p.evidence_id''',(company_id,)).fetchall()
 observations=[];seen=set();valid_rows=[]
 for row in rows:
  text=(row['document'] or {}).get('markdown','')
  if text[row['start_offset']:row['end_offset']]!=row['quote']:continue
  valid_rows.append(row)
  for claim in claims(company['standard_name'],row['quote']):
   key=(claim['sector'],claim.get('evidence_role'),row['article_id'],row['start_offset'])
   if key in seen:continue
   seen.add(key)
   observations.append({**claim,'article_id':row['article_id'],'evidence_id':row['evidence_id'],
    'quote':row['quote'],'source_url':row['url'],'start_offset':row['start_offset'],
    'end_offset':row['end_offset'],'content_hash':row['content_hash']})
 sectors=sorted({x['sector'] for x in observations})
 weights={'BUSINESS_ACTIVITY':3,'COMPANY_DEFINITION':2,'CATEGORY_LABEL':1}
 highest=max((weights.get(x.get('evidence_role'),1) for x in observations),default=0)
 primary_candidates=sorted({x['sector'] for x in observations if weights.get(x.get('evidence_role'),1)==highest})
 sector=primary_candidates[0] if len(primary_candidates)==1 else None
 status='SOURCE_REPORTED' if sector else 'PRIMARY_SECTOR_PENDING'
 reason=('PRIMARY_BY_EXPLICIT_BUSINESS_DESCRIPTION' if len(sectors)>1 else 'UNIQUE_COMPANY_BOUND_EVIDENCE') if sector else ('CONFLICTING_COMPANY_ACTIVITIES' if sectors else 'NO_CURRENT_COMPANY_BOUND_EVIDENCE')
 evidence={'method':VERSION,'observations':observations,'candidate_sectors':sectors,'primary_candidates':primary_candidates,'reason':reason,'selection_rule':'explicit_business_activity_then_definition_then_generic_category'}
 matching={'method':VERSION,'status':'READY' if sector else 'REVIEW_REQUIRED','reason':reason,'primary_sector':sector}
 old={k:company.get(k) for k in ('primary_sector','sector_status','sector_evidence')}
 new={'primary_sector':sector,'sector_status':status,'sector_evidence':evidence}
 if old!=new:
  conn.execute('''INSERT INTO wechat_agent_business.company_sector_audit(company_id,old_value,new_value,method)
   VALUES(%s,%s,%s,%s)''',(company_id,Jsonb(old),Jsonb(new),VERSION))
  conn.execute('UPDATE wechat_agent_business.companies SET primary_sector=%s,sector_status=%s,sector_evidence=%s WHERE company_id=%s',
   (sector,status,Jsonb(evidence),company_id))
 profile_update={'primary_sector_assignment':matching}
 current_ai=(company.get('profile') or {}).get('ai_relevance') or {}
 if sector and current_ai.get('status') in (None,'PENDING','SOURCE_REPORTED'):
  profile_update['ai_relevance']={'status':'SOURCE_REPORTED','method':VERSION,'evidence':observations}
 elif not sector and str(current_ai.get('method','')).startswith('company-bound-sector'):
  generic=[{'article_id':r['article_id'],'evidence_id':r['evidence_id'],'quote':r['quote']} for r in valid_rows if ai_statement(company['standard_name'],r['quote'])]
  profile_update['ai_relevance']={'status':'SOURCE_REPORTED' if generic else 'PENDING','method':VERSION,'evidence':generic}
 conn.execute('UPDATE wechat_agent_business.companies SET profile=profile || %s WHERE company_id=%s AND NOT profile @> %s',
  (Jsonb(profile_update),company_id,Jsonb(profile_update)))
 return {'company_id':company_id,'primary_sector':sector,'status':status,'reason':reason}


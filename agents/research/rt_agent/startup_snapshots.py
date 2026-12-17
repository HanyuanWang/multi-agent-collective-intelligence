"""Refresh research views from reviewed relationships and existing master data."""
import hashlib,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]/'data/service'
PROJECT=Path(r'D:\YanXu\investment-agent\research-technology')
sys.path[:0]=[str(PROJECT.parent/'.local-deps'),str(PROJECT)]
from dotenv import load_dotenv
load_dotenv(PROJECT/'.env')
from rt_agent import store
from psycopg.types.json import Jsonb

def main():
 with store.connection() as c:
  links=c.execute("SELECT * FROM research_company_registry_links WHERE verification_status='confirmed'").fetchall()
  crosswalks=c.execute("SELECT company_id,external_id FROM research_company_external_ids WHERE source_namespace='wechat_agent_business.companies' AND verification_status='confirmed'").fetchall()
 sys.path.insert(0,str(PROJECT.parent/'wechat-intelligence'))
 import wi_db
 with wi_db.connection() as shared:
  shared.execute('SET TRANSACTION READ ONLY')
  shared.execute("SET LOCAL statement_timeout='5s'")
  masters={str(x['id']):x for x in shared.execute('SELECT * FROM public.companies WHERE id=ANY(%s)',([r['company_id'] for r in links],)).fetchall()}
 # Fetch once, outside the research write transaction, using reviewed IDs only.
 from rt_agent.startup_financing import read_financing,financing_summary
 all_financing=read_financing([x['external_id'] for x in crosswalks])
 count=0
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='10s'")
  links=c.execute("SELECT * FROM research_company_registry_links WHERE verification_status='confirmed'").fetchall()
  for link in links:
   cid=link['company_id'];master=masters.get(cid)
   if not master:continue
   founders=c.execute('''SELECT r.*,a.name,a.research_topics FROM confirmed_research_startup_relationships r
    JOIN author_profiles a USING(author_id) WHERE r.company_id=%s ORDER BY a.name''',(cid,)).fetchall()
   if not founders:continue
   products=[];evidence=[];institutions=[];observations=[]
   for f in founders:
    af=c.execute('''SELECT f.value,f.verification_status,e.source_url,e.quote FROM author_facts f
     JOIN author_evidence e USING(evidence_id) WHERE f.author_id=%s AND f.kind='affiliation' ''',(f['author_id'],)).fetchall()
    for a in af:
     name=a['value'].get('name') or a['value'].get('institution')
     if name and name not in institutions:institutions.append(name)
     evidence.append({'title':'学者机构来源','url':a['source_url'],'note':a['quote'],'status':a['verification_status']})
    observations.extend(c.execute('''SELECT field_name,field_value,source_url,verification_status FROM author_field_observations
     WHERE author_id=%s AND (field_name LIKE 'education.%%' OR field_name LIKE 'employment.%%') ORDER BY field_name''',(f['author_id'],)).fetchall())
    v=(f['details'] or {}).get('original_value',{})
    for product in v.get('related_products') or []:
     if product not in products:products.append(product)
    evidence.append({'title':f['name']+' · 创始关系','url':f['evidence_url'],'note':f['relationship_evidence'],'evidence_id':str(f['evidence_id']),'status':'confirmed'})
    if products and v.get('product_source_url'):
     evidence.append({'title':'企业公开产品资料','url':v['product_source_url'],'note':'；'.join(v.get('related_products') or []),'status':'source_supported'})
   document={'company_name':master['name'],'legal_name':master.get('legal_name'),
    'official_website':master.get('website'),'company_id':cid,'primary_sector':None,
    'sector_status':'PRIMARY_SECTOR_PENDING','core_product':'；'.join(products) or None,
    'founders':[{'author_id':str(f['author_id']),'name':f['name']} for f in {str(x['author_id']):x for x in founders}.values()],
    'founders_text':' '.join(f['name'] for f in {str(x['author_id']):x for x in founders}.values()),'institutions_text':'；'.join(institutions),
    'founder_background_observations':observations,
    'research_topics':sorted({t for f in founders for t in f.get('research_topics',[])}),
    'research_topics_scope':'创始学者研究方向，不作为企业赛道依据',
    'financing_status':'unmapped','evidence_items':evidence,'verification_status':'创始关系已确认；其他字段按来源状态展示'}
   external_ids={str(x['external_id']) for x in crosswalks if x['company_id']==cid}
   if external_ids:
    company_financing=dict(all_financing)
    company_financing['events']=[e for e in all_financing['events'] if str(e['company_id']) in external_ids]
    if company_financing['status']=='available' and not company_financing['events']:company_financing['status']='no_public_evidence'
   else:company_financing={'status':'unmapped','events':[],'reason':'共享融资公司映射待核实'}
   document.update(financing_summary(company_financing))
   outputs=c.execute('''SELECT title,source_url,relationship_type FROM company_research_outputs WHERE company_id=%s
    ORDER BY CASE WHEN relationship_type IN ('COMPANY_REFERENCED','DIRECT_TECH_TRANSFER') THEN 0 ELSE 1 END,title LIMIT 3''',(cid,)).fetchall()
   document['representative_outputs']=outputs
   document['representative_output']='；'.join(x['title'] for x in outputs) or None
   document['representative_output_note']='关联类型以详情为准；创始人研究不计为企业技术资产。'
   reference_count=c.execute("SELECT count(*) n FROM company_research_outputs WHERE company_id=%s AND relationship_type IN ('COMPANY_REFERENCED','DIRECT_TECH_TRANSFER') AND verification_status<>'needs_review'",(cid,)).fetchone()['n']
   team_names=list(dict.fromkeys(f['name'] for f in founders))
   document['competitiveness_facts']=[{'type':'founder_identity','value':'官方来源确认的创始学者：'+'、'.join(team_names),
    'evidence_items':[{'title':f['name']+'创始关系','url':f['evidence_url'],'quote':f['relationship_evidence']} for f in founders],
    'limitation':'身份与角色事实，不推断技术领先或投资回报。'}]
   if reference_count:
    document['competitiveness_facts'].append({'type':'company_referenced_outputs','value':'有明确企业引用或转化关联的成果：'+str(reference_count)+'项',
     'source':'company_research_outputs','limitation':'具体关联类型见成果条目；不据此认定产权、收入或独立复现。'})
   document['competitiveness_summary']='；'.join(x['value'] for x in document['competitiveness_facts'])
   basic=(master.get('details') or {}).get('research_company_fields',{})
   document['basic_field_evidence']={}
   for field in ('founded_at','founded_year','registered_city','headquarters_city','company_status','credit_code'):
    observation=basic.get(field)
    if observation and observation.get('source_url') and observation.get('value') is not None:
     document[field]=observation['value']
     document['basic_field_evidence'][field]=observation
   if document.get('founded_year') and not document.get('founded_at'):
    document['founded_at']=str(document['founded_year'])
    document['founded_date_precision']='year'
    document['basic_field_evidence']['founded_at']=basic['founded_year']
   document['city']=document.get('headquarters_city') or document.get('registered_city')
   description=(master.get('details') or {}).get('research_company_description')
   if description:
    document['company_description']=description['value']
    document['company_description_evidence']=description
    evidence.append({'title':'主营业务来源（企业自述）','url':description['source_url'],'note':description['evidence_quote'],'status':description['verification_status']})
   technology=c.execute('SELECT core_product FROM company_technology_profiles WHERE company_id=%s',(cid,)).fetchone()
   if technology and technology['core_product']:
    product=technology['core_product']
    if isinstance(product,dict) and product.get('value'):
     value=product['value']
     document['core_product']='；'.join(map(str,value)) if isinstance(value,list) else str(value)
     document['core_product_evidence']=product
     evidence.append({'title':'核心产品来源','url':product.get('source_url'),'note':document['core_product'],'status':product.get('verification_status')})
   from rt_agent.startup_sectors import effective_sector
   sector=effective_sector(c,cid)
   if sector:
    document.update(primary_sector=sector['primary_sector'],primary_sector_label=sector['sector_label'],sector_status=sector['classification_status'],sector_evidence=dict(sector))
    evidence.append({'title':'主赛道分类依据','url':sector['source_url'],'note':sector['evidence_quote'],'status':sector['classification_status']})
   # Metadata cache is a derived view, not a new company or financing master.
   serialized=json.dumps(document,ensure_ascii=False,sort_keys=True,default=str)
   document=json.loads(serialized)
   revision=hashlib.sha256(serialized.encode()).hexdigest()
   r=c.execute('''INSERT INTO research_startup_snapshots(company_id,document,source_revision)
    VALUES(%s,%s,%s) ON CONFLICT(company_id) DO UPDATE SET document=excluded.document,
    source_revision=excluded.source_revision,updated_at=now()
    WHERE research_startup_snapshots.source_revision<>excluded.source_revision RETURNING company_id''',(cid,Jsonb(document),revision)).fetchone()
   count+=bool(r)
 return count

import time
from datetime import datetime,timezone
_last_attempt=None
def refresh_if_due(interval=300):
 global _last_attempt
 now=time.monotonic()
 if _last_attempt is not None and now-_last_attempt<interval:return None
 _last_attempt=now
 report={'checked_at':datetime.now(timezone.utc).isoformat(),'model_calls':0,'external_web_calls':0}
 try:
  report.update(status='completed',changed_snapshots=main())
 except Exception as exc:
  # Driver messages can include connection details; retain only exception type.
  report.update(status='failed',error_type=type(exc).__name__)
 ROOT.mkdir(parents=True,exist_ok=True)
 temporary=ROOT/'startup-snapshot-status.tmp'
 temporary.write_text(json.dumps(report),encoding='utf-8')
 temporary.replace(ROOT/'startup-snapshot-status.json')
 return report

"""Bounded local change detection; no network or model calls."""
import hashlib,json,uuid
from datetime import datetime,timezone
from psycopg.types.json import Jsonb
from . import store

def drain(limit=20):
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='4s'")
  c.execute("SET LOCAL lock_timeout='1s'")
  if not c.execute("SELECT pg_try_advisory_xact_lock(hashtext('startup-incremental')) locked").fetchone()['locked']:return 0
  rows=c.execute('''SELECT f.*,e.source_url,e.quote,e.source_review_status,r.relationship_id,r.details old_details,r.evidence_id old_evidence,
   r.relationship_evidence old_quote,r.evidence_url old_url
   FROM author_facts f JOIN author_evidence e USING(evidence_id)
   LEFT JOIN scholar_company_relationships r ON r.source_fact_id=f.fact_id
   WHERE f.kind='company' AND (r.relationship_id IS NULL OR f.updated_at>r.updated_at OR e.checked_at>r.updated_at)
   ORDER BY f.updated_at,f.fact_id LIMIT %s''',(limit,)).fetchall()
  changed=0
  for f in rows:
   same=f['relationship_id'] and f['old_evidence']==f['evidence_id'] and (f['old_details'] or {}).get('original_value')==f['value'] and f['old_quote']==f['quote'] and f['old_url']==f['source_url'] and f['source_review_status']!='rejected'
   if same:
    c.execute('UPDATE scholar_company_relationships SET updated_at=now() WHERE relationship_id=%s',(f['relationship_id'],));continue
   role=str(f['value'].get('relationship_type','UNKNOWN'));key=role.lower()
   related={'employee','confirmed_employee','advisor','confirmed_advisor','research_collaborator','core_technical_member','confirmed_director'}
   status='STARTUP_RELATED' if key in related else 'NO_STARTUP_EVIDENCE' if key=='unknown' else 'STARTUP_CANDIDATE'
   rid=f['relationship_id'] or uuid.uuid5(uuid.NAMESPACE_URL,'yanxu:startup-relationship:'+str(f['fact_id']))
   reason='新增或变化的企业关系需核验人物、公司主体与创始角色；未自动沿用旧确认结论。'
   details={'company_name':f['value'].get('name'),'original_value':f['value'],'reasons':[reason]}
   c.execute('''INSERT INTO scholar_company_relationships(relationship_id,author_id,source_fact_id,relationship_type,startup_status,relationship_evidence,evidence_id,evidence_url,verification_status,details)
    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s)
    ON CONFLICT(source_fact_id) DO UPDATE SET relationship_type=excluded.relationship_type,startup_status=excluded.startup_status,
    relationship_evidence=excluded.relationship_evidence,evidence_id=excluded.evidence_id,evidence_url=excluded.evidence_url,
    verification_status='pending',verified_at=NULL,details=excluded.details,updated_at=now()''',
    (rid,f['author_id'],f['fact_id'],role,status,f['quote'],f['evidence_id'],f['source_url'],Jsonb(details)))
   digest=hashlib.sha256(json.dumps({'value':f['value'],'evidence':str(f['evidence_id'])},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
   c.execute('''INSERT INTO scholar_startup_verification_logs(source_fact_id,relationship_id,rule_version,source_hash,decision,reasons)
    VALUES(%s,%s,'incremental-v1',%s,%s,%s) ON CONFLICT(source_fact_id,rule_version,source_hash) DO NOTHING''',(f['fact_id'],rid,digest,status,Jsonb([reason])))
   changed+=1
  works=c.execute('''SELECT DISTINCT r.company_id,w.author_id,w.work_key,w.metadata,w.evidence_ids,w.updated_at
   FROM confirmed_research_startup_relationships r JOIN author_external_works w USING(author_id)
   LEFT JOIN company_research_outputs o ON o.company_id=r.company_id AND o.output_type='paper'
    AND o.output_key=w.work_key AND o.relationship_type='FOUNDER_RESEARCH'
   WHERE w.binding_status='confirmed' AND (o.association_id IS NULL OR w.updated_at>o.updated_at)
   ORDER BY w.updated_at,w.work_key LIMIT %s''',(limit,)).fetchall()
  for w in works:
   m=w['metadata'];title=m.get('title')
   if not title:continue
   aid=uuid.uuid5(uuid.NAMESPACE_URL,'yanxu:founder-research:'+w['company_id']+':'+w['work_key'])
   details={'publication_status':m.get('publication_status','unverified'),'doi':m.get('doi'),'arxiv_id':m.get('arxiv_id'),
    'year':m.get('publication_year') or m.get('year'),'notice':'作者研究关联；未确认企业采用、知识产权归属或成果转化。'}
   c.execute('''INSERT INTO company_research_outputs(association_id,company_id,author_id,output_type,output_key,title,source_url,relationship_type,evidence_ids,verification_status,details)
    VALUES(%s,%s,%s,'paper',%s,%s,%s,'FOUNDER_RESEARCH',%s,'source_supported',%s)
    ON CONFLICT(company_id,output_type,output_key,relationship_type) DO UPDATE SET title=excluded.title,source_url=excluded.source_url,
    evidence_ids=excluded.evidence_ids,verification_status=excluded.verification_status,details=excluded.details,updated_at=now()''',
    (aid,w['company_id'],w['author_id'],w['work_key'],title,m.get('source_url'),w['evidence_ids'],Jsonb(details)))
   changed+=1
  assets=c.execute('''SELECT DISTINCT r.company_id,f.author_id,f.fact_id,f.value,f.evidence_id,f.updated_at
   FROM confirmed_research_startup_relationships r JOIN author_facts f USING(author_id)
   LEFT JOIN company_research_outputs o ON o.company_id=r.company_id AND o.output_key='asset:'||(f.value->>'url')
    AND o.relationship_type='FOUNDER_RESEARCH'
   WHERE f.kind='asset' AND f.verification_status<>'needs_review' AND coalesce(f.value->>'url','')<>''
    AND (o.association_id IS NULL OR f.updated_at>o.updated_at OR o.details->>'source_fact_id' IS NULL)
   ORDER BY f.updated_at,f.fact_id LIMIT %s''',(limit,)).fetchall()
  for asset in assets:
   m=asset['value'];url=m['url'];key='asset:'+url
   aid=uuid.uuid5(uuid.NAMESPACE_URL,'yanxu:founder-research:'+asset['company_id']+':'+key)
   details={'source_fact_id':str(asset['fact_id']),'original_relationship':m.get('relationship_type'),
    'contributor_role':m.get('contributor_role'),'notice':'作者相关成果；未确认企业采用或资产归属。'}
   c.execute('''INSERT INTO company_research_outputs(association_id,company_id,author_id,output_type,output_key,title,source_url,relationship_type,evidence_ids,verification_status,details)
    VALUES(%s,%s,%s,%s,%s,%s,%s,'FOUNDER_RESEARCH',%s,'source_supported',%s)
    ON CONFLICT(company_id,output_type,output_key,relationship_type) DO UPDATE SET title=excluded.title,source_url=excluded.source_url,
    evidence_ids=excluded.evidence_ids,verification_status=excluded.verification_status,details=excluded.details,updated_at=now()''',
    (aid,asset['company_id'],asset['author_id'],m.get('asset_type','project'),key,m.get('name') or url,url,[asset['evidence_id']],Jsonb(details)))
   changed+=1
  withdrawn=c.execute('''UPDATE company_research_outputs o SET verification_status='needs_review',updated_at=now()
   FROM author_external_works w WHERE o.author_id=w.author_id AND o.output_key=w.work_key
   AND o.relationship_type='FOUNDER_RESEARCH' AND o.output_type='paper'
   AND w.binding_status<>'confirmed' AND o.verification_status<>'needs_review' RETURNING o.association_id''').fetchall()
  changed+=len(withdrawn)
  invalidated=c.execute('''UPDATE company_research_outputs SET verification_status='needs_review',updated_at=now()
   WHERE association_id IN (SELECT o.association_id FROM company_research_outputs o WHERE o.verification_status<>'needs_review' AND (
    EXISTS(SELECT 1 FROM author_evidence e WHERE e.evidence_id=ANY(o.evidence_ids) AND e.source_review_status='rejected')
    OR (o.relationship_type='FOUNDER_RESEARCH' AND o.author_id IS NOT NULL AND NOT EXISTS(
     SELECT 1 FROM confirmed_research_startup_relationships r WHERE r.author_id=o.author_id AND r.company_id=o.company_id))
    OR EXISTS(SELECT 1 FROM author_facts f WHERE f.fact_id::text=o.details->>'source_fact_id'
     AND (f.verification_status='needs_review' OR coalesce(f.value->>'url','')<>o.source_url)))
    ORDER BY o.association_id LIMIT %s) RETURNING association_id''',(limit,)).fetchall()
  changed+=len(invalidated)
  status={'checked_at':datetime.now(timezone.utc).isoformat(),'relation_rows_checked':len(rows),
   'paper_rows_checked':len(works),'withdrawn_paper_bindings':len(withdrawn),'changed':changed,
   'asset_rows_checked':len(assets),'invalidated_output_links':len(invalidated),
   'network_calls':0,'model_calls':0,'status':'completed'}
 # connection() commits on successful exit. Never advertise an uncommitted run.
 publish_status(status)
 return changed

def publish_status(status):
 directory=store.ROOT/'data/service'
 temporary=directory/('startup-incremental-status-'+uuid.uuid4().hex+'.tmp')
 temporary.write_text(json.dumps(status),encoding='utf-8')
 temporary.replace(directory/'startup-incremental-status.json')

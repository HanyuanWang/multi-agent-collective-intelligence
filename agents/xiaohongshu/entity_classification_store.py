"""Additive classification layer; preserves original company IDs and evidence."""
import json,hashlib,re,datetime
from pathlib import Path
import pg_store as s
from entity_classification_rules import primary_sector,SECTORS,VERSION

def migrate(c):
 sectors=','.join("'"+v+"'" for v in (*SECTORS,'PRIMARY_SECTOR_PENDING'))
 c.execute('''CREATE TABLE IF NOT EXISTS entity_company_classifications(
 company_id uuid PRIMARY KEY REFERENCES companies(id),primary_sector text NOT NULL CHECK(primary_sector IN ('''+sectors+''')),
 technology_tags jsonb NOT NULL,input_hash text NOT NULL,data jsonb NOT NULL,updated_at timestamptz NOT NULL DEFAULT now());
 CREATE TABLE IF NOT EXISTS entity_classification_revisions(id bigserial PRIMARY KEY,company_id uuid REFERENCES companies(id),old_value jsonb,new_value jsonb,changed_at timestamptz DEFAULT now());''')

def attributed_sentences(text,names):
 # A company name somewhere in a paragraph does not establish the subject.
 for m in re.finditer(r'[^\n。！？]+',text or ''):
  sentence=m.group()
  for name in names:
   if not name or len(name)<2:continue
   pattern=r'(?:^|[，；;：:])\s*'+re.escape(name)+r'(?:公司|团队)?\s*(?:是一家|是专注|主营|专注|致力于|研发|开发|推出|发布|打造|提供|核心产品|主要产品)'
   if re.search(pattern,sentence,re.I):
    yield m.start(),m.end(),sentence
    break

def run():
 report={'new_or_changed':0,'cached':0,'classification_counts':{},'errors':[]}
 with s.db() as c:
  migrate(c)
  companies=c.execute('select id,name,status,merged_into from companies').fetchall()
  byid={x['id']:x for x in companies};canonical={}
  for row in companies:
   key=row['id'];seen=set()
   while key in byid and byid[key]['merged_into']:
    if key in seen:raise RuntimeError('Existing company merge cycle')
    seen.add(key);key=byid[key]['merged_into']
   canonical[row['id']]=key
  for company in companies:
   cid=company['id']
   if company['merged_into'] or company['status']=='extraction_rejected':continue
   ids=[k for k,v in canonical.items() if v==cid]
   aliases=c.execute('select alias from company_aliases where company_id=ANY(%s) and verified=true',(ids,)).fetchall()
   names=list(dict.fromkeys([company['name']]+[x['alias'] for x in aliases]))
   notes=c.execute('''select distinct n.note_id,n.body,n.original_url from raw_notes n where n.note_id in
    (select note_id from note_company_mentions where company_id=ANY(%s)
     union select l.note_id from venture_project_links l join venture_projects p using(project_id) where p.company_id=ANY(%s)) order by n.note_id''',(ids,ids)).fetchall()
   evidence=[];sources=[]
   # Product descriptions have an explicit company heading and their own
   # exact source position; do not manufacture a company-prefixed quotation.
   product_rows=c.execute("select evidence from entity_named_mentions where company_id=ANY(%s) and entity_type='PRODUCT' and status='SOURCE_PRODUCT_DISCLOSURE' order by id",(ids,)).fetchall()
   for product in product_rows:
    e=product['evidence']
    from entity_people_store import valid_evidence
    checked=valid_evidence(c,e,e['note_id'])
    ctx=e.get('company_context')
    context=valid_evidence(c,{**e,**ctx},e['note_id']) if ctx else None
    if checked and context and e.get('subject_attributed'):evidence.append(checked)
   for n in notes:
    sources.append({'note_id':n['note_id'],'url':n['original_url']})
    for start,end,text in attributed_sentences(n['body'],names):
     evidence.append({'note_id':n['note_id'],'type':'NOTE_TEXT','text':text,'start':start,'end':end,'subject_attributed':True,'attribution':'explicit_company_business_predicate'})
    images=c.execute("select e.evidence_id,e.image_id,e.evidence_text,e.evidence_bbox,a.image_index from image_evidence e join image_assets a using(image_id) where a.note_id=%s and e.evidence_type='IMAGE_OCR' order by a.image_index,e.reading_order",(n['note_id'],)).fetchall()
    for im in images:
     for start,end,text in attributed_sentences(im['evidence_text'],names):
      evidence.append({'note_id':n['note_id'],'type':'IMAGE_OCR','text':text,'start':start,'end':end,'evidence_id':str(im['evidence_id']),'image_id':str(im['image_id']),'image_index':im['image_index'],'bbox':im['evidence_bbox'],'subject_attributed':True,'attribution':'explicit_company_business_predicate'})
   digest=hashlib.sha256(json.dumps([VERSION,names,evidence,sources],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
   old=c.execute('select input_hash,data from entity_company_classifications where company_id=%s',(cid,)).fetchone()
   if old and old['data'].get('classification_method')=='LLM_SOURCE_CLASSIFICATION':report['cached']+=1;continue
   if old and old['input_hash']==digest:report['cached']+=1;continue
   result=primary_sector(evidence);result.update(company_id=str(cid),name=company['name'],sources=sources,considered_evidence=evidence,identity_status=company['status'],verification_status='NOT_INDEPENDENTLY_VERIFIED')
   c.execute('insert into entity_classification_revisions(company_id,old_value,new_value) values(%s,%s,%s)',(cid,s.Jsonb(old['data']) if old else None,s.Jsonb(result)))
   c.execute('''insert into entity_company_classifications(company_id,primary_sector,technology_tags,input_hash,data) values(%s,%s,%s,%s,%s)
    on conflict(company_id) do update set primary_sector=excluded.primary_sector,technology_tags=excluded.technology_tags,input_hash=excluded.input_hash,data=excluded.data,updated_at=now()''',(cid,result['primary_sector'],s.Jsonb(result['technology_tags']),digest,s.Jsonb(result)))
   report['new_or_changed']+=1
  report['classification_counts']=c.execute('select x.primary_sector,count(*) n from entity_company_classifications x join companies c on c.id=x.company_id where c.merged_into is null group by x.primary_sector').fetchall()
  report['source_supported']=c.execute("select count(*) n from entity_company_classifications where jsonb_array_length(data->'considered_evidence')>0").fetchone()['n']
 path=s.ROOT/'runtime'/('entity-company-classification-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'.json')
 path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps({'report':str(path),**report},ensure_ascii=False))
if __name__=='__main__':run()

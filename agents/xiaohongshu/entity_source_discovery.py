"""Extract explicit typed names; link existing companies only with business predicates."""
import re,uuid,json,hashlib
import pg_store as s
from entity_classification_store import attributed_sentences
VERSION='typed-source-v2'
DDL='''CREATE TABLE IF NOT EXISTS entity_named_mentions(id uuid PRIMARY KEY,note_id text REFERENCES raw_notes,image_id uuid,entity_type text CHECK(entity_type IN ('COMPANY','PRODUCT','PROJECT')),name text NOT NULL,company_id uuid REFERENCES companies,evidence jsonb NOT NULL,status text NOT NULL);
CREATE TABLE IF NOT EXISTS entity_discovery_cache(note_id text PRIMARY KEY REFERENCES raw_notes,input_hash text NOT NULL,processed_at timestamptz DEFAULT now());'''
EXPLICIT=re.compile(r'(公司名称|产品名称|项目名称)\s*[：:]\s*([A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff·._ -]{1,29})(?=[\n，。；;！!（(]|$)')
def run():
 counts={'processed':0,'cached':0,'typed_mentions':0,'business_links':0,'new_company_candidates':0}
 with s.db() as c:
  c.execute(DDL)
  names={}
  for r in c.execute("select id,name from companies where merged_into is null and status not in ('extraction_rejected','identity_review_required')").fetchall():names.setdefault(r['name'],set()).add(r['id'])
  name_index=sorted((name,sorted(str(v) for v in ids)) for name,ids in names.items())
  rows=c.execute("select note_id,body,payload,original_url from raw_notes where coalesce(body,'')<>'' order by note_id").fetchall()
  for n in rows:
   images=c.execute("select e.evidence_id,e.image_id,e.evidence_text,e.evidence_bbox,a.image_index from image_evidence e join image_assets a using(image_id) where a.note_id=%s and e.evidence_type='IMAGE_OCR' order by e.evidence_id",(n['note_id'],)).fetchall()
   digest=hashlib.sha256(json.dumps([VERSION,name_index,n['body'],images],sort_keys=True,default=str,ensure_ascii=False).encode()).hexdigest()
   old=c.execute('select input_hash from entity_discovery_cache where note_id=%s',(n['note_id'],)).fetchone()
   if old and old['input_hash']==digest:counts['cached']+=1;continue
   units=[{'type':'NOTE_TEXT','text':n['body']}]+[{'type':'IMAGE_OCR','text':e['evidence_text'],'image_id':str(e['image_id']),'evidence_id':str(e['evidence_id']),'image_index':e['image_index'],'bbox':e['evidence_bbox']} for e in images]
   for u in units:
    from entity_product_profiles import extract as products
    for product in products(u['text'],names):
     ev={**u,**{k:v for k,v in product.items() if k not in ('name','company_id')},'note_id':n['note_id'],'subject_attributed':True,'verification_status':'NOT_INDEPENDENTLY_VERIFIED'}
     mid=uuid.uuid5(uuid.NAMESPACE_URL,n['note_id']+':'+str(u.get('image_id','body'))+':PRODUCT:'+str(product['start'])+':'+product['name'])
     c.execute('insert into entity_named_mentions values(%s,%s,%s,%s,%s,%s,%s,%s) on conflict(id) do update set evidence=excluded.evidence,company_id=excluded.company_id',(mid,n['note_id'],u.get('image_id'),'PRODUCT',product['name'],product['company_id'],s.Jsonb(ev),'SOURCE_PRODUCT_DISCLOSURE'))
     counts['typed_mentions']+=1
     counts['business_links']+=c.execute('insert into note_company_mentions(note_id,company_id,quote) values(%s,%s,%s) on conflict do nothing',(n['note_id'],product['company_id'],product['text'])).rowcount
    for m in EXPLICIT.finditer(u['text']):
     name=m[2].strip();kind={'公司名称':'COMPANY','产品名称':'PRODUCT','项目名称':'PROJECT'}[m[1]]
     if name in ('公司名称','项目名称','待定','暂无','未披露') or not re.search(r'AI|人工智能|机器人|智能体|大模型|具身|模型|芯片',n['body'],re.I):continue
     ev={**u,'text':m.group(),'start':m.start(),'end':m.end(),'note_id':n['note_id']};cid=None;status='SOURCE_NAME_ONLY'
     if kind=='COMPANY' and name not in names:
      # Source-specific candidate identity, never a verified legal entity.
      key='explicit-company:'+str(n['payload'].get('author_id') or n['note_id'])+':'+name
      cid=uuid.uuid5(uuid.NAMESPACE_URL,key)
      c.execute("insert into companies(id,name,status,candidate_key) values(%s,%s,'candidate',%s) on conflict do nothing",(cid,name,key))
      names.setdefault(name,set()).add(cid);status='NEW_SOURCE_CANDIDATE';counts['new_company_candidates']+=1
     elif kind=='COMPANY':status='EXISTING_NAME_REQUIRES_IDENTITY_LINK'
     mid=uuid.uuid5(uuid.NAMESPACE_URL,n['note_id']+':'+str(u.get('image_id','body'))+':'+kind+':'+str(m.start())+':'+name)
     c.execute('insert into entity_named_mentions values(%s,%s,%s,%s,%s,%s,%s,%s) on conflict(id) do update set evidence=excluded.evidence',(mid,n['note_id'],u.get('image_id'),kind,name,cid,s.Jsonb(ev),status));counts['typed_mentions']+=1
     if cid:c.execute('insert into note_company_mentions(note_id,company_id,quote) values(%s,%s,%s) on conflict do nothing',(n['note_id'],cid,m.group()))
    # Link a statement to an already known candidate, without merging identities.
    for name,ids in names.items():
     if len(ids)!=1 or len(name)<3 or name not in u['text']:continue
     if any(name!=other and name in other and other in u['text'] for other in names):continue
     for start,end,quote in attributed_sentences(u['text'],[name]):
      counts['business_links']+=c.execute('insert into note_company_mentions(note_id,company_id,quote) values(%s,%s,%s) on conflict do nothing',(n['note_id'],next(iter(ids)),quote)).rowcount
   c.execute('insert into entity_discovery_cache values(%s,%s,now()) on conflict(note_id) do update set input_hash=excluded.input_hash,processed_at=now()',(n['note_id'],digest));counts['processed']+=1
 print(json.dumps(counts,ensure_ascii=False));return counts
if __name__=='__main__':run()

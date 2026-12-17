"""Reconcile duplicate candidates only with an existing identified entity and shared exact business evidence."""
import json,re
import pg_store as s
def run():
 out=[]
 with s.db() as c:
  c.execute('''CREATE TABLE IF NOT EXISTS entity_company_merge_audit(old_company_id uuid PRIMARY KEY REFERENCES companies,canonical_company_id uuid REFERENCES companies,old_row jsonb NOT NULL,evidence jsonb NOT NULL,created_at timestamptz DEFAULT now())''')
  pairs=c.execute("select a.id old_id,b.id canonical_id,to_jsonb(a) old_row,x.data old_data,y.data canonical_data from companies a join companies b on a.name=b.name and a.id<>b.id join entity_company_classifications x on x.company_id=a.id join entity_company_classifications y on y.company_id=b.id where a.status='candidate' and b.status='public_identity_verified' and a.merged_into is null and b.merged_into is null and (a.website is null or a.website=b.website)").fetchall()
  for p in pairs:
   shared=[e for e in p['old_data'].get('considered_evidence',[]) if any(e['note_id']==v['note_id'] and e['type']==v['type'] and e['text']==v['text'] for v in p['canonical_data'].get('considered_evidence',[]))]
   reason='Existing identified entity and identical attributed business statements in same notes'
   if not shared:
    # Both mentions must fall inside the same explicitly named company block.
    # A shared article or matching name by itself is insufficient.
    rows=c.execute('''select a.note_id,a.quote old_quote,b.quote canonical_quote,n.body from note_company_mentions a join note_company_mentions b on b.note_id=a.note_id join raw_notes n on n.note_id=a.note_id where a.company_id=%s and b.company_id=%s''',(p['old_id'],p['canonical_id'])).fetchall()
    for row in rows:
     body=row['body'] or '';heads=list(re.finditer(r'公司名称\s*[：:]\s*([^\n，。]+)',body))
     for i,h in enumerate(heads):
      if h[1].strip()!=p['old_row']['name']:continue
      stop=heads[i+1].start() if i+1<len(heads) else len(body);block=body[h.start():stop]
      if row['old_quote'] and row['canonical_quote'] and row['old_quote'] in block and row['canonical_quote'] in block:
       shared.append({'note_id':row['note_id'],'type':'NOTE_TEXT','text':block,'start':h.start(),'end':stop,'old_quote':row['old_quote'],'canonical_quote':row['canonical_quote']})
    if shared:reason='Existing identified entity; both source mentions located within the same explicitly named company section'
   if not shared:continue
   c.execute('insert into entity_company_merge_audit(old_company_id,canonical_company_id,old_row,evidence) values(%s,%s,%s,%s) on conflict do nothing',(p['old_id'],p['canonical_id'],s.Jsonb(p['old_row']),s.Jsonb({'reason':reason,'shared_business_evidence':shared})))
   c.execute("update companies set merged_into=%s,status='merged' where id=%s and merged_into is null",(p['canonical_id'],p['old_id']))
   out.append({'name':p['old_row']['name'],'old_id':str(p['old_id']),'canonical_id':str(p['canonical_id']),'source_notes':[e['note_id'] for e in shared]})
 print(json.dumps({'evidence_based_merges':out},ensure_ascii=False))
 return out
if __name__=='__main__':run()

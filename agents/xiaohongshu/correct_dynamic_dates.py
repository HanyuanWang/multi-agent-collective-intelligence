"""Retract uncorroborated JSON-LD dates; retain old values and evidence."""
import datetime,json,uuid
import pg_store as s
from publication import select_supported_date

out=s.ROOT/'runtime'/'date-correction'
out.mkdir(exist_ok=True)
with s.db() as c:
 rows=c.execute("SELECT DISTINCT n.note_id,n.published_at,n.payload FROM raw_notes n JOIN publication_evidence e USING(note_id) WHERE e.locator='public_jsonld:datePublished' AND e.precision='timestamp'").fetchall()
 # Durable on-disk snapshot and row-level evidence precede any corrections.
 stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
 (out/(stamp+'.json')).write_text(json.dumps(rows,ensure_ascii=False,default=str,indent=2),encoding='utf-8')
 corrected=0
 for row in rows:
  if row['published_at']:
   c.execute("INSERT INTO publication_evidence(id,note_id,raw_value,locator,precision,source_url) VALUES(%s,%s,%s,'superseded_raw_notes:published_at','retracted_dynamic_metadata',%s) ON CONFLICT DO NOTHING",(uuid.uuid4(),row['note_id'],row['published_at'].isoformat(),row['payload']['original_url']))
  proofs=[]
  for p in c.execute('SELECT * FROM publication_evidence WHERE note_id=%s',(row['note_id'],)).fetchall():
   if p['precision'] not in ['day','timestamp'] or p['locator']=='public_jsonld:datePublished':continue
   proofs.append({'value':p['raw_value'],'locator':p['locator'],'label':'published'})
  selected=select_supported_date(proofs)
  c.execute("UPDATE publication_evidence SET precision='uncorroborated_metadata',published_at=NULL WHERE note_id=%s AND locator='public_jsonld:datePublished'",(row['note_id'],))
  c.execute('UPDATE raw_notes SET published_at=%s WHERE note_id=%s',(selected,row['note_id']))
  status=('in_scope' if selected[:10]>='2025-01-01' else 'outside_scope') if selected else 'date_unknown'
  c.execute("INSERT INTO note_scope(note_id,status,reason) VALUES(%s,%s,'撤回随页面打开变化的JSON-LD日期；原值与原文保留，只采用独立明确日期') ON CONFLICT(note_id) DO UPDATE SET status=excluded.status,reason=excluded.reason",(row['note_id'],status))
  corrected+=1
 print(json.dumps({'inspected':len(rows),'corrected':corrected,'snapshot':str(out/(stamp+'.json'))},ensure_ascii=False))

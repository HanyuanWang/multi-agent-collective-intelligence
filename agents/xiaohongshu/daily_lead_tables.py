"""Conservative finance table layout: only aligned observed cells, no filling."""
import re,statistics,uuid
import pg_store as s

def recover(blocks):
 if not blocks:return {'status':'NOT_DETECTED','rows':[]}
 valid=[]
 for b in blocks:
  box=b.get('evidence_bbox')
  if not box or len(box)!=4 or (b.get('extraction_confidence') or 0)<.8:continue
  xs=[p[0] for p in box];ys=[p[1] for p in box]
  valid.append({**b,'x':min(xs),'right':max(xs),'y':sum(ys)/4,'height':max(ys)-min(ys)})
 if not valid:return {'status':'INSUFFICIENT_CONFIDENCE','rows':[]}
 tol=max(4,statistics.median(b['height'] for b in valid)*.55);lines=[]
 for b in sorted(valid,key=lambda b:(b['y'],b['x'])):
  if lines and abs(lines[-1][0]['y']-b['y'])<=tol:lines[-1].append(b)
  else:lines.append([b])
 for i,line in enumerate(lines):
  line.sort(key=lambda b:b['x'])
  if len(line)<3 or sum(bool(re.search('公司|企业|项目|轮次|金额|投资|时间',b['evidence_text'])) for b in line)<3:continue
  cells=[]
  for row in lines[i+1:]:
   row.sort(key=lambda b:b['x'])
   if len(row)!=len(line):break
   # Ambiguous column alignment is rejected rather than inferred.
   if any(abs(a['x']-b['x'])>max(tol*2,(a['right']-a['x'])*.5) for a,b in zip(line,row)):break
   cells.append([{'text':b['evidence_text'],'bbox':b['evidence_bbox'],'evidence_id':str(b['evidence_id'])} for b in row])
  if len(cells)>=2:return {'status':'OBSERVED_ALIGNED_CELLS','headers':[b['evidence_text'] for b in line],'rows':cells,'merged_cells':'NOT_SUPPORTED','verification_status':'UNVERIFIED'}
 return {'status':'NOT_RELIABLY_RECOVERED','rows':[]}

def save(image_id):
 with s.db() as c:
  blocks=c.execute("select * from image_evidence where image_id=%s and evidence_type='IMAGE_OCR' order by reading_order",(image_id,)).fetchall();result=recover(blocks)
  c.execute('update image_assets set metadata=metadata||%s where image_id=%s',(s.Jsonb({'table_recovery':result}),image_id))
  if result['status']=='OBSERVED_ALIGNED_CELLS':
   for r,row in enumerate(result['rows']):
    for col,cell in enumerate(row):
     eid=uuid.uuid5(uuid.NAMESPACE_URL,str(image_id)+':table-v1:'+str(r)+':'+str(col))
     c.execute("insert into image_evidence(evidence_id,image_id,evidence_type,evidence_text,evidence_bbox,reading_order,extraction_method,metadata) values(%s,%s,'IMAGE_TABLE',%s,%s,%s,'aligned_cells_v1',%s) on conflict do nothing",(eid,image_id,cell['text'],s.Jsonb(cell['bbox']),r*len(row)+col,s.Jsonb({'row':r,'column':col,'header':result['headers'][col],'ocr_evidence_id':cell['evidence_id'],'status':'UNVERIFIED'})))
 return result['status']

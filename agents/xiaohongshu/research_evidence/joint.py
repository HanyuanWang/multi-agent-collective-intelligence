"""Evidence-linked candidates only; ambiguous company identity stays unresolved."""
import uuid,json,re
import service as s
from pipeline import extract
DDL='''CREATE TABLE IF NOT EXISTS multimodal_candidate_claims(
 claim_id uuid PRIMARY KEY,note_id text NOT NULL REFERENCES raw_notes(note_id),image_id uuid REFERENCES image_assets(image_id),image_index int,evidence_type text NOT NULL,evidence_text text NOT NULL,evidence_bbox jsonb,extracted_value jsonb NOT NULL,extracted_unit text,extraction_confidence double precision,extraction_method text NOT NULL,extraction_status text NOT NULL,verification_status text NOT NULL DEFAULT 'UNVERIFIED',evidence_ids jsonb NOT NULL DEFAULT '[]',source_hash text NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),UNIQUE(note_id,source_hash,extraction_method));'''
def run():
 added=0
 with s.s.db() as c:
  c.execute(DDL)
  notes=c.execute('select distinct n.note_id,n.body,n.content_hash from raw_notes n join image_assets a using(note_id)').fetchall()
  for n in notes:
   units=[{'image_id':None,'image_index':None,'text':n['body'] or '', 'blocks':[],'type':'NOTE_TEXT'}]
   for a in c.execute("select * from image_assets where note_id=%s and extraction_status='OCR_COMPLETE' order by image_index",(n['note_id'],)).fetchall():
    blocks=c.execute('select * from image_evidence where image_id=%s order by reading_order',(a['image_id'],)).fetchall();units.append({'image_id':a['image_id'],'image_index':a['image_index'],'text':'\n'.join(x['evidence_text'] for x in blocks),'blocks':blocks,'type':'IMAGE_OCR'})
   for unit in units:
    candidates=extract({'body':unit['text'],'images':[]})
    for x in candidates:
     quote=x['quote'];pos=unit['text'].find(quote);assert pos>=0
     matched=[];offset=0
     for b in unit['blocks']:
      end=offset+len(b['evidence_text'])
      if offset<pos+len(quote) and end>pos:matched.append(b)
      offset=end+1
     identity=s.hashlib.sha256((str(unit['image_id'])+'|'+quote).encode()).hexdigest();cid=uuid.uuid5(uuid.NAMESPACE_URL,n['note_id']+':'+identity)
     vals={'kind':x['kind'],'subject_candidate':x.get('subject') or None,'assertion_status':x['assertion_status'],'amount_text':x.get('amount_text'),'company_identity_status':'UNVERIFIED','currency':None,'cross_image_entity_join':'NOT_INFERRED'}
     added+=c.execute('insert into multimodal_candidate_claims(claim_id,note_id,image_id,image_index,evidence_type,evidence_text,evidence_bbox,extracted_value,extraction_confidence,extraction_method,extraction_status,evidence_ids,source_hash) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing',(cid,n['note_id'],unit['image_id'],unit['image_index'],unit['type'],quote,s.s.Jsonb([b['evidence_bbox'] for b in matched]) if matched else None,s.s.Jsonb(vals),min([b['extraction_confidence'] for b in matched],default=None),'conservative_rules_v1','CANDIDATE_REQUIRES_ENTITY_AND_FIELD_REVIEW',s.s.Jsonb([str(b['evidence_id']) for b in matched]),identity)).rowcount
    if unit['image_id']:
     c.execute("update image_stage_jobs set status='PARTIAL',started_at=coalesce(started_at,now()),finished_at=now(),output=%s where image_id=%s and stage='MULTIMODAL_EXTRACT'",(s.s.Jsonb({'rule_candidates':len(candidates),'entity_join_complete':False,'technical_extraction_complete':False,'conflict_resolution':'preserve_all_source_versions'}),unit['image_id']))
 return {'new_candidates':added,'verified':0,'joint_semantic_review_complete':False}
if __name__=='__main__':print(json.dumps(run(),ensure_ascii=False))

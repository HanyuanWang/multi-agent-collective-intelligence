"""Preserve verified proposals while the user-requested whole-text batch is held."""
import hashlib,json
import pg_store as s
from psycopg.types.json import Jsonb

def defer(c,note_id,kind,entity_id,proposed):
 cfg=json.loads((s.ROOT/'pipeline-policy.json').read_text(encoding='utf-8-sig'))
 if not cfg.get('formal_publication_hold'):return False
 batch=cfg.get('external_review_batch')
 key=hashlib.sha256(json.dumps([batch,note_id,kind,str(entity_id),proposed],sort_keys=True,default=str).encode()).hexdigest()
 c.execute('INSERT INTO pending_formal_promotions(id,batch_id,note_id,kind,entity_id,proposed) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',(key,batch,note_id,kind,str(entity_id),Jsonb(json.loads(json.dumps(proposed,default=str)))))
 return True

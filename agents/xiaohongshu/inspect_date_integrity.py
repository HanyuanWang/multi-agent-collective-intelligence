"""Read-only diagnosis of publication provenance and model progress."""
import json
import pg_store as s
from fastapi.encoders import jsonable_encoder

with s.db() as c:
 c.execute('SET TRANSACTION READ ONLY')
 queries={
  'date_proofs': "SELECT precision,locator,count(*) AS n FROM publication_evidence GROUP BY 1,2 ORDER BY n DESC",
  'recent_dates': "SELECT n.note_id,n.published_at,n.collected_at,n.payload->>'date_display' AS display,p.raw_value,p.locator,p.precision FROM raw_notes n LEFT JOIN publication_evidence p USING(note_id) WHERE n.published_at IS NOT NULL ORDER BY n.collected_at DESC LIMIT 15",
  'model': "SELECT status,count(*) AS n FROM model_calls GROUP BY 1",
  'pending': "SELECT category,model_status,count(*) AS n,min(extracted_at) AS oldest FROM note_analysis WHERE category='unreviewed' OR model_status='screen_reviewed' GROUP BY 1,2",
 }
 print(json.dumps(jsonable_encoder({k:c.execute(q).fetchall() for k,q in queries.items()}),ensure_ascii=False,indent=2))

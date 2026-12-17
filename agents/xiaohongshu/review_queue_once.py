"""Bounded manual review of a saved-text batch, using normal locks and daily cap."""
import json
import pg_store as s
from model_review import run_screen_batch,run_extract_batch
with s.db() as c:
 pending=c.execute("SELECT count(*) AS n FROM note_analysis WHERE category='unreviewed'").fetchone()['n']
 deep=c.execute("SELECT count(*) AS n FROM note_analysis WHERE model_status='screen_reviewed'").fetchone()['n']
if deep:result=run_extract_batch()
elif pending>=4:result=run_screen_batch()
else:result={'status':'accumulating_batch','pending':pending}
print(json.dumps(result,ensure_ascii=False),flush=True)

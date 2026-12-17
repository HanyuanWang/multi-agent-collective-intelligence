import json
import pg_store as s
from browser_cdp import probe
from browser_executor import browser_status
with s.db() as c:
 n=c.execute("UPDATE collection_jobs SET status='queued',blocked_reason=NULL WHERE kind='keyword' AND status='blocked' AND blocked_reason LIKE 'DISCOVERY_ADAPTER_NOT_IMPLEMENTED%' RETURNING id").fetchall()
 print('Legacy placeholder blocks cleared:',len(n))
 # Backfill only note-level lexical tags from real stored text, without changing original evidence.
 from text_analysis import annotate
 for row in c.execute('SELECT payload FROM raw_notes').fetchall():annotate(c,row['payload'])
print(json.dumps(probe(),ensure_ascii=False))

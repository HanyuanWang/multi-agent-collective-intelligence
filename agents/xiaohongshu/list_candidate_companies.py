import sys
sys.stdout.reconfigure(encoding='utf-8')
import pg_store as s,json
with s.db() as c:
 print(json.dumps(c.execute("SELECT id,name,status,website FROM companies WHERE merged_into IS NULL AND status<>'extraction_rejected' ORDER BY name LIMIT 35").fetchall(),default=str,ensure_ascii=False))

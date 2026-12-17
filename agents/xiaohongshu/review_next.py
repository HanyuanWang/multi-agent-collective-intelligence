import uuid,json
import pg_store as s
from psycopg.types.json import Jsonb
from model_review import run_batch
from source_selection import refresh_sources
from model_worker import maintenance
print(json.dumps(run_batch(),ensure_ascii=False),flush=True)
print('Sources scored:',refresh_sources(),flush=True);maintenance()

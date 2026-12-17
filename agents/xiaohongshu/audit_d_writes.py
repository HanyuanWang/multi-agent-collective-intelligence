"""Audit actual new-note evidence files and database placement; no fabricated probe notes."""
import datetime,hashlib,json
from pathlib import Path
import pg_store as s
from pipeline import ROOT as EVIDENCE_ROOT
from fastapi.encoders import jsonable_encoder
from dotenv import dotenv_values
CANONICAL=Path('D:/YanXu/investment-agent/xiaohongshu-intelligence').resolve()
pointer=json.loads((s.ROOT/'runtime/active-collection-round.json').read_text(encoding='utf-8'))
folder=Path(pointer['directory']);baseline=json.loads((folder/'baseline.json').read_text(encoding='utf-8'))
with s.db() as c:
 c.execute('SET TRANSACTION READ ONLY')
 notes=c.execute("SELECT note_id,payload->'dom_evidence' AS evidence FROM raw_notes WHERE collected_at>=%s AND body_status='obtained' ORDER BY collected_at",(baseline['started_at'],)).fetchall()
 records=[]
 for note in notes:
  ref=note['evidence'] or {};relative=ref.get('path');path=(EVIDENCE_ROOT/relative).resolve() if relative else None
  inside=bool(path and path.is_relative_to(CANONICAL))
  exists=bool(inside and path.is_file())
  digest=hashlib.sha256(path.read_bytes()).hexdigest() if exists else None
  records.append({'note_id':note['note_id'],'path':str(path) if path else None,'on_canonical_D':inside,'exists':exists,'sha256_matches':bool(digest and digest==ref.get('sha256'))})
 browser=c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()
 database=c.execute('SELECT current_database() AS name,inet_server_port() AS port').fetchone()
cluster=None;cluster_error=None
try:
 dsn=dotenv_values(s.ROOT.parent/'investment-os/.env').get('DATABASE_URL')
 with s.psycopg.connect(dsn,row_factory=s.dict_row,connect_timeout=5) as c:
  c.execute('SET TRANSACTION READ ONLY')
  cluster=c.execute('SHOW data_directory').fetchone()['data_directory']
except Exception as error:cluster_error=type(error).__name__
result={'at':datetime.datetime.now(datetime.timezone.utc),'round_started_at':baseline['started_at'],'module_root':str(s.ROOT),'evidence_root':str(EVIDENCE_ROOT),'legacy_C_runtime_resolves_to':str(Path('C:/Users/23597/Documents/ChatGPT/投研agent/xiaohongshu-intelligence/runtime').resolve()),'database':database,'postgres_data_directory':cluster,'postgres_metadata_error':cluster_error,'database_on_D':bool(cluster and Path(cluster).drive.upper()=='D:'),'new_note_count':len(notes),'checked_new_evidence':records,'all_new_evidence_verified_on_D':bool(records) and all(r['on_canonical_D'] and r['exists'] and r['sha256_matches'] for r in records),'qovia_enabled':json.loads((s.ROOT/'throughput-policy.json').read_text(encoding='utf-8-sig')).get('qovia_enabled'),'browser':browser}
stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f');file=folder/('storage-audit-'+stamp+'.json');file.write_text(json.dumps(jsonable_encoder(result),ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(jsonable_encoder({**{k:v for k,v in result.items() if k!='checked_new_evidence'},'report':str(file)}),ensure_ascii=False),flush=True)
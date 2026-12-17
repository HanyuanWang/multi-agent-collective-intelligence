"""Read-only archive/scan progress; never print temporary signed URLs."""
import json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store

if __name__=='__main__':
 assets=store.rows('SELECT * FROM bulk_snapshot_assets')
 out=[]
 for row in assets:
  archive=Path(row['archive_path']);partial=Path(row['partial_path']);value=row['source_manifest']
  out.append({k:row[k] for k in ('id','state','downloaded_bytes','archive_bytes','archive_sha256','member_name','member_uncompressed_bytes','member_crc32','verified_at','error','updated_at')}|
    {'actual_partial_bytes':partial.stat().st_size if partial.is_file() else None,'actual_archive_bytes':archive.stat().st_size if archive.is_file() else None,
      'dataset_version':value['dataset_version'],'metadata_updated_at':value['metadata_updated_at'],
      'expected_archive_bytes':value['expected_archive_bytes']})
 result={'checked_at':store.timestamp(),'assets':out,
   'tasks':store.rows("SELECT id,kind,state,retry_count,error,cursor,heartbeat,next_run_at FROM pipeline_queue WHERE kind IN ('bulk_snapshot_download','bulk_snapshot_scan')"),
   'scans':store.rows('SELECT * FROM bulk_snapshot_scans'),
   'boundary':'Bytes on disk are not trusted indexed metadata. Verified archive MD5/SHA/CRC plus scan completion, OAI tail and independent census remain separate.'}
 target=ROOT/'data/acceptance'/('bulk-snapshot-status-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
 target.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
 print(json.dumps({'record':str(target),**result},ensure_ascii=False,default=str),flush=True)

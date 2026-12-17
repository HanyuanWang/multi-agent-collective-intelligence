"""Configure future raw storage and a local-attempt budget; preserve old files."""
import argparse,hashlib,json,shutil,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store

def main(apply=False):
    path=ROOT/'.env';before=path.read_bytes();raw_root=Path('D:/ResearchTechnologyIntelligenceData/raw')
    if not raw_root.is_dir() or shutil.disk_usage(raw_root).free<10_000_000_000:raise ValueError('Approved raw volume unavailable or less than10GB free')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    with store.connection() as conn:
        if not apply:conn.execute('SET TRANSACTION READ ONLY')
        old=conn.execute("SELECT * FROM budget_windows WHERE role='fulltext'" ).fetchone()
        report={'checked_at':store.timestamp(),'dry_run':not apply,'raw_root':str(raw_root),
          'old_raw_files_moved_or_deleted':False,'old_budget':old,'new_daily_attempt_limit':2000,
          'spent_attempts_reset':False,'env_before_sha256':hashlib.sha256(before).hexdigest()}
        if apply:
            backup=ROOT.parent/'backups'/('research-private-config-'+stamp);backup.mkdir(parents=True,exist_ok=False)
            shutil.copy2(path,backup/'env.before')
            (backup/'budget.before.json').write_text(json.dumps(old,default=str),encoding='utf-8')
            lines=before.decode('utf-8').splitlines(keepends=True)
            if any(line.startswith('RT_RAW_DIR=') for line in lines):
                lines=[('RT_RAW_DIR='+raw_root.as_posix()+'\n') if line.startswith('RT_RAW_DIR=') else line for line in lines]
                after=''.join(lines).encode('utf-8')
            else:after=before+(b'\n' if before and not before.endswith(b'\n') else b'')+('RT_RAW_DIR='+raw_root.as_posix()+'\n').encode()
            if path.read_bytes()!=before:raise ValueError('Concurrent configuration edit; preserved')
            path.write_bytes(after)
            conn.execute("UPDATE budget_windows SET daily_limit=2000 WHERE role='fulltext'")
            report.update(private_backup_directory=str(backup),env_after_sha256=hashlib.sha256(after).hexdigest())
    target=ROOT/'data/acceptance'/('fulltext-runtime-configuration-'+('applied-' if apply else 'dry-run-')+stamp+'.json')
    with target.open('x',encoding='utf-8') as stream:json.dump(report,stream,ensure_ascii=False,indent=2,default=str)
    print(json.dumps({'proof':str(target),'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'dry_run':not apply,'raw_root':str(raw_root),'new_daily_attempt_limit':2000}))
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');main(parser.parse_args().apply)

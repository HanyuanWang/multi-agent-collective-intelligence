"""Preserve the existing standalone agent and its schema before repair."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import hashlib,json,os,shutil,subprocess
from datetime import datetime,timezone
from urllib.parse import urlsplit,unquote
from dotenv import dotenv_values
import wi_db as db


def main():
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    out=ROOT/'backups'/('channel-repair-'+stamp);out.mkdir(parents=True)
    for path in ROOT.iterdir():
        if path.is_file() and path.suffix in ('.py','.sql','.json','.md','.ps1','.cmd'):
            shutil.copy2(path,out/path.name)
    for name in ('migrations','web'):
        shutil.copytree(ROOT/name,out/name)
    values=dotenv_values(ROOT.parent/'investment-os/.env')
    binary=Path(values.get('POSTGRES_RUNTIME_DIR',r'D:\AIInvestmentResearchOS-runtime'))/'postgresql/pgsql/bin/pg_dump.exe'
    parsed=urlsplit(db._dsn)
    env=dict(os.environ,PGHOST=parsed.hostname or '',PGPORT=str(parsed.port or 5432),
             PGUSER=unquote(parsed.username or ''),PGPASSWORD=unquote(parsed.password or ''))
    target=out/'wechat_intelligence.dump'
    result=subprocess.run([str(binary),'--format=custom','--schema='+db.SCHEMA,
        '--file='+str(target),'--dbname='+parsed.path.lstrip('/')],env=env,capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    if result.returncode:raise RuntimeError('PostgreSQL backup failed; no password or stderr displayed')
    report={'backup':str(out),'database_bytes':target.stat().st_size,
            'database_sha256':hashlib.sha256(target.read_bytes()).hexdigest(),
            'front_end_hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'web').iterdir() if p.is_file()}}
    (out/'manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':main()

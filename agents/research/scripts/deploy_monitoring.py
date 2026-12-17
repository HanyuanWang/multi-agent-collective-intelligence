"""Back up this service's DB, migrate additively, stop only its legacy launcher."""
import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from psycopg import sql
from rt_agent import store
import psutil


def main():
    tag = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    target = ROOT.parent / 'backups' / ('research-database-' + tag + '.json.gz')
    counts = {}
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        tables = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename").fetchall()
        with gzip.open(target, 'xb') as output:
            for row in tables:
                name = row['tablename']
                data = conn.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier(name))).fetchall()
                counts[name] = len(data)
                output.write((json.dumps({'table': name, 'rows': data}, ensure_ascii=False, default=str) + '\n').encode('utf-8'))
    store.migrate()
    store.import_sources()
    stopped = []
    for proc in psutil.process_iter(['pid', 'cmdline', 'cwd']):
        try:
            argv = proc.info['cmdline'] or []
            cwd = Path(proc.info['cwd'] or '').resolve()
            is_ours = cwd == ROOT.resolve() and any(Path(arg).name == 'run.py' for arg in argv[1:])
            is_absolute = any(arg == str(ROOT / 'run.py') for arg in argv[1:])
            if (is_ours or is_absolute) and proc.pid != __import__('os').getpid():
                proc.terminate()
                stopped.append(proc.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    record = {'backup': str(target), 'before_counts': counts, 'stopped_own_legacy_pids': stopped,
              'applied_migrations': store.rows('SELECT version FROM schema_migrations ORDER BY version'), 'checked_at': store.timestamp()}
    dest = ROOT / 'data/acceptance' / ('monitor-deployment-' + tag + '.json')
    with dest.open('x', encoding='utf-8') as output:
        json.dump(record, output, ensure_ascii=False, indent=2)
    print(json.dumps(record, ensure_ascii=False))


if __name__ == '__main__':
    main()

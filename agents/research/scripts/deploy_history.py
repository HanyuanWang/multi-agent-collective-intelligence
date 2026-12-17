"""Preserve DB state, add migration, install six-role host without unrelated stops."""
import gzip
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg import sql
from rt_agent import history,store
import psutil
import win32com.client


def main():
    tag=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup=ROOT.parent/'backups'/('research-before-history-'+tag+'.json.gz')
    counts={}
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        with gzip.open(backup,'xb') as output:
            for row in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename").fetchall():
                name=row['tablename'];records=conn.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier(name))).fetchall()
                counts[name]=len(records)
                output.write((json.dumps({'table':name,'rows':records},ensure_ascii=False,default=str)+'\n').encode())
    store.migrate()
    runtime=json.loads((ROOT/'data/service/runtime.json').read_text('utf-8'))
    scheduler=win32com.client.Dispatch('Schedule.Service');scheduler.Connect()
    task=scheduler.GetFolder('\\').GetTask('ResearchTechnologyIntelligenceAgent')
    if str(ROOT/'service.py') not in task.Definition.Actions.Item(1).Arguments:
        raise RuntimeError('Unrelated scheduled task preserved')
    owned=[]
    for child in runtime['children'].values():
        try:
            proc=psutil.Process(child['pid'])
            if proc.ppid()==runtime['host_pid'] and any(arg in (str(ROOT/'run.py'),str(ROOT/'worker_main.py'),str(ROOT/'stage_worker.py')) for arg in proc.cmdline()):
                owned.append(proc)
        except psutil.NoSuchProcess:
            pass
    task.Stop(0)
    for proc in owned:
        try:proc.terminate()
        except psutil.NoSuchProcess:pass
    with store.connection() as conn:
        conn.execute("""UPDATE research_jobs SET processing_role=CASE
          WHEN scope->>'provider' LIKE 'github%' THEN 'github'
          WHEN scope ? 'monitor_id' OR mode='continuous' THEN 'incremental' ELSE 'fulltext' END
          WHERE processing_role IS NULL OR processing_role='legacy'""")
    extension_count=history.import_extensions()
    task.Run('')
    record={'backup':str(backup),'original_counts':counts,'extensions_registered':extension_count,
            'task_name':task.Name,'task_state':task.State,'last_task_result':task.LastTaskResult,
            'role_pool':['historical','normalization','fulltext','github','linking','incremental']}
    dest=ROOT/'data/acceptance'/('history-deployment-'+tag+'.json')
    with dest.open('x',encoding='utf-8') as out:
        json.dump(record,out,ensure_ascii=False,indent=2)
    print(json.dumps({'record':str(dest),**record},ensure_ascii=False),flush=True)


if __name__=='__main__':
    main()

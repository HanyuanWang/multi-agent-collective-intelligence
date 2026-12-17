"""Current-user scheduled supervisor. Does not stop or replace other processes."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import json
import os
import subprocess
import urllib.request
from urllib.parse import urlsplit
from datetime import datetime,timezone
from wi_service_guard import named_guard, inspect_service, confirmed_listener_pid, ServiceGuardError


def health(port,path):
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f'http://127.0.0.1:{port}'+path,timeout=3) as response:
            return json.load(response)
    except Exception:return None


def launch(script,args,pidfile,prefix):
    logs=ROOT/'logs';logs.mkdir(exist_ok=True)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    with (logs/f'{prefix}-{stamp}.log').open('ab') as out,(logs/f'{prefix}-{stamp}-error.log').open('ab') as err:
        flags=(subprocess.CREATE_NO_WINDOW|subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP) if os.name=='nt' else 0
        process=subprocess.Popen([sys.executable,str(script),*args],cwd=ROOT.parent,
                                 stdin=subprocess.DEVNULL,stdout=out,stderr=err,creationflags=flags)
    temporary=pidfile.with_name(pidfile.name+'.'+str(process.pid)+'.tmp')
    temporary.write_text(str(process.pid),encoding='ascii')
    os.replace(temporary,pidfile)
    return process.pid


def ensure_existing_database():
    """Start only the pre-existing configured loopback cluster; never init/stop."""
    import wi_db as db
    try:
        db.one('SELECT 1 AS ok')
        return True
    except Exception:pass
    if os.name!='nt':return False
    from dotenv import dotenv_values
    values=dotenv_values(ROOT.parent/'investment-os/.env')
    configured=values.get('POSTGRES_RUNTIME_DIR')
    parsed=urlsplit(db._dsn)
    if not configured or parsed.hostname!='127.0.0.1' or parsed.port!=55432:return False
    runtime=Path(configured).resolve()
    cluster=(runtime/'pg-cluster').resolve()
    binary=(runtime/'postgresql/pgsql/bin/pg_ctl.exe').resolve()
    if not cluster.is_relative_to(runtime) or not binary.is_relative_to(runtime):return False
    if not (cluster/'PG_VERSION').is_file() or not binary.is_file():return False
    status=subprocess.run([str(binary),'-D',str(cluster),'status'],capture_output=True,
                          creationflags=subprocess.CREATE_NO_WINDOW,timeout=10)
    if status.returncode==0:return False  # Do not restart an existing server with a different issue.
    subprocess.run([str(binary),'-D',str(cluster),'-l',str(runtime/'wechat-agent-postgres.log'),
                    '-o','-h 127.0.0.1 -p 55432','start'],capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW,timeout=30,check=True)
    db.one('SELECT 1 AS ok')
    return True


def reconcile_pidfile(script,port,pidfile):
    """Preserve an uncertain PID file; repair only a freshly confirmed owner."""
    try:
        owner=confirmed_listener_pid(script,port)
    except Exception:
        return {'pid_file_status':'UNCONFIRMED'}
    if owner is None:
        return {'pid_file_status':'UNCONFIRMED'}
    try:
        current=pidfile.read_text(encoding='ascii').strip() if pidfile.exists() else ''
        if current==str(owner):
            return {'pid_file_status':'CONFIRMED','confirmed_listener_pid':owner}
        temporary=pidfile.with_name(pidfile.name+'.reconcile.'+str(os.getpid())+'.tmp')
        temporary.write_text(str(owner),encoding='ascii')
        os.replace(temporary,pidfile)
        return {'pid_file_status':'REPAIRED','confirmed_listener_pid':owner}
    except Exception:
        # A failed repair is not permission to start another process.
        return {'pid_file_status':'WRITE_FAILED','confirmed_listener_pid':owner}


def ensure_service(script,args,pidfile,prefix,port,health_path,expected_schema=None,allow_start=True):
    """One admission decision; never infer absence from an unhealthy HTTP request."""
    try:
        # Includes spawn AND atomic PID replacement, so concurrent launchers
        # observe either the old process or the newly started process/PID.
        with named_guard(script,port,'launcher',wait_ms=1000):
            service=health(port,health_path)
            if service:
                if expected_schema and service.get('schema')!=expected_schema:
                    return {'state':'OCCUPIED_UNKNOWN','health':None,'reason':'Port belongs to another service; preserved'}
                return {'state':'READY','health':service,**reconcile_pidfile(script,port,pidfile)}
            observed=inspect_service(script,port)
            if observed['port_occupied'] or observed['matching_pids']:
                return {'state':'DEGRADED_EXISTING','health':None,**observed,**reconcile_pidfile(script,port,pidfile),
                        'reason':'Health request failed; existing listener or process preserved; no duplicate started'}
            if not allow_start:
                return {'state':'BLOCKED_DATABASE','health':None,**observed,
                        'reason':'Database readiness is unconfirmed; no new server started'}
            pid=launch(script,args,pidfile,prefix)
            return {'state':'STARTED','health':None,'started_pid':pid,**observed}
    except ServiceGuardError as exc:
        return {'state':'START_BLOCKED','health':None,'reason':str(exc)}


def record_observation(observation):
    folder=ROOT/'runtime/supervisor-observations'
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/(datetime.now(timezone.utc).strftime('%Y-%m-%d')+'.jsonl')).open('a',encoding='utf-8') as stream:
        stream.write(json.dumps(observation,ensure_ascii=False)+'\n')
    print(json.dumps(observation,ensure_ascii=False))


def agent_only():
    (ROOT/'logs').mkdir(exist_ok=True)
    port=int(os.getenv('WI_PORT','18780'))
    agent=ensure_service(ROOT/'server.py',[],ROOT/'logs/server.pid','server',port,'/api/health','wechat_intelligence')
    observation={'observed_at':datetime.now(timezone.utc).isoformat(),'supervisor':'manual_agent_launcher',
                 'agent':agent,'health':agent['health'],'port':port}
    if agent.get('started_pid'):
        observation['agent_started_pid']=agent['started_pid']
    record_observation(observation)
    return observation


def main():
    (ROOT/'logs').mkdir(exist_ok=True)
    observation={'observed_at':datetime.now(timezone.utc).isoformat(),'supervisor':'current_user_scheduled_task'}
    try:observation['database_ready']=ensure_existing_database()
    except Exception as exc:observation['database_ready']=False;observation['database_error']=type(exc).__name__
    login=ensure_service(ROOT.parent/'scripts/weread_local.py',['serve'],ROOT/'logs/weread.pid','weread',18771,'/api/agent-status')
    if login.get('started_pid'):observation['weread_started_pid']=login['started_pid']
    port=int(os.getenv('WI_PORT','18780'))
    agent=ensure_service(ROOT/'server.py',[],ROOT/'logs/server.pid','server',port,'/api/health','wechat_intelligence',
                         allow_start=observation['database_ready'])
    if agent.get('started_pid'):observation['agent_started_pid']=agent['started_pid']
    observation['agent']=agent
    observation['login']=login
    observation['health']=agent['health']
    observation['login_service_running']=login['state']=='READY'
    record_observation(observation)


if __name__=='__main__':
    if sys.argv[1:]==['--agent-only']:agent_only()
    elif sys.argv[1:]:raise SystemExit('Unsupported supervisor arguments')
    else:main()

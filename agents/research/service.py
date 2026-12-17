"""Per-user background host. Owns only its own API/worker child processes.

Task Scheduler starts this executable independently of Codex. A process-held OS
file lock prevents duplicate hosts; no unrelated process is stopped or adopted.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data/service'
DATA.mkdir(parents=True, exist_ok=True)
lock = (DATA / 'host.lock').open('a+b')
lock.seek(0, 2)
if not lock.tell():
    lock.write(b'0')
    lock.flush()
lock.seek(0)
try:
    if os.name == 'nt':
        import msvcrt
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(0)

# Scope storage and temporary memory spill to this research project only.
runtime_settings={}
for line in (ROOT/'.env').read_text('utf-8').splitlines():
    if '=' in line and not line.lstrip().startswith('#'):
        key,value=line.split('=',1)
        if key in ('RT_DATA_DIR','RT_RAW_DIR','RT_WORK_DIR'):
            runtime_settings[key]=value.strip().strip("\"'")
work_root=Path(runtime_settings.get('RT_WORK_DIR',str(ROOT/'data/work'))).resolve()
for name in ('tmp','pycache','spill'):(work_root/name).mkdir(parents=True,exist_ok=True)
env = dict(os.environ, RT_WORKER='0', PYTHONUNBUFFERED='1')
env.update(runtime_settings)
env.update(TEMP=str(work_root/'tmp'),TMP=str(work_root/'tmp'),PYTHONPYCACHEPREFIX=str(work_root/'pycache'))
python = Path(sys.executable).with_name('python.exe') if os.name == 'nt' else Path(sys.executable)
children = {}
handles = {}
flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def launch(name, script, args=None):
    # Append logs across restarts; never replace prior task/extraction evidence.
    if name in handles:
        handles[name].close()
    log = (DATA / (name + '.log')).open('ab', buffering=0)
    handles[name]=log
    proc = subprocess.Popen([str(python), str(ROOT / script)]+(args or []), cwd=ROOT, env=env,
                            stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags)
    children[name] = proc


try:
    while True:
        definitions=[('worker_'+role,'stage_worker.py',['--role',role]) for role in
                     ('historical','normalization','fulltext','github','linking','incremental')]+[('api','run.py',[]),('author_collection','run_author_batch.py',[])]
        for name, script, args in definitions:
            if name not in children or children[name].poll() is not None:
                launch(name, script,args)
        state = {'host_pid': os.getpid(), 'heartbeat': datetime.now(timezone.utc).isoformat(),
                 'children': {name: {'pid': process.pid, 'running': process.poll() is None} for name, process in children.items()},
                 'installation': 'per-user Task Scheduler', 'port': 18790}
        temporary = DATA / 'runtime.tmp'
        temporary.write_text(json.dumps(state), encoding='utf-8')
        os.replace(temporary, DATA / 'runtime.json')
        time.sleep(5)
finally:
    # Only Popen handles created by this host may be terminated.
    for proc in children.values():
        if proc.poll() is None:
            proc.terminate()
    for handle in handles.values():
        handle.close()
    lock.close()

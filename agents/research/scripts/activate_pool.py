"""Activate revised host code, verifying the exact owned host and children."""
import json
import time
from pathlib import Path
import psutil
import win32com.client
ROOT=Path(__file__).resolve().parents[1]

if __name__=='__main__':
    path=ROOT/'data/service/runtime.json'
    before=json.loads(path.read_text('utf-8'))
    scheduler=win32com.client.Dispatch('Schedule.Service');scheduler.Connect()
    task=scheduler.GetFolder('\\').GetTask('ResearchTechnologyIntelligenceAgent')
    if str(ROOT/'service.py') not in task.Definition.Actions.Item(1).Arguments:
        raise RuntimeError('Unrelated task preserved')
    children=[]
    try:
        host=psutil.Process(before['host_pid'])
        if str(ROOT/'service.py') not in host.cmdline():
            raise RuntimeError('Host PID identity mismatch; preserved')
        for child in host.children():
            if any(str(ROOT/script) in child.cmdline() for script in ('run.py','worker_main.py','stage_worker.py')):
                children.append(child)
        task.Stop(0)
        if host.is_running():
            host.terminate()
        try:host.wait(8)
        except psutil.TimeoutExpired:raise RuntimeError('Owned host did not exit; no duplicate started')
    except psutil.NoSuchProcess:
        pass
    for child in children:
        try:child.terminate()
        except psutil.NoSuchProcess:pass
    task.Run('')
    deadline=time.monotonic()+25
    latest=None
    while time.monotonic()<deadline:
        time.sleep(1)
        latest=json.loads(path.read_text('utf-8'))
        if latest['host_pid']!=before['host_pid'] and len(latest['children'])==7:
            break
    if not latest or latest['host_pid']==before['host_pid'] or len(latest['children'])!=7:
        raise RuntimeError('Six-role host not yet verified; inspect native task/runtime')
    print(json.dumps({'previous_host':before['host_pid'],'runtime':latest,'task_state':task.State,'last_task_result':task.LastTaskResult}),flush=True)

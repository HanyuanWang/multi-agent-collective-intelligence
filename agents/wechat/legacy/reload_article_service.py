"""Drain this service's persistent jobs before loading a repaired worker."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import json,time,subprocess,hashlib
from datetime import datetime,timezone
import wi_db as db
from wi_channels import sanitize
from ensure_running import health,launch

def main():
    folder=Path(sys.argv[1]).resolve()
    if not folder.is_relative_to(ROOT):raise ValueError('Evidence must stay within this project')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    target=folder/('worker-reload-'+stamp+'.json')
    receipt={'started_at':datetime.now(timezone.utc).isoformat(),'held':[],'restored':[],'success':False}
    held={}
    try:
        deadline=time.monotonic()+55
        while True:
            with db.connection() as conn:
                pending=conn.execute("UPDATE jobs SET paused=true WHERE NOT paused AND status IN ('queued','retry_wait') RETURNING id,kind,status,payload,network_attempts,attempts").fetchall()
                for job in pending:
                    held[job['id']]={**job,'payload_sha256':hashlib.sha256(json.dumps(job['payload'],sort_keys=True,default=str).encode()).hexdigest()}
                running=conn.execute("SELECT id,kind,lease_until FROM jobs WHERE status='running'").fetchall()
            receipt['held']=list(held.values());receipt['running_at_last_check']=running
            target.write_text(json.dumps(sanitize(receipt),ensure_ascii=False,indent=2,default=str),encoding='utf-8')
            if not running:break
            if time.monotonic()>deadline:raise RuntimeError('Active request did not drain; process preserved')
            time.sleep(2)
        pid=int((ROOT/'logs/server.pid').read_text().strip())
        expected=str(ROOT/'server.py').lower()
        check=subprocess.run(['powershell','-NoProfile','-Command',f"[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); Get-CimInstance Win32_Process -Filter 'ProcessId={pid}' | Select-Object Name,CommandLine | ConvertTo-Json -Compress"],capture_output=True,text=True,encoding='utf-8-sig',creationflags=subprocess.CREATE_NO_WINDOW,check=True)
        proc=json.loads(check.stdout)
        if proc['Name'].lower()!='python.exe' or expected not in proc['CommandLine'].lower():raise RuntimeError('Recorded PID does not match this exact service; preserved')
        subprocess.run(['powershell','-NoProfile','-Command',f'Stop-Process -Id {pid} -ErrorAction Stop'],creationflags=subprocess.CREATE_NO_WINDOW,check=True)
        receipt['old_pid']=pid
        receipt['new_pid']=launch(ROOT/'server.py',[],ROOT/'logs/server.pid','server')
        for _ in range(30):
            state=health(18780,'/api/health')
            if state and state.get('schema')=='wechat_intelligence' and state.get('worker_alive'):
                receipt['health']=state;receipt['success']=True;break
            time.sleep(1)
        if not receipt['success']:raise RuntimeError('Repaired service health not confirmed; queue remains held for supervisor recovery')
    except Exception as exc:
        receipt['error']=str(exc)
    finally:
        # A failed drain leaves the original process running. A failed startup
        # stays paused rather than losing work or claiming deployment success.
        if receipt['success'] or 'old_pid' not in receipt:
            with db.connection() as conn:
                for item in held.values():
                    row=conn.execute("UPDATE jobs SET paused=false WHERE id=%s AND paused RETURNING id",(item['id'],)).fetchone()
                    if row:receipt['restored'].append(row['id'])
        receipt['finished_at']=datetime.now(timezone.utc).isoformat()
        target.write_text(json.dumps(sanitize(receipt),ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'success':receipt['success'],'held':len(held),'restored':len(receipt['restored']),'evidence':str(target),'error':receipt.get('error')},ensure_ascii=False))
    return 0 if receipt['success'] else 1

if __name__=='__main__':raise SystemExit(main())

"""Run the full suite and retain its exact output, even on failures."""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

if __name__=='__main__':
    tag=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    result=subprocess.run([sys.executable,'-m','unittest','discover','-s',str(ROOT/'tests'),'-v'],
                          cwd=ROOT.parent,env=dict(os.environ,PYTHONIOENCODING='utf-8'),
                          stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8')
    log=ROOT/'data/acceptance'/('test-suite-'+tag+'.log')
    with log.open('x',encoding='utf-8') as target:
        target.write(result.stdout)
    counts=re.search(r'Ran (\d+) tests in ([\d.]+)s',result.stdout)
    record={'exit_code':result.returncode,'passed':result.returncode==0,'log':str(log),
            'test_count':int(counts[1]) if counts else None,'duration_seconds':float(counts[2]) if counts else None,
            'boundary':'Synthetic network fixtures and isolated real PostgreSQL; not live-source proof'}
    with log.with_suffix('.json').open('x',encoding='utf-8') as target:
        json.dump(record,target,ensure_ascii=False,indent=2)
    print(json.dumps(record),flush=True)
    print('\n'.join(result.stdout.splitlines()[-10:]),flush=True)
    sys.exit(result.returncode)

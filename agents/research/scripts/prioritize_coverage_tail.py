"""Promote only already acquired official-tail handoffs after a verified backup."""
import hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent.tail_priority import prioritize

if __name__=='__main__':
    report=prioritize()
    target=ROOT/'data/acceptance'/('official-tail-priority-activation-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    raw=json.dumps(report,ensure_ascii=False,indent=2,default=str).encode('utf-8')
    with target.open('xb') as output:output.write(raw);output.flush();os.fsync(output.fileno())
    print(json.dumps({'record':str(target),'sha256':hashlib.sha256(raw).hexdigest(),**report},ensure_ascii=False,default=str),flush=True)

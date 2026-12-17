"""Read-only acceptance evaluation; does not enqueue work or pass a corpus."""
import json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import acceptance,store
campaign=store.one('SELECT id FROM historical_campaigns ORDER BY created_at DESC LIMIT 1')
result=acceptance.evaluate(campaign['id'])
path=ROOT/'data/acceptance'/('acceptance-probe-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
path.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
print(json.dumps({'path':str(path),'state':result['state'],'passed':result['passed'],
 'levels':{k:v['passed'] for k,v in result['levels'].items()},'blockers':result['blockers'],
 'known_positives':result['levels']['configured_metadata_sources']['known_organization_positives']['verified_known_positives']},ensure_ascii=False,default=str),flush=True)

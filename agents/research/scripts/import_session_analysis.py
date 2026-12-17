"""Validate reviewed full-text session findings; --apply publishes a new version."""
import argparse,hashlib,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent.reviewed_analysis import ingest

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--draft',required=True)
    parser.add_argument('--review',required=True);parser.add_argument('--apply',action='store_true')
    args=parser.parse_args();result=ingest(args.draft,args.review,args.apply)
    raw=json.dumps(result,ensure_ascii=False,indent=2,default=str).encode('utf8')
    path=ROOT/'data/acceptance'/('session-analysis-'+('applied-' if args.apply else 'preview-')+
        datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with path.open('xb') as stream:stream.write(raw)
    print(json.dumps({'proof':str(path),'sha256':hashlib.sha256(raw).hexdigest(),
        'analysis_version_id':result.get('analysis_version_id'),'findings':result['findings'],
        'experiments':result['new_experiments'],'external_model_calls':0},ensure_ascii=False))

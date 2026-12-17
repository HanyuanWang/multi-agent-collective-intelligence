"""Persistent full/incremental topic index job; safe to rerun after interruption."""
import argparse,json,os,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps')]
from dotenv import dotenv_values
for key,value in dotenv_values(ROOT/'.env').items():
    if key.startswith('RT_') and value is not None:os.environ.setdefault(key,value)
from rt_agent.topic_index import build
from rt_agent.topic_search import status

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['build','incremental','status','watch']);p.add_argument('--dimensions',type=int,default=128);p.add_argument('--batch-size',type=int,default=1000);p.add_argument('--new-generation',action='store_true');p.add_argument('--interval',type=int,default=1800);p.add_argument('--scan-only',action='store_true');args=p.parse_args()
    if args.action=='status':print(json.dumps(status(),ensure_ascii=False,indent=2))
    else:
        while True:
            result=build(mode='full' if args.action=='build' or not status()['ready'] else 'incremental',dimensions=args.dimensions,batch_size=args.batch_size,resume=not args.new_generation,stop_after_scan=args.scan_only)
            print(json.dumps(result,ensure_ascii=False,indent=2))
            if args.action!='watch':break
            time.sleep(max(60,args.interval))

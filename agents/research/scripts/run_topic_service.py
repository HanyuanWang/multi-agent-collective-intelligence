"""Windowless scheduled entry point with persistent local execution logs."""
import argparse
import os
from pathlib import Path
import runpy
import sys
import time
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('component',choices=('index','discovery'))
    args=parser.parse_args()
    sys.path[:0]=[str(ROOT),str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps')]
    from dotenv import dotenv_values
    for key,value in dotenv_values(ROOT/'.env').items():
        if key.startswith('RT_') and value is not None:os.environ.setdefault(key,value)
    runtime=Path(os.environ.get('RT_DATA_DIR','D:/ResearchTechnologyIntelligenceAgent-runtime/data'))
    logs=runtime/'service';logs.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    log=logs/('topic-'+args.component+'.log')
    # Preserve historical logs; roll only at process startup, never truncate.
    if log.exists() and log.stat().st_size>8*1024*1024:
        log.rename(log.with_name(log.stem+'-'+stamp+'.log'))
    with log.open('a',encoding='utf-8',buffering=1) as output:
        sys.stdout=sys.stderr=output
        print('\nSERVICE START',stamp,args.component,'pid',os.getpid(),flush=True)
        target=ROOT/'scripts'/('topic_index.py' if args.component=='index' else 'topic_discovery_worker.py')
        sys.argv=[str(target),*(['watch','--interval','7200'] if args.component=='index' else ['--loop'])]
        failures=0
        while True:
            try:
                runpy.run_path(str(target),run_name='__main__')
                break
            except (KeyboardInterrupt,SystemExit):
                raise
            except Exception as exc:
                failures+=1
                delay=min(60,2**min(failures,6))
                # Keep the background task alive across transient DB/file locks.
                # Phase checkpoints remain owned by the underlying indexer.
                print('SERVICE RETRY',datetime.now(timezone.utc).isoformat(),
                      type(exc).__name__,'delay_seconds',delay,flush=True)
                time.sleep(delay)
        print('SERVICE EXIT',datetime.now(timezone.utc).isoformat(),flush=True)

if __name__=='__main__':main()

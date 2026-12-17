"""Standalone role entrypoint for the historical research database."""
import argparse
import logging
import signal
import sys
import threading
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import pipeline,store

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--role',choices=pipeline.ROLES,required=True)
    args=parser.parse_args()
    __import__('os').environ['RT_WORKER_ROLE']=args.role
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    stop=threading.Event()
    signal.signal(signal.SIGTERM,lambda *_:stop.set());signal.signal(signal.SIGINT,lambda *_:stop.set())
    store.migrate()
    try:
        pipeline.loop(args.role,stop)
    except Exception:
        logging.exception('Worker role stopped; native host will restart: %s',args.role)
        raise

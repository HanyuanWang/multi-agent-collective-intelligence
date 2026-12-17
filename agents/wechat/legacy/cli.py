"""Local operational CLI; all queue entries persist in PostgreSQL."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import argparse
import json
import wi_db as db
import wi_worker as worker


def main():
    parser=argparse.ArgumentParser(description='微信公众号投研情报 Agent')
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('init');sub.add_parser('status');sub.add_parser('worker')
    acquire=sub.add_parser('submit');acquire.add_argument('urls',nargs='+');acquire.add_argument('--kind',choices=['wechat','official'],default='wechat');acquire.add_argument('--metadata-only',action='store_true');acquire.add_argument('--refresh',action='store_true')
    search=sub.add_parser('search');search.add_argument('query');search.add_argument('--account',default='')
    imp=sub.add_parser('import');imp.add_argument('file');imp.add_argument('--url',default='');imp.add_argument('--metadata-only',action='store_true')
    args=parser.parse_args()
    db.migrate()
    if args.command=='init':
        import wi_registry
        result=wi_registry.import_original()
    elif args.command=='status':
        result={'articles':db.one('SELECT count(*) AS n FROM articles')['n'],
                'facts':db.one('SELECT count(*) AS n FROM facts')['n'],
                'queue':db.rows('SELECT status,count(*) AS n FROM jobs GROUP BY status'),
                'sources':db.one('SELECT count(*) AS n,count(*) FILTER(WHERE enabled) AS monitoring FROM sources')}
    elif args.command=='submit':
        result=[worker.submit(u,args.kind,not args.metadata_only,refresh=args.refresh) for u in args.urls]
    elif args.command=='search':
        result=db.enqueue('discover',{'query':args.query,'account':args.account},'search:'+db.uid())
    elif args.command=='import':
        from wi_acquisition import import_file
        path=Path(args.file); doc=import_file(path.name,path.read_bytes(),args.url,not args.metadata_only)
        result=worker.save_and_extract(doc,{'id':None})
    else:
        print('持久后台 worker 已启动；Ctrl+C 停止，不会清空队列',flush=True)
        try:worker.loop()
        except KeyboardInterrupt:worker.STOP.set()
        return
    print(json.dumps(result,ensure_ascii=False,indent=2,default=str))


if __name__=='__main__': main()

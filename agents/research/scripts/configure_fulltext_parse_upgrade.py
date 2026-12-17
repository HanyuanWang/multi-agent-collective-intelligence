"""Freeze all existing sections-1.4 HTML papers for independent offline upgrades."""
import argparse,gzip,hashlib,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import acquisition,history,store


def main(apply=False):
    with store.connection() as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        c.execute("SET LOCAL statement_timeout='20s'")
        rows=c.execute("""SELECT a.id artifact_id,a.artifact_key,a.title,a.current_version,v.*
            FROM research_artifacts a JOIN artifact_versions v ON v.id=a.current_version
            WHERE a.kind='paper' AND a.artifact_key LIKE 'arxiv:%%'
            AND v.document->>'content_status'='fulltext_acquired' AND v.document->'coverage'->>'format'='html'
            AND v.document->>'extractor_version' IN ('sections-1.4','sections-1.5') ORDER BY a.artifact_key""").fetchall()
    result={'checked_at':store.timestamp(),'apply':apply,'existing_source_count':len(rows),
        'scope':'All frozen acquired arXiv HTML documents with parsers sections-1.4/1.5; future acquisition uses the current parser',
        'external_calls':0,'original_versions_deleted':0,'tasks':[]}
    tag=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ');folder=ROOT/'data/acceptance'
    if apply:
        backup=folder/('before-offline-fulltext-parse-'+tag+'.json.gz')
        with backup.open('xb') as stream:
            stream.write(gzip.compress(json.dumps({'versions':rows},ensure_ascii=False,default=str).encode('utf8')))
        result['backup']={'path':str(backup),'sha256':hashlib.sha256(backup.read_bytes()).hexdigest()}
        with store.connection() as c:
            for row in rows:
                key='offline-html-parse-upgrade:'+acquisition.EXTRACTOR_VERSION+':'+row['current_version']
                task=history.enqueue(c,'historical','fulltext_html_parse_upgrade',key,
                    {'source_version_ids':[row['current_version']],'priority':'user_requested','external_calls':0})
                result['tasks'].append({'task_id':task,'artifact_key':row['artifact_key'],
                    'source_version_id':row['current_version'],'original_artifact_id':row['artifact_id']})
    raw=json.dumps(result,ensure_ascii=False,indent=2,default=str).encode('utf8')
    path=folder/('offline-fulltext-parse-configuration-'+('applied-' if apply else 'preview-')+tag+'.json')
    with path.open('xb') as stream:stream.write(raw)
    print(json.dumps({'proof':str(path),'sha256':hashlib.sha256(raw).hexdigest(),
        'source_versions':len(rows),'native_tasks':len(result['tasks'])},ensure_ascii=False))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true')
    main(parser.parse_args().apply)

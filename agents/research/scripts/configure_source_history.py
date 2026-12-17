"""Dry default; preserve prior registry/tasks before seeding all52 inventories."""
import argparse,gzip,hashlib,json,os,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import source_history_inventory as inventory,store


def write(prefix,value,compressed=False):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode('utf-8')
    body=gzip.compress(raw,mtime=0) if compressed else raw
    p=ROOT/'data/acceptance'/(prefix+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+('.json.gz' if compressed else '.json'))
    with p.open('xb') as stream:stream.write(body);stream.flush();os.fsync(stream.fileno())
    if hashlib.sha256(p.read_bytes()).digest()!=hashlib.sha256(body).digest():raise ValueError('Backup integrity failed')
    return {'path':str(p),'sha256':hashlib.sha256(body).hexdigest()}


def main(apply=False):
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        sources=conn.execute("SELECT * FROM source_registry WHERE config->>'owner_agent'='research-technology' AND config->>'priority' IN ('P0','P1') ORDER BY id").fetchall()
        ids=[s['id'] for s in sources]
        existing=conn.execute("SELECT * FROM pipeline_queue WHERE kind='official_inventory' AND payload->>'registry_source_id'=ANY(%s)",(ids,)).fetchall()
        monitors=conn.execute('SELECT * FROM monitor_subscriptions WHERE source_id=ANY(%s)',(ids,)).fetchall()
    report={'checked_at':store.timestamp(),'apply':apply,'source_count':len(sources),
      'author_sources':sum(s['config']['category'].startswith('09') for s in sources),
      'institution_sources':sum(not s['config']['category'].startswith('09') for s in sources),
      'existing_inventory_tasks':len(existing),'source_scope_not_entity_completeness':True,
      'whole_institution_or_person_complete_claimed':False,'source_ids':ids}
    if len(sources)!=52:raise ValueError('Original complete52-source research whitelist not present')
    if apply:
        backup=write('source-history-before-configuration',{'sources':sources,'existing_tasks':existing,'existing_monitors':monitors},True)
        report['backup']=backup
        store.migrate()
        report['inventories']=inventory.seed()
    else:
        report['proposed']=[{'source_id':s['id'],'name':s['config']['name'],'original_url':s['config']['original_url'],
          'scope':inventory.author_scope(dict(s['config'],source_id=s['id']),inventory.history.START,inventory.history.END)
            if s['config']['category'].startswith('09') else {'provider':'official_publications','url':s['config']['original_url'],'no_page_cap':True}}
          for s in sources]
    proof=write('source-history-configuration-'+('applied' if apply else 'dry-run'),report)
    print(json.dumps({'proof':proof,'sources':len(sources),'authors':report['author_sources'],
      'institutions':report['institution_sources'],'created_inventory_count':sum(i['new_inventory'] for i in report.get('inventories',[]))},ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--apply',action='store_true');main(parser.parse_args().apply)

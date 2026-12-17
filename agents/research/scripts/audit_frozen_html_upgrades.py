"""Independent read-only verification of frozen offline HTML upgrade cohorts."""
import gzip, hashlib, json, sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path('D:/YanXu/investment-agent/research-technology')
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store

folder=ROOT/'data/acceptance'
configs=[folder/'offline-fulltext-parse-configuration-applied-20261104T044525852001Z.json',
         folder/'offline-fulltext-parse-configuration-applied-20261104T052541021272Z.json']
out={'checked_at':store.timestamp(),'production_database_mutations':0,'network_calls':0,
     'maximum_raw_hash_buffer_bytes':1048576,'cohorts':[],'errors':[]}
hashed={}
with store.connection() as c:
    c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
    c.execute("SET LOCAL statement_timeout='20s'")
    for config_path in configs:
        config=json.loads(config_path.read_text('utf8'))
        backup_path=Path(config['backup']['path']); raw=backup_path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=config['backup']['sha256']:
            raise ValueError('Frozen backup SHA mismatch')
        frozen={r['id']:r for r in json.loads(gzip.decompress(raw))['versions']}
        cohort={'configuration':str(config_path),'configuration_sha256':hashlib.sha256(config_path.read_bytes()).hexdigest(),
                'backup':config['backup'],'source_count':len(frozen),'tasks':[], 'states':{}}
        for task_ref in config['tasks']:
            q=c.execute('SELECT id,kind,state,cursor,error FROM pipeline_queue WHERE id=%s',
                        (task_ref['task_id'],)).fetchone()
            source=c.execute('SELECT id,artifact_id,version,raw_sha256,document,extraction FROM artifact_versions WHERE id=%s',
                             (task_ref['source_version_id'],)).fetchone()
            row={'task_id':task_ref['task_id'],'artifact_key':task_ref['artifact_key'],
                 'source_version_id':task_ref['source_version_id'],'state':q['state'] if q else 'missing'}
            try:
                if q is None or source is None:raise ValueError('Frozen task/source missing')
                original=frozen[source['id']]
                for key in ('artifact_id','version','raw_sha256','document','extraction'):
                    if source[key]!=original[key]:raise ValueError('Original source changed: '+key)
                row['original_immutable_fields_equal']=True
                path=Path(source['document']['raw_path'])
                if str(path) not in hashed:
                    h=hashlib.sha256()
                    with path.open('rb') as stream:
                        for block in iter(lambda:stream.read(1048576),b''):h.update(block)
                    hashed[str(path)]=h.hexdigest()
                if hashed[str(path)]!=source['raw_sha256']:raise ValueError('Original raw SHA mismatch')
                row['raw_sha256_recomputed']=source['raw_sha256']
                if q['state']!='completed':
                    row['pending']=True
                else:
                    results=q['cursor'].get('results',[])
                    if len(results)!=1 or q['cursor'].get('offset')!=1:raise ValueError('Invalid final checkpoint')
                    result=results[0]
                    if result.get('source_version_id')!=source['id'] or result.get('network_requests')!=0:
                        raise ValueError('Invalid source or network receipt')
                    row['result']=result
                    if result['status']=='parsed_source_upgraded':
                        new=c.execute('SELECT artifact_id,raw_sha256,document,extraction FROM artifact_versions WHERE id=%s',
                                      (result['new_version_id'],)).fetchone()
                        if not new or new['artifact_id']!=source['artifact_id'] or new['raw_sha256']!=source['raw_sha256']:
                            raise ValueError('Upgrade/source identity mismatch')
                        old_sections=source['document'].get('sections',[])
                        new_sections=new['document'].get('sections',[])
                        if new_sections[:len(old_sections)]!=old_sections:raise ValueError('Original section prefix changed')
                        # The frozen sections-1.5 cohort predates the generic
                        # readable-DOM upgrade and records only listing additions.
                        expected_added=result.get('sections_added',result.get('listing_sections_added'))
                        if expected_added is None or len(new_sections)-len(old_sections)!=expected_added:raise ValueError('Section count mismatch')
                        added=new_sections[len(old_sections):]
                        if any(s.get('locator',{}).get('type') not in ('html_code_listing','html_recovered_text') for s in added):
                            raise ValueError('Unexpected added section')
                        if source['extraction'].get('coverage',{}).get('deep_analysis_complete'):
                            if new['extraction'].get('coverage',{}).get('deep_analysis_complete'):
                                raise ValueError('New source text incorrectly preserves old complete analysis')
                        row['append_only_upgrade_verified']=True
            except Exception as exc:
                row['error']=str(exc);out['errors'].append({'task_id':task_ref['task_id'],'error':str(exc)})
            cohort['tasks'].append(row)
        cohort['states']=dict(Counter(r['state'] for r in cohort['tasks']))
        cohort['statuses']=dict(Counter(r.get('result',{}).get('status','pending') for r in cohort['tasks']))
        cohort['all_complete_and_preserved']=not any(r.get('error') or r['state']!='completed' for r in cohort['tasks'])
        out['cohorts'].append(cohort)
out['unique_raw_files_rehashed']=len(hashed)
out['all_frozen_cohorts_passed']=not out['errors'] and all(x['all_complete_and_preserved'] for x in out['cohorts'])
raw=json.dumps(out,ensure_ascii=False,indent=2,default=str).encode('utf8')
path=folder/('offline-html-cohorts-final-independent-audit-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
with path.open('xb') as stream:stream.write(raw)
print(json.dumps({'proof':str(path),'sha256':hashlib.sha256(raw).hexdigest(),
    'passed':out['all_frozen_cohorts_passed'],'cohorts':[{k:v for k,v in x.items() if k!='tasks'} for x in out['cohorts']],
    'unique_raw_files_rehashed':len(hashed),'errors':out['errors']},ensure_ascii=False,default=str))

"""Re-extract explicit source associations from verified native cache assets.

No network requests, no new candidates and no date edits. Original source
timestamps and observations remain; new local processing gets its own job/log.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from datetime import datetime,timezone
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import acquisition,history,monitor_store as ms,official_inventory,research_search,store


def cached_response(url):
    metadata_path=acquisition.data_dir()/'http-cache'/(hashlib.sha256(url.encode()).hexdigest()+'.json')
    metadata=json.loads(metadata_path.read_text('utf-8'))
    raw_path=Path(metadata['raw_path']).resolve()
    if not raw_path.is_relative_to((acquisition.data_dir()/'raw').resolve()):
        raise ValueError('Cached raw path is outside this research service raw asset directory')
    if not re.fullmatch('[a-f0-9]{64}',raw_path.name):
        raise ValueError('Cached raw asset lacks a content-addressed SHA256 name')
    raw=raw_path.read_bytes();digest=hashlib.sha256(raw).hexdigest()
    if digest!=raw_path.name:raise ValueError('Cached raw asset SHA256 mismatch')
    if not metadata.get('checked_at'):raise ValueError('Original native source-check timestamp is missing')
    datetime.fromisoformat(metadata['checked_at'].replace('Z','+00:00'))
    source_url=metadata.get('url')
    if not source_url or urlsplit(source_url).hostname!=urlsplit(url).hostname:
        raise ValueError('Cached source domain differs from the requested verified source')
    return {'url':source_url,'body':raw,'raw_path':str(raw_path),'raw_sha256':digest,
       'fetched_at':metadata['checked_at'],'cache_metadata_path':str(metadata_path.resolve()),
       'source_time_basis':'actual_original_native_HTTP_cache_checked_at; not current re-extraction time'}


def run(identity,apply=False):
    org=official_inventory.organization(identity)
    entity=store.one("SELECT * FROM research_entities WHERE identity_key=%s AND entity_type='organization'",(identity,))
    if not entity:raise ValueError('Existing explicitly registered organization is required')
    tasks=store.rows("SELECT payload,cursor FROM pipeline_queue WHERE kind='official_inventory'")
    visited=[url for task in tasks if task['payload'].get('organization_id')==identity for url in task['cursor'].get('visited',[])]
    urls=list(dict.fromkeys(org['inventory_urls']+[entry['source_url'] for entry in org['outputs']]+visited))
    result={'checked_at':store.timestamp(),'organization_id':identity,'apply':apply,'source_pages':[],
       'associations':[],'missing_candidates':[],'failures':[],'network_requests':0,'candidate_mutations':0,'date_mutations':0,
       'boundary':'Local cached re-extraction only; existing source records/observations retained. Known source pages are not an organization-wide denominator.'}
    job_id=store.identifier()
    if apply:
        store.one('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
           VALUES(%s,'backfill','pipeline_managed','cached_organization_evidence',%s,%s,'pipeline_reference') RETURNING id''',
           (job_id,Jsonb({'provider':'local_cached_reextraction','organization_id':identity,'network_requests':0}),Jsonb({'whole_task_item_limit':None})))
        result['job_id']=job_id
    for url in urls:
        try:
            source=cached_response(url)
            found=official_inventory.parse_page(org,source)
            page={key:source[key] for key in ('url','raw_sha256','raw_path','fetched_at','cache_metadata_path','source_time_basis')}
            page.update(references=len(found['references']),research_previews=len(found['previews']),raw_sha256_verified=True)
            result['source_pages'].append(page)
            associations=[]
            for reference in found['references']:
                paper=store.one("SELECT * FROM research_candidates WHERE candidate_key=%s AND kind='paper'",('arxiv:'+reference['arxiv_id'],))
                if not paper:
                    result['missing_candidates'].append({'source_url':url,'arxiv_id':reference['arxiv_id']});continue
                associations.append((paper,reference['evidence'],reference['relation_type'],reference['project_aliases']))
            for preview in found['previews']:
                candidate=store.one('SELECT * FROM research_candidates WHERE canonical_url=%s AND kind=%s',(preview['url'],'research_output'))
                if not candidate:
                    result['missing_candidates'].append({'source_url':url,'output_url':preview['url']});continue
                proof=official_inventory._proof(source,preview['title'],{'type':'html','selector':'h1'},preview['url'])
                associations.append((candidate,proof,'official_research_listing',[]))
            for candidate,proof,relation_type,aliases in associations:
                proof=dict(proof,transport='local_cached_reextraction',source_time_basis=source['source_time_basis'],
                           cache_metadata_path=source['cache_metadata_path'],reextraction_job_id=job_id if apply else None)
                prior=store.one('''SELECT id,evidence FROM research_entity_evidence
                  WHERE version_id=%s AND entity_id=%s AND relation_type=%s''',
                  (candidate['current_metadata_version'],entity['id'],relation_type))
                record={'candidate_id':candidate['id'],'candidate_key':candidate['candidate_key'],
                   'metadata_version_id':candidate['current_metadata_version'],'relation_type':relation_type,
                   'project_aliases':aliases,'source_url':proof['source_url'],'raw_sha256':proof['raw_sha256'],
                   'original_source_checked_at':proof['fetched_at'],
                   'previous_evidence_hash':ms.digest(prior['evidence']) if prior else None}
                if apply:
                    relation=research_search.register_paper_reference(entity['id'],candidate['id'],proof,
                       relation_type,aliases,candidate['current_metadata_version'])
                    record.update(relation_id=relation['id'],new_evidence_hash=ms.digest(relation['evidence']))
                    store.event(job_id,'cached_source_association','saved',
                        '从已验证缓存重新提取来源别名；保留原源端时间、元数据、日期及旧关联观察',record)
                result['associations'].append(record)
        except Exception as exc:
            error={'source_url':url,'code':getattr(exc,'code',type(exc).__name__),'message':str(exc)}
            result['failures'].append(error)
            if apply:store.event(job_id,'cached_source_association','failed','本页重新提取失败；未伪造关联',error)
    result['result']='PASS_CACHED_RECONCILIATION' if not result['failures'] and not result['missing_candidates'] else 'COMPLETED_WITH_GAPS'
    if apply:
        store.one("UPDATE research_jobs SET status=%s,stage='cached_organization_evidence_reconciled',last_success_at=now() WHERE id=%s RETURNING id",
                  ('completed' if result['result']=='PASS_CACHED_RECONCILIATION' else 'completed_with_gaps',job_id))
        history.event(job_id,'linking','cached_organization_evidence_reconciled',
           'completed' if result['result']=='PASS_CACHED_RECONCILIATION' else 'completed_with_gaps',
           {'source_pages':len(result['source_pages']),'associations':len(result['associations']),
            'failures':result['failures'],'missing_candidates':result['missing_candidates'],'network_requests':0,
            'not_new_source_freshness':True,'candidate_and_date_mutations':0})
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--organization',default='organization:graceim.ai')
    parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    result=run(args.organization,args.apply)
    path=ROOT/'data/acceptance'/('cached-organization-evidence-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with path.open('x',encoding='utf-8') as output:json.dump(result,output,ensure_ascii=False,indent=2,default=str)
    print(json.dumps({'record':str(path),'result':result['result'],'sources':len(result['source_pages']),
      'associations':len(result['associations']),'failures':result['failures'],'missing_candidates':result['missing_candidates'],
      'network_requests':0,'candidate_and_date_mutations':0},ensure_ascii=False,default=str),flush=True)
    raise SystemExit(0 if result['result']=='PASS_CACHED_RECONCILIATION' else 2)

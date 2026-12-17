"""Reparse the complete retained official ACL website catalog distribution.

The website catalog is independent of the later frozen Git XML tree. This audit
never declares the unfinished Git tree complete or derives a paper denominator
from local candidate counts.
"""
import hashlib,json,os,sys,uuid
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import acceptance,acquisition,public_sources,store
CATALOG='ae355dba4d1b4139b13f790f5066528f'
def body(source):
    path=Path(source['raw_path']).resolve()
    if not acquisition.allowed_raw_path(path):raise ValueError('Raw source path outside preserved evidence roots')
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=source['raw_sha256']:raise ValueError('Raw source SHA differs')
    return {'body':raw,**source}
def main():
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='20s'")
        root=conn.execute('SELECT * FROM pipeline_queue WHERE id=%s',(CATALOG,)).fetchone()
        event_ids=root['cursor']['event_tasks']
        events=conn.execute('SELECT id,state,payload,cursor,error FROM pipeline_queue WHERE id=ANY(%s)',(event_ids,)).fetchall()
        volume_ids=sorted({i for e in events for i in e['cursor'].get('volume_tasks',[])})
        volumes=conn.execute('SELECT id,state,payload,cursor,error FROM pipeline_queue WHERE id=ANY(%s)',(volume_ids,)).fetchall()
        xml=conn.execute('SELECT id,state,cursor,error,next_run_at FROM pipeline_queue WHERE id=%s',('8053ee5d5cc749b9a7f79927ad8df30d',)).fetchone()
    scope=root['payload']['scope'];years=scope['years'];source=root['cursor']['catalog']['source']
    catalog=public_sources.parse_catalog(body(source),years)
    catalog_urls={e['url'] for e in catalog['events']};declared={e['url'] for e in root['cursor']['catalog']['events']}
    events_exact=(catalog_urls==declared=={e['payload']['event_url'] for e in events}
      and len(events)==len(event_ids)==len(set(event_ids))==len(catalog_urls)
      and root['state']=='completed' and root['cursor'].get('event_manifest_frozen'))
    checks=[];url_events={};task_by_id={v['id']:v for v in volumes};source_urls=set()
    for event in events:
        frozen=event['cursor']['event'];parsed=public_sources.parse_event(body(frozen['source']),years)
        source_urls.add(frozen['source']['url'])
        expected=[v['url'] for v in parsed['volumes']];kept=[v['url'] for v in frozen['volumes']]
        linked=[task_by_id[i]['payload']['scope']['volume_url'] for i in event['cursor'].get('volume_tasks',[]) if i in task_by_id]
        good=bool(event['state']=='completed' and event['cursor'].get('event_enumerated')
          and event['payload'].get('manifest_task_id')==CATALOG
          and event['payload']['catalog_source']['raw_sha256']==source['raw_sha256']
          and Counter(expected)==Counter(kept)==Counter(linked))
        for url in expected:url_events.setdefault(url,set()).add(frozen['source']['url'])
        checks.append({'event_task_id':event['id'],'source_url':frozen['source']['url'],
          'raw_sha256':frozen['source']['raw_sha256'],'source_volume_count':len(expected),
          'all_source_volume_hrefs_preserved':good})
    formal=acceptance._proceedings();native={i['harvest_id']:i for i in formal['inventories']};volume_checks=[]
    for volume in volumes:
        s=volume['payload']['scope'];url=s['volume_url'];row=native.get(volume['id'],{})
        exact=(volume['state']=='completed' and s['provider']=='acl_anthology'
          and s.get('target_start')==scope['target_start'] and s.get('target_end')==scope['target_end']
          and {str(y) for y in s['years']}=={str(y) for y in years}
          and s['website_catalog_source']['raw_sha256']==source['raw_sha256']
          and s['event_source']['url'] in url_events.get(url,set())
          and row.get('bounded_manifest_verified') and not row.get('page_ledger_gaps')
          and not row.get('parse_failures') and not row.get('pending_normalization_pages'))
        volume_checks.append({'harvest_id':volume['id'],'volume_url':url,'source_event_url':s['event_source']['url'],
          'source_event_raw_sha256':s['event_source']['raw_sha256'],'native_page_ledger_and_normalization_verified':bool(exact)})
    volume_urls={v['payload']['scope']['volume_url'] for v in volumes}
    volumes_exact=volume_urls==set(url_events) and len(volume_urls)==len(volumes)==len(volume_ids)
    doc={'checked_at':store.timestamp(),'read_only':True,'production_mutations':0,
      'catalog_task_id':CATALOG,'source_distribution':'official_acl_website_catalog_events_volume_exports',
      'target_start':scope['target_start'],'target_end':scope['target_end'],'requested_years':years,
      'catalog_source':source,'catalog_reparsed_from_original_body':True,'all_source_event_hrefs_preserved':bool(events_exact),
      'source_events_expected':len(catalog_urls),'source_unique_volumes_expected':len(url_events),
      'all_event_to_volume_task_edges_verified':volumes_exact,'event_checks':checks,'volume_checks':volume_checks,
      'source_paper_denominator':None,'whole_provider_history_verified':False,
      'separate_git_xml_manifest':{'harvest_id':xml['id'],'state':xml['state'],
        'source_manifest_collections':len(xml['cursor']['volumes']),'completed_collections':xml['cursor']['volume_index'],
        'remaining_collection_urls':[v['url'] for v in xml['cursor']['volumes'][xml['cursor']['volume_index']:]],
        'error':xml['error'],'next_run_at':xml['next_run_at'],'same_frozen_source_version_as_website':False},
      'boundary':'Every matching event href and its volume hrefs from the frozen official website catalog. Catalog event years are not exact first-submission dates; unknown and boundary publication dates remain explicit. This is not equivalence to the different-time Git XML tree and is not all worldwide AI/NLP publications.'}
    doc['passed']=bool(events_exact and volumes_exact and all(c['all_source_volume_hrefs_preserved'] for c in checks)
      and all(c['native_page_ledger_and_normalization_verified'] for c in volume_checks))
    raw=json.dumps(doc,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode('utf-8')
    p=ROOT/'data/acceptance'/('acl-website-catalog-verified-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    with p.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
    print(json.dumps({'receipt':str(p),'sha256':hashlib.sha256(raw).hexdigest(),'passed':doc['passed'],'source_events':len(catalog_urls),'source_unique_volumes':len(url_events),'event_failures':sum(not c['all_source_volume_hrefs_preserved'] for c in checks),'volume_failures':sum(not c['native_page_ledger_and_normalization_verified'] for c in volume_checks),'separate_git_remaining':len(doc['separate_git_xml_manifest']['remaining_collection_urls'])},ensure_ascii=False),flush=True)
if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
    main()
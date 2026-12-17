"""Read-only known-sample acceptance against the actual service and PostgreSQL.

Four evidenced outputs are positive acceptance samples, never an organization
or global-AI denominator. Source, normalization, association and retrieval are
checked separately. The entire observation is bounded and saved immutably.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
from datetime import datetime,timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store

EXPECTED={
 '2511.18850':{'date':'2025-11-24','version':'v4','project':'CogAlpha'},
 '2607.08332':{'date':'2026-07-09','version':'v3','project':'X-Alpha'},
 '2607.03935':{'date':'2026-07-04','version':'v1','project':'HASE'},
}
PREVIEW='https://graceim.ai/research/microtsm-financial-time-series-market-microstructure/'
OLD_XALPHA='XALPHA: A Memory-Driven AI Quant Researcher for Hypothesis-to-Code Alpha Discovery'


def get_json(base,path,params,deadline):
    remaining=deadline-time.monotonic()
    if remaining<=0:return {'error':'acceptance_observation_deadline','requested_path':path}
    url=base+path+('?' + urlencode(params) if params else '')
    try:
        with urlopen(url,timeout=min(5,remaining)) as response:
            return {'url':url,'http_status':response.status,'body':json.load(response)}
    except HTTPError as exc:return {'url':url,'http_status':exc.code,'error':str(exc)}
    except Exception as exc:return {'url':url,'error':type(exc).__name__+': '+str(exc)}


def database_observation():
    with store.connection() as conn:
        conn.execute("SET LOCAL statement_timeout='4000ms'")
        rows=conn.execute('''SELECT c.id,c.candidate_key,c.kind,c.canonical_url,c.title,c.metadata,
          c.current_metadata_version,to_jsonb(s) AS index_state
          FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id
          WHERE c.candidate_key=ANY(%s) OR c.canonical_url=%s''',
          (['arxiv:'+value for value in EXPECTED],PREVIEW)).fetchall()
        ids=[row['id'] for row in rows]
        relations=conn.execute('''SELECT r.candidate_id,r.version_id,r.relation_type,r.status,r.evidence,
           e.id AS entity_id,e.name AS entity_name,e.identifiers
           FROM research_entity_evidence r JOIN research_entities e ON e.id=r.entity_id
           WHERE r.candidate_id=ANY(%s) AND e.identity_key=%s''',
           (ids,'organization:graceim.ai')).fetchall() if ids else []
        versions=conn.execute('''SELECT candidate_id,id,version_label,source_url,metadata->>'first_submitted_at' AS source_first_date,
          metadata->>'arxiv_id' AS arxiv_id,metadata->>'oai_metadata_prefix' AS metadata_prefix,
          metadata->'version_history' AS version_history FROM candidate_versions WHERE candidate_id=ANY(%s)''',(ids,)).fetchall() if ids else []
        tasks=conn.execute('''SELECT id,role,kind,state,retry_count,error,next_run_at,heartbeat,
            cursor->>'last_success_at' AS last_success_at,cursor->'visited' AS visited,
            cursor->>'offset' AS offset,payload->>'arxiv_id' AS arxiv_id,payload->>'job_id' AS reference_job_id,
            payload->>'organization_id' AS organization_id
          FROM pipeline_queue WHERE kind=ANY(%s) OR id=%s ORDER BY created_at''',
          (['official_inventory','official_inventory_fetch','official_inventory_associate'],
           '68d081c4428f4ada9e474c512c682b46')).fetchall()
        cycles=conn.execute('''SELECT task_id,max(created_at) AS last_completed_cycle FROM pipeline_events
          WHERE task_id=ANY(%s) AND stage='official_inventory_page' AND state='completed' GROUP BY task_id''',
          ([task['id'] for task in tasks if task['kind']=='official_inventory'],)).fetchall()
    return {'records':rows,'organization_relations':relations,'metadata_versions':versions,'tasks':tasks,'native_cycle_completions':cycles}


def record_key(row):
    if row['canonical_url'].rstrip('/')==PREVIEW.rstrip('/'):return 'preview:MicroTSM'
    return row['candidate_key']


def api_observation(base,deadline):
    results={}
    queries=[
      ('organization_gim_ai','/api/candidates',{'q':'GIM AI','kind':'research','limit':100}),
      ('organization_grace','/api/candidates',{'q':'Grace Investment Machine','kind':'research','limit':100}),
      ('organization_gim','/api/candidates',{'q':'GIM','kind':'research','limit':100}),
      ('organization_legal','/api/candidates',{'q':'GIM INTELLIGENCE PTE. LTD.','kind':'research','limit':100}),
      ('target_window','/api/candidates',{'q':'GIM AI','kind':'research','start_date':'2024-11-03','end_date':'2026-11-02','limit':100}),
      ('unified_research','/api/research-results',{'q':'GIM AI','start_date':'2024-11-03','end_date':'2026-11-02','limit':100}),
      ('cogalpha','/api/candidates',{'q':'CogAlpha','kind':'research','limit':100}),
      ('xalpha','/api/candidates',{'q':'XALPHA','kind':'research','limit':100}),
      ('x_alpha','/api/candidates',{'q':'X-Alpha','kind':'research','limit':100}),
      ('historical_xalpha_title','/api/candidates',{'q':OLD_XALPHA,'kind':'research','limit':100}),
      ('hase','/api/candidates',{'q':'HASE','kind':'research','limit':100}),
      ('microtsm','/api/candidates',{'q':'MicroTSM','kind':'research','limit':100}),
    ]
    for name,path,params in queries:
        response=get_json(base,path,params,deadline)
        body=response.pop('body',{})
        response.update(total=body.get('total'),date_filter=body.get('date_filter'),search=body.get('search') or {},
          items=[{key:row.get(key) for key in ('id','candidate_key','kind','canonical_url','title','index_date','date_basis',
                 'date_precision','date_lower_bound','date_upper_bound','submission_date_status','search_match_channels','search_matches')}
                 for row in body.get('items',[])])
        results[name]=response
    return results


def evaluate(db,api):
    checks=[]
    def add(name,passed,details=None):checks.append({'check':name,'passed':bool(passed),'details':details})
    by_key={row['candidate_key']:row for row in db['records']}
    for identifier,expected in EXPECTED.items():
        row=by_key.get('arxiv:'+identifier)
        add(identifier+':indexed',row is not None)
        if not row:continue
        meta=row['metadata'];state=row.get('index_state') or {}
        add(identifier+':correct_first_submission',str(state.get('first_submitted_at') or '')[:10]==expected['date'],
            {'expected':expected['date'],'actual':state.get('first_submitted_at'),'source_metadata_claim':meta.get('first_submitted_at')})
        add(identifier+':v1_evidence_verified',state.get('submission_date_status') in ('verified_v1_history','verified_submission_history'),
            {'status':state.get('submission_date_status'),'evidence':state.get('submission_date_evidence')})
        add(identifier+':current_metadata_date_consistent',str(meta.get('first_submitted_at') or '')[:10]==expected['date'])
        current=next((v for v in db['metadata_versions'] if v['id']==row['current_metadata_version']),{})
        add(identifier+':latest_version_traceable',current.get('version_label')==expected['version'],
            {'expected':expected['version'],'current':current.get('version_label'),'version_id':current.get('id')})
        relations=[r for r in db['organization_relations'] if r['candidate_id']==row['id'] and r['status']=='source_reported_explicit']
        add(identifier+':organization_evidence',any(r['evidence'].get('source_url') and r['evidence'].get('quote') and
             any(r['evidence'].get(k) for k in ('raw_sha256','source_version','fetched_at')) for r in relations),
             [{'relation_type':r['relation_type'],'evidence':r['evidence']} for r in relations])
    preview=next((row for row in db['records'] if row['canonical_url'].rstrip('/')==PREVIEW.rstrip('/')),None)
    add('MicroTSM:indexed_as_research_output',preview and preview['kind']=='research_output')
    if preview:
        meta=preview['metadata'];state=preview.get('index_state') or {}
        add('MicroTSM:no_invented_submission_or_arxiv',not meta.get('first_submitted_at') and not meta.get('arxiv_id'))
        add('MicroTSM:month_precision_retained',meta.get('publication_date')=='2026-07' and meta.get('publication_date_precision')=='month')
        add('MicroTSM:month_bounds',str(state.get('date_lower_bound') or '')=='2026-07-01' and str(state.get('date_upper_bound') or '')=='2026-07-31',state)
        add('MicroTSM:not_full_paper_analysis',meta.get('publication_status')=='research_preview' and not meta.get('fulltext_analyzed'))
    expected_keys={'arxiv:'+identifier for identifier in EXPECTED}|{'preview:MicroTSM'}
    for name in ('organization_gim_ai','organization_grace','organization_gim','organization_legal','target_window','unified_research'):
        response=api[name];found={record_key(item) for item in response['items']}
        add(name+':all_four_known_samples',response.get('http_status')==200 and expected_keys<=found,
            {'found':sorted(found),'missing':sorted(expected_keys-found),'error':response.get('error')})
        if name.startswith('organization_'):
            add(name+':explicit_organization_mode',response.get('search',{}).get('mode')=='organization_source_relations')
            add(name+':returned_association_evidence',bool(response['items']) and all(item.get('search_matches') for item in response['items']))
            collisions={'arxiv:2505.17630','arxiv:2406.16531','arxiv:2606.20919'}
            add(name+':no_known_GIM_acronym_collision',not (found & collisions))
    for name,identifier in (('cogalpha','2511.18850'),('xalpha','2607.08332'),('x_alpha','2607.08332'),('historical_xalpha_title','2607.08332'),('hase','2607.03935')):
        add(name+':project_retrieval',any(item.get('candidate_key')=='arxiv:'+identifier for item in api[name]['items']),
            {'returned_window':len(api[name]['items']),'total_matches':api[name]['total'],'expected_candidate_key':'arxiv:'+identifier,
             'boundary':'Known sample must be visible in the first 100 ranked results; failure here can be ranking, not absent indexing.',
             'error':api[name].get('error')})
    add('microtsm:project_retrieval',any(item['canonical_url'].rstrip('/')==PREVIEW.rstrip('/') for item in api['microtsm']['items']))
    inventory=next((task for task in db['tasks'] if task['kind']=='official_inventory' and task.get('organization_id')=='organization:graceim.ai'),{})
    prior_cycle=next((cycle for cycle in db.get('native_cycle_completions',[]) if cycle['task_id']==inventory.get('id')),None)
    add('native_inventory:completed_cycle_and_still_scheduled_or_refreshing',
        bool(inventory.get('last_success_at') or prior_cycle) and inventory.get('state') in ('queued','running') and not inventory.get('error'),
        {'current_task':inventory,'prior_completed_cycle':prior_cycle,'boundary':'An active refresh is not a completed new cycle; the prior completed cycle remains independently evidenced.'})
    return checks


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--wait-seconds',type=int,default=0)
    parser.add_argument('--base',default='http://127.0.0.1:18790')
    args=parser.parse_args();started=time.monotonic();deadline=started+55
    health=get_json(args.base,'/api/health',{},deadline)
    if health.get('body',{}).get('service')!='research-technology':raise RuntimeError('Independent research service identity could not be verified')
    observations=[];db=database_observation()
    wait_until=started+min(40,max(0,args.wait_seconds))
    while len(db['records'])<4 and time.monotonic()+3<wait_until:
        observations.append({'checked_at':store.timestamp(),'paper_candidates':len(db['records']),
          'tasks':[t for t in db['tasks'] if t['state'] not in ('completed','queued')]})
        time.sleep(2);db=database_observation()
    api=api_observation(args.base,deadline);checks=evaluate(db,api)
    result={'checked_at':store.timestamp(),'result':'PASS_KNOWN_SAMPLES' if all(c['passed'] for c in checks) else 'INCOMPLETE_KNOWN_SAMPLES',
      'scope':{'target_start':'2024-11-03','target_end':'2026-11-02','known_papers':list(EXPECTED),'known_previews':[PREVIEW],
        'expected_sample_count':4,'organization_expected_total':None,'all_GIM_papers_coverage_verified':False,
        'global_AI_coverage_verified':False,'boundary':'Four evidenced positive samples only; no inference that every GIM/AI output has been enumerated. Metadata, preview, fulltext and technical analysis are separate.'},
      'database':db,'api':api,'checks':checks,'bounded_poll_observations':observations,
      'elapsed_seconds':round(time.monotonic()-started,2),'production_mutations':0}
    path=ROOT/'data/acceptance'/('gim-coverage-acceptance-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with path.open('x',encoding='utf-8') as output:json.dump(result,output,ensure_ascii=False,indent=2,default=str)
    print(json.dumps({'record':str(path),'result':result['result'],'db_records':len(db['records']),
       'failed_checks':[check for check in checks if not check['passed']],'elapsed_seconds':result['elapsed_seconds']},ensure_ascii=False,default=str),flush=True)
    return 0 if result['result']=='PASS_KNOWN_SAMPLES' else 2

if __name__=='__main__':raise SystemExit(main())

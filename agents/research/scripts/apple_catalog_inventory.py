"""Seed or independently verify the bounded official Apple paper catalog.

Default is read-only. --seed backs up before queuing; --apply-proof publishes
only a complete, source-authenticated and normalized catalog proof.
"""
import argparse,hashlib,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'scripts')]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import acquisition,apple_publication_catalog as apple,history,monitor_store as ms,store
from configure_source_history import write


def seed():
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        source=conn.execute('SELECT * FROM source_registry WHERE id=%s',(apple.SOURCE_ID,)).fetchone()
        prior=conn.execute('SELECT * FROM source_history_inventories WHERE source_id=%s',(apple.SOURCE_ID,)).fetchall()
        tasks=conn.execute("SELECT * FROM pipeline_queue WHERE kind='official_inventory' AND payload->>'registry_source_id'=%s",(apple.SOURCE_ID,)).fetchall()
    if not source:raise ValueError('Original Apple whitelist source missing')
    backup=write('apple-catalog-before-seed',{'source':source,'prior_inventories':prior,'prior_tasks':tasks},True)
    task=apple.seed()
    result={'checked_at':store.timestamp(),'task_id':task,'source_id':apple.SOURCE_ID,'backup':backup,'scope':apple.URL,
      'old_generic_frontier_preserved':True,'whole_company_output_coverage_claimed':False}
    proof=write('apple-catalog-seeded',result)
    print(json.dumps({'proof':proof,'task_id':task},ensure_ascii=False),flush=True)


def prioritize():
    with store.connection() as conn:
        task=conn.execute('''SELECT q.* FROM pipeline_queue q JOIN source_history_inventories i ON i.task_id=q.id
          WHERE i.provider='apple_publication_catalog' AND i.source_id=%s ORDER BY i.updated_at DESC LIMIT 1 FOR UPDATE OF q''',
          (apple.SOURCE_ID,)).fetchone()
        if not task:raise ValueError('Seeded official catalog task required')
        report={'checked_at':store.timestamp(),'task_id':task['id'],'original_state':task['state'],'updated':False,
          'source_scope_changed':False,'source_IDs_injected':False,'source_denominator_changed':False}
        if task['state'] in ('queued','retry_wait'):
            backup=write('apple-catalog-before-priority',{'task':task},True);report['backup']=backup
            conn.execute("UPDATE pipeline_queue SET next_run_at=now()-interval '1 hour',state='queued' WHERE id=%s",(task['id'],))
            report['updated']=True
            conn.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'historical','official_catalog_priority_requested','queued',%s)",
              (task['id'],Jsonb({'backup':backup,'exact_source_catalog_scope_preserved':True})))
    print(json.dumps({'proof':write('apple-catalog-priority',report),'updated':report['updated']},ensure_ascii=False),flush=True)


def verify(apply=False):
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='20s'")
        inventory=conn.execute("SELECT * FROM source_history_inventories WHERE provider='apple_publication_catalog' ORDER BY updated_at DESC LIMIT 1").fetchone()
        if not inventory:
            result={'checked_at':store.timestamp(),'ready':False,'reason':'catalog_not_seeded','production_writes':False}
            print(json.dumps({'proof':write('apple-catalog-not-seeded',result),'ready':False}));return
        task=conn.execute('SELECT id,state,cursor,error FROM pipeline_queue WHERE id=%s',(inventory['task_id'],)).fetchone()
        pages=conn.execute('SELECT * FROM source_history_pages WHERE inventory_id=%s AND generation=%s ORDER BY checked_at',
          (inventory['id'],inventory['generation'])).fetchall()
        children=conn.execute("SELECT id,state,error,cursor FROM pipeline_queue WHERE role='normalization' AND payload->>'job_id'=%s",(task['id'],)).fetchall()
        source=conn.execute('SELECT * FROM source_registry WHERE id=%s',(apple.SOURCE_ID,)).fetchone()
        prior_cap=conn.execute('SELECT * FROM source_capabilities WHERE id=%s',(apple.SOURCE_ID,)).fetchone()
        if len(pages)!=1:
            result={'checked_at':store.timestamp(),'ready':False,'task':task,'inventory_state':inventory['state'],
              'saved_pages':len(pages),'reason':'complete_single_catalog_page_not_committed','production_writes':False}
            print(json.dumps({'proof':write('apple-catalog-pending',result),'ready':False}));return
        page=pages[0];path=Path(page['raw_path'])
        if not acquisition.allowed_raw_path(path):raise ValueError('Source body outside explicitly allowed raw roots')
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=page['raw_sha256']:raise ValueError('Original catalog raw SHA changed')
        parsed=apple.parse({'url':page['source_url'],'body':raw,'raw_sha256':page['raw_sha256'],'raw_path':str(path),
          'fetched_at':page['coverage']['checked_at']},str(inventory['target_start']),str(inventory['target_end']))
        expected={ms.identity(candidate)[0]:candidate for candidate in parsed['candidates']}
        rows=conn.execute('''SELECT c.id,c.candidate_key,c.canonical_url,c.kind,c.current_metadata_version,
          c.metadata->>'source_identifier' source_identifier,s.normalization_status,s.index_date,
          s.first_submitted_at,s.submission_date_status,s.target_membership
          FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id
          WHERE c.candidate_key=ANY(%s)''',(list(expected),)).fetchall()
        by_key={r['candidate_key']:r for r in rows};gaps=[]
        for key,candidate in expected.items():
            row=by_key.get(key);meta=candidate['metadata']
            if not row:gaps.append({'candidate_key':key,'reason':'candidate_missing'});continue
            checks={'kind_is_paper':row['kind']=='paper','official_source_identifier_matches':row['source_identifier']==meta['source_identifier'],
              'normalized':row['normalization_status']=='normalized','exact_publication_day_matches':str(row['index_date'])==meta['publication_date'],
              'no_invented_first_arxiv_submission':row['first_submitted_at'] is None,
              'verified_publication_status':row['submission_date_status']=='verified_official_publication',
              'in_target':row['target_membership']=='in_target'}
            if not all(checks.values()):gaps.append({'candidate_key':key,'failed_checks':[k for k,v in checks.items() if not v],'observed':row})
        guards={'primary_raw_sha_matches':True,'primary_complete_JSON_DOM_source_set_verified':parsed['coverage']['complete_dom_and_json_source_ids_match'],
          'exact_inventory_source_IDs_match':sorted(inventory['source_ids'])==sorted(parsed['source_ids']),
          'source_denominator_matches':inventory['source_total']==parsed['coverage']['source_total']==len(expected),
          'source_enumeration_complete':inventory['pagination_complete'] and not inventory['parse_failures'],
          'metadata_handoff_complete':bool(children) and all(c['state']=='completed' for c in children),
          'all_source_candidates_and_dates_verified':not gaps and len(rows)==len(expected),'source_task_completed':task['state']=='completed'}
        ready=all(guards.values())
        evidence=[{'source_url':page['source_url'],'raw_sha256':page['raw_sha256'],'raw_path':page['raw_path'],
          'checked_at':page['coverage']['checked_at'],'source_page_id':page['id']}]
        coverage={'verified_complete':ready,'complete':ready,'pagination_complete':inventory['pagination_complete'],
          'source_total':parsed['coverage']['source_total'],'source_denominator':parsed['coverage']['source_total'],
          'source_ids':parsed['source_ids'],'target_start':str(inventory['target_start']),'target_end':str(inventory['target_end']),
          'source_evidence':evidence,'missing_ids':[g['candidate_key'] for g in gaps],'parse_failures':inventory['parse_failures'],
          'source_scope':'Exact frozen official Apple complete-publications catalog, filtered by explicit website publication day',
          'upstream_all_date_catalog_records':parsed['coverage']['source_document_record_count'],
          'source_denominator_not_a_local_database_count':True,'arxiv_first_submission_not_inferred':True,
          'all_unlisted_company_research_coverage_claimed':False,'validated_at':store.timestamp()}
        result={'checked_at':store.timestamp(),'ready':ready,'applied':False,'inventory_id':inventory['id'],'task':task,
          'guards':guards,'gaps':gaps,'normalization_children':children,'coverage':coverage,
          'all_company_research_beyond_this_source_claimed':False,'production_writes':False}
    if apply:
        if not ready:raise ValueError('Catalog is not ready; truthful pending proof must remain unverified')
        backup=write('apple-catalog-before-proof',{'source_capability':prior_cap,'source_registry':source,'inventory':inventory},True)
        with store.connection() as conn:
            conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('source-inventory-proof:'+apple.SOURCE_ID,))
            live=conn.execute('SELECT * FROM source_history_inventories WHERE id=%s FOR UPDATE',(inventory['id'],)).fetchone()
            if live['generation']!=inventory['generation'] or live['source_ids']!=inventory['source_ids'] or not live['pagination_complete']:
                raise ValueError('Concurrent source reference changed; old proof retained')
            conn.execute('''INSERT INTO source_capabilities(id,config,states,last_success_at,history_coverage)
              VALUES(%s,%s,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET states=source_capabilities.states||excluded.states,
              last_success_at=GREATEST(source_capabilities.last_success_at,excluded.last_success_at),history_coverage=excluded.history_coverage,updated_at=now()''',
              (apple.SOURCE_ID,Jsonb(dict(source['config'],catalog_url=apple.URL)),
               Jsonb({'metadata_searchable':True,'historically_backfillable':True,
                 'identity_boundary':'Official publisher listing, not all unlisted company works'}),page['coverage']['checked_at'],Jsonb(coverage)))
        result.update(applied=True,production_writes=True,backup=backup)
    proof=write('apple-catalog-verification-'+('applied' if apply else 'readonly'),result)
    print(json.dumps({'proof':proof,'ready':ready,'applied':result['applied'],'source_total':coverage['source_total'],
      'upstream_catalog_records':coverage['upstream_all_date_catalog_records'],'gaps':len(gaps),'pending_normalization':sum(c['state']!='completed' for c in children)},ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--seed',action='store_true');parser.add_argument('--apply-proof',action='store_true');parser.add_argument('--prioritize',action='store_true')
    args=parser.parse_args()
    if sum((args.seed,args.apply_proof,args.prioritize))>1:raise ValueError('Seed, prioritize and verify separately')
    seed() if args.seed else prioritize() if args.prioritize else verify(args.apply_proof)

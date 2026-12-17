# Reparse native selected-publication source pages; append bounded proof only with --apply-proof.
import argparse,hashlib,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'scripts')]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import acquisition,deepmind_publication_catalog as catalog,monitor_store as ms,store
from configure_source_history import write


def verify(apply=False):
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY');conn.execute("SET LOCAL statement_timeout='25s'")
        inventory=conn.execute("SELECT * FROM source_history_inventories WHERE provider='deepmind_publication_catalog' ORDER BY updated_at DESC LIMIT 1").fetchone()
        if not inventory:raise ValueError('Native catalog not seeded')
        task=conn.execute('SELECT id,state,error,cursor FROM pipeline_queue WHERE id=%s',(inventory['task_id'],)).fetchone()
        pages=conn.execute('SELECT * FROM source_history_pages WHERE inventory_id=%s AND generation=%s ORDER BY checked_at',(inventory['id'],inventory['generation'])).fetchall()
        pages.sort(key=lambda p:p['coverage']['page_number'])
        children=conn.execute("SELECT * FROM pipeline_queue WHERE role='normalization' AND payload->>'job_id'=%s",(task['id'],)).fetchall()
        source=conn.execute('SELECT * FROM source_registry WHERE id=%s',(catalog.SOURCE_ID,)).fetchone();prior_cap=conn.execute('SELECT * FROM source_capabilities WHERE id=%s',(catalog.SOURCE_ID,)).fetchone()
        if not inventory['pagination_complete']:
            print(json.dumps({'proof':write('deepmind-catalog-verification-pending',{'checked_at':store.timestamp(),'ready':False,'inventory':inventory,'task':task,'saved_source_pages':len(pages),'production_writes':False}),'ready':False,'saved_source_pages':len(pages),'task_state':task['state']}));return
        parsed_pages=[];ids=[];selected={};outside=[];cursor={};evidence=[];gaps=[]
        for page in pages:
            path=Path(page['raw_path']);wire=page['coverage'].get('wire_source')
            if not wire or not acquisition.allowed_raw_path(path) or not acquisition.allowed_raw_path(Path(wire['raw_path'])):raise ValueError('Primary raw/wire provenance missing or outside configured roots')
            raw=path.read_bytes();wire_body=Path(wire['raw_path']).read_bytes()
            if hashlib.sha256(raw).hexdigest()!=page['raw_sha256'] or hashlib.sha256(wire_body).hexdigest()!=wire['raw_sha256']:raise ValueError('Primary raw/wire SHA mismatch')
            if acquisition._decode_content(wire_body,wire['content_encoding'],12_000_000)!=raw:raise ValueError('Wire decoding does not reproduce primary parser bytes')
            parsed=catalog.parse({'url':page['source_url'],'body':raw,'raw_sha256':page['raw_sha256'],'raw_path':str(path),'fetched_at':page['coverage']['checked_at']},str(inventory['target_start']),str(inventory['target_end']),cursor)
            if page['source_ids']!=parsed['source_ids'] or page['source_total']!=parsed['coverage']['source_total']:gaps.append({'page_id':page['id'],'reason':'ledger_differs_from_primary'})
            ids.extend(parsed['source_ids']);outside.extend(parsed['coverage']['excluded_by_explicit_source_publication_day']);cursor=parsed['cursor'];parsed_pages.append(parsed)
            for candidate in parsed['candidates']:selected[ms.identity(candidate)[0]]=candidate
            child=[c for c in children if (c['payload'].get('coverage') or {}).get('raw_sha256')==page['raw_sha256']]
            if parsed['candidates']:
                if len(child)!=1 or child[0]['state']!='completed':gaps.append({'page_id':page['id'],'reason':'normalization_not_uniquely_completed'})
                elif [(c['url'],c['metadata']['source_identifier'],c['metadata']['publication_date']) for c in child[0]['payload']['candidates']]!=[(c['url'],c['metadata']['source_identifier'],c['metadata']['publication_date']) for c in parsed['candidates']]:gaps.append({'page_id':page['id'],'reason':'handoff_differs_from_primary'})
            evidence.append({'source_page_id':page['id'],'source_url':page['source_url'],'raw_sha256':page['raw_sha256'],'raw_path':page['raw_path'],'checked_at':page['coverage']['checked_at'],'wire_source':wire,'content_decoding':page['coverage'].get('content_decoding'),'source_count_locator':parsed['coverage']['source_count_locator'],'page_number':parsed['coverage']['page_number'],'source_record_count':len(parsed['source_ids']),'source_acquisition_mode':page['coverage'].get('source_acquisition_mode'),'new_HTTP_request_performed':page['coverage'].get('new_HTTP_request_performed'),'source_snapshot_replayed_at':page['coverage'].get('source_snapshot_replayed_at')})
        rows=conn.execute('''SELECT c.id,c.candidate_key,c.kind,c.metadata,s.normalization_status,s.index_date,s.first_submitted_at,s.target_membership,s.submission_date_status FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id WHERE c.candidate_key=ANY(%s)''',(list(selected),)).fetchall();by_key={r['candidate_key']:r for r in rows}
        for key,candidate in selected.items():
            row=by_key.get(key);meta=candidate['metadata']
            if not row:gaps.append({'candidate_key':key,'reason':'candidate_missing'});continue
            checks={'paper':row['kind']=='paper','source_identifier':row['metadata'].get('source_identifier')==meta['source_identifier'],'normalized':row['normalization_status']=='normalized','publication_day':str(row['index_date'])==meta['publication_date'],'no_invented_arxiv_first_submission':row['first_submitted_at'] is None,'in_target':row['target_membership']=='in_target','verified_publication':row['submission_date_status']=='verified_official_publication'}
            if not all(checks.values()):gaps.append({'candidate_key':key,'failed_checks':[k for k,v in checks.items() if not v]})
        total=inventory['source_total'];guards={'source_task_completed':task['state']=='completed','enumeration_complete':inventory['pagination_complete'] and not inventory['parse_failures'],'all_pages':bool(parsed_pages) and len(parsed_pages)==cursor['source_max_page'] and parsed_pages[-1]['exhausted'],'source_denominator_equals_unique_primary_IDs':len(ids)==len(set(ids))==total,'inventory_IDs_equal_primary':sorted(inventory['source_ids'])==sorted(ids),'target_and_explicit_exclusions_partition_source':len(selected)+len(outside)==total,'all_target_candidates_normalized':not gaps and len(rows)==len(selected) and all(c['state']=='completed' for c in children)}
        ready=all(guards.values());coverage={'verified_complete':ready,'pagination_complete':inventory['pagination_complete'],'target_start':str(inventory['target_start']),'target_end':str(inventory['target_end']),'catalog_source_total':total,'source_ids':ids,'target_metadata_denominator':len(selected),'target_source_ids':sorted(c['metadata']['source_identifier'] for c in selected.values()),'source_total_basis':'Explicit upstream selected-publications count; target denominator partitions complete primary source by explicit date, not a local DB count','source_evidence':evidence,'excluded_by_explicit_source_publication_day':outside,'source_scope':'Exact frozen official DeepMind selected-publications catalog only','all_unlisted_organization_works_verified':False,'author_identity_verified':False,'arxiv_first_submissions_inferred':False,'fulltext_or_independent_reproduction_claimed':False,'validated_at':store.timestamp()}
        report={'checked_at':store.timestamp(),'ready':ready,'applied':False,'guards':guards,'gaps':gaps,'inventory_id':inventory['id'],'task':task,'coverage':coverage,'normalization_children':[{'id':c['id'],'state':c['state'],'error':c['error']} for c in children]}
    if apply:
        if not ready:raise ValueError('Proof has gaps; prior capability unchanged')
        backup=write('before-deepmind-selected-catalog-proof',{'capability':prior_cap,'source':source,'inventory':inventory},True)
        with store.connection() as conn:
            conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('source-inventory-proof:'+catalog.SOURCE_ID,));live=conn.execute('SELECT * FROM source_history_inventories WHERE id=%s FOR UPDATE',(inventory['id'],)).fetchone()
            if live['generation']!=inventory['generation'] or live['source_ids']!=inventory['source_ids'] or not live['pagination_complete']:raise ValueError('Source reference changed concurrently')
            conn.execute('''INSERT INTO source_capabilities(id,config,states,last_success_at,history_coverage) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET states=source_capabilities.states||excluded.states,last_success_at=GREATEST(source_capabilities.last_success_at,excluded.last_success_at),history_coverage=source_capabilities.history_coverage||excluded.history_coverage,updated_at=now()''',(catalog.SOURCE_ID,Jsonb(source['config']),Jsonb({'metadata_searchable':True,'historically_backfillable':True,'exact_selected_catalog_verified':True,'all_unlisted_organization_works_verified':False}),max(e['checked_at'] for e in evidence),Jsonb({'exact_selected_publication_catalog':coverage})))
        report.update(applied=True,backup=backup)
    print(json.dumps({'proof':write('deepmind-catalog-verification-'+('applied' if apply else 'readonly'),report),'ready':ready,'applied':apply,'source_total':total,'target_metadata_denominator':len(selected),'explicit_exclusions':len(outside),'gaps':len(gaps)}))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--apply-proof',action='store_true');verify(parser.parse_args().apply_proof)

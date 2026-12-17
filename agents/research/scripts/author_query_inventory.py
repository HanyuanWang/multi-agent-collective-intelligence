# Read-only by default; publish independently validated exact queries with --apply-proof.
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'scripts')]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import author_query_validation as validation,store
from configure_source_history import write


def verify(apply=False):
    results=[];originals=[]
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='25s'")
        inventories=conn.execute("SELECT * FROM source_history_inventories WHERE provider='arxiv_author_query' ORDER BY source_id").fetchall()
        for inventory in inventories:
            task=conn.execute('SELECT * FROM pipeline_queue WHERE id=%s',(inventory['task_id'],)).fetchone()
            pages=conn.execute('SELECT * FROM source_history_pages WHERE inventory_id=%s AND generation=%s ORDER BY checked_at',(inventory['id'],inventory['generation'])).fetchall()
            children=conn.execute("SELECT * FROM pipeline_queue WHERE role='normalization' AND payload->>'job_id'=%s",(task['id'],)).fetchall()
            keys=['arxiv:'+identity for identity in inventory['source_ids']]
            rows=conn.execute('''SELECT c.id,c.candidate_key,c.kind,s.normalization_status,s.first_submitted_at,s.target_membership
              FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id WHERE c.candidate_key=ANY(%s)''',(keys,)).fetchall()
            source=conn.execute('SELECT * FROM source_registry WHERE id=%s',(inventory['source_id'],)).fetchone()
            prior=conn.execute('SELECT * FROM source_capabilities WHERE id=%s',(inventory['source_id'],)).fetchone()
            result=validation.validate(inventory,task,pages,children,rows)
            result.update(source_id=inventory['source_id'],source_name=source['config']['name'],inventory_id=inventory['id'],generation=inventory['generation'],task_id=task['id'],applied=False)
            results.append(result);originals.append({'inventory':inventory,'task':task,'capability':prior,'source':source})
    backup=None
    if apply:
        if len(results)!=18 or not all(r['ready'] for r in results):raise ValueError('All 18 primary query proofs must pass; no capability changes applied')
        backup=write('author-query-before-exact-proof',{'prior_records':originals,'scope':'Nested exact_query_coverage only; all prior top-level history and states retained'},True)
        with store.connection() as conn:
            for result,original in zip(results,originals):
                conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('source-inventory-proof:'+result['source_id'],))
                live=conn.execute('SELECT * FROM source_history_inventories WHERE id=%s FOR UPDATE',(result['inventory_id'],)).fetchone()
                if live['generation']!=result['generation'] or live['source_ids']!=original['inventory']['source_ids'] or not live['pagination_complete']:
                    raise ValueError('Concurrent source reference changed; all capability changes rolled back')
                coverage=dict(result['exact_query_coverage'],validated_at=store.timestamp())
                success=max(e['checked_at'] for e in coverage['source_evidence'])
                conn.execute('''INSERT INTO source_capabilities(id,config,states,last_success_at,history_coverage)
                  VALUES(%s,%s,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET states=source_capabilities.states||excluded.states,
                  last_success_at=GREATEST(source_capabilities.last_success_at,excluded.last_success_at),
                  history_coverage=source_capabilities.history_coverage||excluded.history_coverage,updated_at=now()''',
                  (result['source_id'],Jsonb(original['source']['config']),Jsonb({'metadata_searchable':True,'historically_backfillable':True,
                    'exact_query_history_verified':True,'author_identity_verified':False,'all_person_works_verified':False}),success,Jsonb({'exact_query_coverage':coverage})))
                result['applied']=True
    report={'checked_at':store.timestamp(),'read_only':not apply,'applied':apply,'source_queries':len(results),'ready_queries':sum(r['ready'] for r in results),
      'query_match_count_includes_cross_query_duplicates':sum(r['exact_query_coverage']['source_total'] or 0 for r in results),
      'unique_primary_IDs':len({i for r in results for i in r['exact_query_coverage']['source_ids']}),
      'all_person_works_or_identity_claimed':False,'prior_capabilities_preserved':True,'backup':backup,'results':results}
    proof=write('author-query-verification-'+('applied' if apply else 'readonly'),report)
    print(json.dumps({'proof':proof,'ready_queries':report['ready_queries'],'total_queries':len(results),'applied':apply,
      'query_matches':report['query_match_count_includes_cross_query_duplicates'],'unique_primary_IDs':report['unique_primary_IDs'],
      'gaps':sum(len(r['gaps']) for r in results)},ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--apply-proof',action='store_true');verify(parser.parse_args().apply_proof)

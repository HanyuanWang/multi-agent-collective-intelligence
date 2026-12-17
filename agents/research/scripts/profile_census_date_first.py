"""Read-only census universe plans; optional one-scope old/new full-row comparison.

No ANALYZE, index changes, queue claims, source requests or production mutations.
Both SELECTs run at most once, in the same repeatable-read snapshot, with a
15-second timeout. A timeout is retained as a failed comparison, never a match.
"""
import argparse
import ast
from collections import Counter
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store

CAMPAIGN='1103c7c657794d1688b84dec346aac0c'


def queries():
    source=ROOT/'rt_agent/submission_census.py'
    tree=ast.parse(source.read_text('utf-8-sig'))
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_inspect_reference')
    expressions={n.targets[0].id:n.value for n in function.body if isinstance(n,ast.Assign)
                 and len(n.targets)==1 and isinstance(n.targets[0],ast.Name)}
    def literal(node):
        if isinstance(node,ast.Constant) and isinstance(node.value,str):return node.value
        if isinstance(node,ast.Name):return literal(expressions[node.id])
        if isinstance(node,ast.BinOp) and isinstance(node.op,ast.Add):return literal(node.left)+literal(node.right)
        raise ValueError('Unexpected production universe SQL construction')
    old=literal(expressions['universe'].args[0])
    if not old.lstrip().startswith('SELECT '):
        raise ValueError('Production universe query was already rewritten; use the retained original profile as the baseline')
    fields=literal(expressions['fields'])
    proof="jsonb_build_object('source_url',s.submission_date_evidence->'source_url') submission_date_evidence"
    if fields.count(proof)!=1 or old.count('%s')!=3:
        raise ValueError('Production universe projection/parameters changed; re-review the diagnostic')
    projection=fields.replace(proof,'d.submission_date_evidence').replace('s.','d.')
    new='''WITH dated AS MATERIALIZED (
      SELECT s.candidate_id,s.normalization_status,s.first_submitted_at,s.latest_version_at,
        s.submission_date_status,
        jsonb_build_object('source_url',s.submission_date_evidence->'source_url') submission_date_evidence,
        s.normalized_at
      FROM paper_index_state s
      WHERE s.normalization_status='normalized'
        AND s.submission_date_status IN ('verified_v1_history','verified_submission_history','verified_snapshot_v1_history')
        AND s.submission_date_evidence->>'source_url' IS NOT NULL
        AND s.first_submitted_at BETWEEN %s AND %s
    ) SELECT '''+projection+''' FROM dated d CROSS JOIN LATERAL (
      SELECT c.candidate_key,c.metadata FROM research_candidates c
      WHERE c.id=d.candidate_id AND c.kind='paper' AND c.candidate_key LIKE 'arxiv:%%'
        AND c.metadata->'categories' ? %s
      LIMIT 1
    ) c'''
    return old,new,hashlib.sha256(source.read_bytes()).hexdigest()


def plan_summary(plan):
    scans=[]
    def visit(node):
        if node.get('Relation Name') or node['Node Type'] in ('CTE Scan','Limit','Nested Loop'):
            scans.append({k:node[k] for k in ('Node Type','Relation Name','Index Name','CTE Name',
                          'Plan Rows','Plan Width','Index Cond','Filter') if k in node})
        for child in node.get('Plans',[]):visit(child)
    visit(plan['Plan'])
    return scans


def digest_rows(rows):
    ordered=sorted(rows,key=lambda row:row['candidate_key'])
    raw=json.dumps(ordered,sort_keys=True,separators=(',',':'),default=str).encode()
    ids=[r['candidate_key'] for r in ordered]
    return {'count':len(rows),'unique_id_count':len(set(ids)),
            'full_projected_rows_sha256':hashlib.sha256(raw).hexdigest(),
            'sorted_ids_sha256':hashlib.sha256('\n'.join(ids).encode()).hexdigest(),
            'ids_sample':ids[:3]+ids[-3:]}


def profile(execute_compare=False):
    old,new,source_sha=queries()
    result={'format':'census-date-first-readonly-profile-1','checked_at':store.timestamp(),
            'read_only':True,'source_api_calls':0,'explain_analyze':False,
            'production_source_sha256':source_sha,'old_sql':old,'new_sql':new,'plans':[],
            'semantic_notes':[
                'The state DATE bounds remain inclusive BETWEEN, with all three original strong statuses and normalized state.',
                'The proof URL predicate stays IS NOT NULL; blank/nonstring values are not silently excluded.',
                'The category JSON ? predicate, paper kind, arxiv prefix and original lack of alias exclusions stay unchanged.',
                'Candidate ID is a primary key: per-ID LIMIT1 cannot truncate an old join match; it prevents decorrelation.',
                'Metadata categories/oai_datestamp and every state/date/evidence field are projected unchanged.',
                'Result order was never part of the old query; complete projected rows are sorted only for comparison hashes.',
                'Source scope IDs/totals select real query parameters only; they never substitute for the old SQL result.'
            ]}
    connected=time.perf_counter()
    with store.connection() as conn:
        result['connection_seconds']=round(time.perf_counter()-connected,6)
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='15s'")
        scopes=conn.execute('''SELECT id,category,start_date,end_date,state,generation,source_total,source_complete
          FROM submission_census_scopes WHERE campaign_id=%s AND parent_id IS NULL
          AND ((category='cs.AI' AND start_date='2025-01-01' AND end_date='2025-01-31')
            OR (category='cs.LG' AND start_date='2026-10-01' AND end_date='2026-10-31'))
          ORDER BY start_date,category''',(CAMPAIGN,)).fetchall()
        if len(scopes)!=2:raise ValueError('Both actual diagnostic source scopes are required')
        result['candidate_primary_key']=conn.execute("""SELECT pg_get_constraintdef(oid) definition
          FROM pg_constraint WHERE conrelid='research_candidates'::regclass AND contype='p'""").fetchall()
        for scope in scopes:
            args=(scope['start_date'],scope['end_date'],scope['category'])
            for label,sql in (('old',old),('date_first_lateral',new)):
                started=time.perf_counter()
                plan=conn.execute('EXPLAIN (FORMAT JSON) '+sql,args).fetchone()['QUERY PLAN'][0]
                entry={'scope':scope,'query':label,'planning_roundtrip_seconds':round(time.perf_counter()-started,6),
                       'plan':plan,'scan_summary':plan_summary(plan)}
                result['plans'].append(entry)
                print(json.dumps({'query':label,'scope':scope['id'],'category':scope['category'],
                                  'month':str(scope['start_date']),'scans':entry['scan_summary']},default=str),flush=True)
        if execute_compare:
            scope=scopes[0];args=(scope['start_date'],scope['end_date'],scope['category'])
            result['comparison']={'scope':scope,'isolation':'REPEATABLE READ READ ONLY',
                                  'statement_timeout_seconds':15,'old_select_executions':1,'new_select_executions':1}
            rows_by_query={}
            for label,sql in (('old',old),('date_first_lateral',new)):
                started=time.perf_counter()
                try:
                    # A cancelled SELECT rolls back only its savepoint. Both
                    # successful reads still use the original outer snapshot.
                    with conn.transaction():
                        cursor=conn.execute(sql,args);executed=time.perf_counter()
                        rows=cursor.fetchall();fetched=time.perf_counter()
                    rows_by_query[label]=rows
                    result['comparison'][label]={'execute_seconds':round(executed-started,6),
                      'fetch_decode_seconds':round(fetched-executed,6),'total_seconds':round(fetched-started,6),
                      'result':digest_rows(rows)}
                except Exception as exc:
                    result['comparison'][label]={'elapsed_seconds':round(time.perf_counter()-started,6),
                        'error_type':type(exc).__name__,'sqlstate':getattr(exc,'sqlstate',None)}
                print(json.dumps({'measurement':label,**result['comparison'][label]},default=str),flush=True)
            if len(rows_by_query)==2:
                left=Counter(json.dumps(r,sort_keys=True,default=str) for r in rows_by_query['old'])
                right=Counter(json.dumps(r,sort_keys=True,default=str) for r in rows_by_query['date_first_lateral'])
                result['comparison']['identical_complete_projected_multisets']=left==right
                result['comparison']['old_minus_new_count']=sum((left-right).values())
                result['comparison']['new_minus_old_count']=sum((right-left).values())
                result['comparison']['speedup_ratio']=round(result['comparison']['old']['total_seconds']/result['comparison']['date_first_lateral']['total_seconds'],3)
            else:
                result['comparison']['identical_complete_projected_multisets']=None
                result['comparison']['boundary']='A timed-out result cannot establish measured equivalence.'
    result['finished_at']=store.timestamp()
    result['boundary']='Diagnostic proposal only. No production source, index, queue, census state or worker changes made.'
    path=ROOT/'data/acceptance'/('census-date-first-profile-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    raw=json.dumps(result,indent=2,ensure_ascii=False,default=str).encode()
    with path.open('xb') as handle:handle.write(raw);handle.flush();os.fsync(handle.fileno())
    print(json.dumps({'evidence_path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),
                      'comparison':result.get('comparison')},default=str),flush=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-compare',action='store_true',help='Execute each universe SELECT exactly once for one actual scope.')
    args=parser.parse_args()
    profile(execute_compare=args.execute_compare)

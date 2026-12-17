"""Finite operator batches on the existing durable research backlog. No network calls."""
import argparse,json,sys
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
from wi_research_quality import CLAIM_CURRENT,CASE_CURRENT

def reserve_batch(batch_id,research_ids,lease_minutes=120):
    if not batch_id or len(batch_id)>180:raise ValueError('Explicit bounded batch_id required')
    ids=list(dict.fromkeys(research_ids))
    if not ids or len(ids)>500 or not 1<=lease_minutes<=240:raise ValueError('Batch must contain 1..500 distinct claims; finite lease required')
    with db.connection() as c:
        c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('rq-batch:'+batch_id,))
        rows=c.execute(CLAIM_CURRENT+"""SELECT q.*,n.value,n.unit,n.metric_type,n.research_object,b.id backlog_id
          FROM active_claims q JOIN cq_active_quantities n ON n.research_id=q.research_id
          JOIN rq_verification_backlog b ON b.research_id=q.research_id
          WHERE q.research_id=ANY(%s) AND q.priority='P0' AND q.body_complete
          AND q.eligibility='BODY_QUOTE_SUPPORTED' AND b.status='NEEDS_OPERATOR_SOURCE'
          AND b.attempts<b.max_attempts
          AND (b.assigned_batch=%s OR b.assigned_batch IS NULL OR b.lease_until<now())
          ORDER BY q.source_url,q.research_id FOR UPDATE OF b SKIP LOCKED""",(ids,batch_id)).fetchall()
        for r in rows:
            c.execute("""UPDATE rq_verification_backlog SET assigned_batch=%s,lease_until=now()+(%s*interval '1 minute'),
              checkpoint=checkpoint||jsonb_build_object('last_batch_id',%s::text,'assigned_at',now(),'external_search_executed',false,
                'assignment_history',coalesce(checkpoint->'assignment_history','[]'::jsonb)||
                   jsonb_build_array(jsonb_build_object('batch_id',%s::text,'assigned_at',now(),'lease_minutes',%s::integer))),
              updated_at=now() WHERE research_id=%s""",(batch_id,lease_minutes,batch_id,batch_id,lease_minutes,r['research_id']))
    selected={r['research_id'] for r in rows}
    return {'batch_id':batch_id,'reserved':len(rows),'requested':len(ids),
      'excluded_ids':[i for i in ids if i not in selected],'items':rows,
      'lease_minutes':lease_minutes,'network_requests':0,'attempts_consumed':0,
      'status':'RESERVED_NOT_VERIFIED','source_rows_modified':False}

def batch_checkpoint(batch_id):
    with db.connection() as c:
        pending=c.execute("""SELECT b.id,b.research_id,b.priority,b.status,b.attempts,b.max_attempts,b.assigned_batch,b.lease_until,b.checkpoint,
          q.observation_id,q.article_id,q.article_version,q.source_url FROM rq_verification_backlog b JOIN rq_claims q ON q.research_id=b.research_id
          WHERE b.assigned_batch=%s OR b.checkpoint->>'last_batch_id'=%s ORDER BY q.source_url,b.research_id""",(batch_id,batch_id)).fetchall()
        cases=c.execute('SELECT id,research_id,outcome,review_sequence,parent_case_id,batch_id,created_at FROM rq_cases WHERE batch_id=%s ORDER BY review_sequence',(batch_id,)).fetchall()
    return {'batch_id':batch_id,'backlog':pending,'actual_cases':cases,'unique_research_records':len({r['research_id'] for r in cases}),'reserved_is_not_executed':True}

def snapshot():
    with db.connection() as c:
        return {'current_by_status':c.execute(CASE_CURRENT+'SELECT outcome,count(*) unique_records FROM latest_cases GROUP BY outcome').fetchall(),
          'history_by_status':c.execute('SELECT outcome,count(*) historical_cases FROM rq_cases GROUP BY outcome').fetchall(),
          'backlog':c.execute(CLAIM_CURRENT+"""SELECT b.priority,b.status,count(*) tasks,count(*) FILTER(WHERE b.lease_until>now()) leased
             FROM rq_verification_backlog b JOIN active_claims q ON q.research_id=b.research_id GROUP BY b.priority,b.status""").fetchall(),
          'observed_at':datetime.now(timezone.utc).isoformat()}


def cohort_progress(baseline_path):
    baseline_path=Path(baseline_path).resolve();before=json.loads(baseline_path.read_text('utf-8-sig'))
    terminal={'PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED','FORECAST_SOURCE_CONFIRMED','OPINION_ATTRIBUTED','CONFLICT'}
    decided={r['research_id'] for r in before['cases'] if r['outcome'] in terminal}
    initial_case_ids={r['id'] for r in before['cases']}
    initial_reviewed_ids={r['research_id'] for r in before['cases']}
    baseline_pending=sum(r.get('n',r.get('tasks',0)) for r in before['backlog'] if r['status']=='NEEDS_OPERATOR_SOURCE')
    with db.connection() as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        frozen=c.execute("SELECT research_id FROM rq_claims WHERE eligibility='BODY_QUOTE_SUPPORTED' AND created_at<=%s AND NOT(research_id=ANY(%s))",(before['observed_at'],list(decided))).fetchall()
        ids=[r['research_id'] for r in frozen]
        if len(ids)!=baseline_pending:raise ValueError('Frozen baseline reconstruction differs from original pending count; do not silently change denominator')
        current=c.execute('SELECT research_id,verification_status,priority FROM rq_claims WHERE research_id=ANY(%s)',(ids,)).fetchall()
        initial_p0=json.loads((baseline_path.parent/'p0-candidates.json').read_text('utf-8-sig'))
        p0_ids={r['research_id'] for r in initial_p0}
        new_cases=c.execute('SELECT id,research_id,outcome,parent_case_id,batch_id,review_sequence FROM rq_cases WHERE NOT(id=ANY(%s)) ORDER BY review_sequence',(list(initial_case_ids),)).fetchall()
        reopened=c.execute("SELECT research_id,verification_status FROM rq_claims WHERE research_id=ANY(%s) AND verification_status NOT IN ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED','FORECAST_SOURCE_CONFIRMED','OPINION_ATTRIBUTED','CONFLICT')",(list(decided),)).fetchall()
        def counts(rows):
            result={}
            for row in rows:result[row['verification_status']]=result.get(row['verification_status'],0)+1
            return result
        all_counts=counts(current);p0_counts=counts([r for r in current if r['research_id'] in p0_ids])
        active=c.execute(CLAIM_CURRENT+'SELECT count(*) n FROM active_claims WHERE research_id=ANY(%s)',(ids,)).fetchone()['n']
    return {'baseline_observed_at':before['observed_at'],'baseline_pending':baseline_pending,
      'frozen_record_ids_sha256':__import__('hashlib').sha256('\n'.join(sorted(ids)).encode()).hexdigest(),
      'frozen_current_statuses':all_counts,'frozen_remaining':sum(v for k,v in all_counts.items() if k not in terminal),
      'frozen_resolved':sum(v for k,v in all_counts.items() if k in terminal),'initial_p0_quantitative':len(p0_ids),
      'frozen_p0_statuses':p0_counts,'frozen_p0_remaining':sum(v for k,v in p0_counts.items() if k not in terminal),
      'active_projection_overlap':active,'superseded_source_frozen_records':len(ids)-active,
      'reopened_prior_reviewed':reopened,'historical_new_case_rows':len(new_cases),
      'new_case_unique_research_ids':len({r['research_id'] for r in new_cases}),
      'first_time_reviewed_unique':len({r['research_id'] for r in new_cases}-initial_reviewed_ids),
      'previously_reviewed_rechecks_unique':len({r['research_id'] for r in new_cases}&initial_reviewed_ids),
      'conflict_review_case_rows':sum(bool(r['parent_case_id']) for r in new_cases),
      'new_p0_unique_records_reviewed':len({r['research_id'] for r in new_cases if r['research_id'] in p0_ids}),
      'new_cases':new_cases,'network_requests':0,'denominator_is_frozen':True}

def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['reserve','checkpoint','snapshot','progress']);p.add_argument('--selection');p.add_argument('--batch-id');p.add_argument('--output');p.add_argument('--baseline');a=p.parse_args()
    if a.command=='reserve':
        source=json.loads(Path(a.selection).read_text('utf-8-sig'));rows=source if isinstance(source,list) else source['rows']
        result=reserve_batch(a.batch_id,[r['research_id'] for r in rows])
    elif a.command=='checkpoint':result=batch_checkpoint(a.batch_id)
    elif a.command=='progress':result=cohort_progress(a.baseline)
    else:result=snapshot()
    text=json.dumps(result,ensure_ascii=False,indent=2,default=str)
    if a.output:
        target=Path(a.output)
        if target.exists():raise ValueError('Preserve old receipt; choose a new output path')
        target.parent.mkdir(parents=True,exist_ok=True);target.write_text(text,encoding='utf-8')
        print(json.dumps({k:v for k,v in result.items() if k not in ('items','backlog','actual_cases','new_cases')},ensure_ascii=False,default=str))
    else:print(text)
if __name__=='__main__':main()

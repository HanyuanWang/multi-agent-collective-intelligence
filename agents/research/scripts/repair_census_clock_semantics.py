"""Dry default: preserve records before removing unproven feed-clock fields.

Only a source_changed/reference-clock error proven from original non-midnight
pages may be resumed. Count changes, malformed/duplicate pages and paused or
otherwise controlled queues are excluded. Existing generations/pages/IDs stay.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import store,submission_census as census


def immutable(prefix,data):
    raw=json.dumps(data,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode('utf-8')
    path=ROOT/'data/acceptance'/(prefix+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+store.identifier()+'.json')
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as output:output.write(raw);output.flush();os.fsync(output.fileno())
    return {'path':str(path),'sha256':hashlib.sha256(raw).hexdigest()}


def eligibility(row,queue,pages):
    if row['state']!='source_changed' or (row.get('error') or {}).get('code')!='source_index_snapshot_changed':return False,'not_source_changed_clock_error'
    if not queue or queue['state'] not in ('queued','retry_wait') or (queue.get('error') or {}).get('code')!='source_index_snapshot_changed':return False,'queue_not_auto_clock_retry'
    if len(pages)<2:return False,'insufficient_original_page_proof'
    if any(page['generation']!=row['generation']-1 for page in pages):return False,'not_failed_previous_generation'
    if len({page['source_total'] for page in pages})!=1:return False,'source_totals_changed_too'
    if type(pages[0]['source_total']) is not int or pages[0]['source_total']<0:return False,'invalid_source_total'
    if any(page['unparsed'] for page in pages):return False,'unparsed_source_entries'
    ids=[identifier for page in pages for identifier in page['source_ids']]
    if len(ids)!=len(set(ids)):return False,'duplicate_source_ids'
    literals=[];instants=[]
    for page in pages:
        coverage=dict(page['coverage'],raw_path=page['raw_path'],raw_sha256=page['raw_sha256'])
        literal=census._feed_updated(coverage);clock=census._index_clock(coverage)
        instant=census._timestamp(literal)
        if not isinstance(literal,str) or instant is None or clock is not None:return False,'not_proven_nonmidnight_source_metadata'
        # A parseable timestamp without explicit source timezone is unproven,
        # not evidence that the old error was solely response-time variation.
        try:
            if datetime.fromisoformat(literal.replace('Z','+00:00')).tzinfo is None:return False,'source_timezone_missing'
        except ValueError:return False,'source_timestamp_invalid'
        literals.append(literal);instants.append(instant)
    error=row['error']
    if census._timestamp(error.get('previous_index_clock')) not in instants or census._timestamp(error.get('new_index_clock'))!=instants[-1]:return False,'error_does_not_match_original_source_pages'
    return True,{'native_feed_updated_values':literals,'failed_generation':row['generation']-1,
                'source_total':pages[0]['source_total'],'retained_source_pages':len(pages)}


def repair(campaign_id=None,apply=False):
    with store.connection() as conn:
        scopes=conn.execute("""SELECT * FROM submission_census_scopes WHERE (%s::text IS NULL OR campaign_id=%s)
          AND (reference_index_updated_at IS NOT NULL OR (state='source_changed' AND error->>'code'='source_index_snapshot_changed'))
          ORDER BY id"""+(' FOR UPDATE' if apply else ''),(campaign_id,campaign_id)).fetchall()
        ids=[row['id'] for row in scopes]
        queues=conn.execute("SELECT * FROM pipeline_queue WHERE kind='independent_census' AND payload->>'census_id'=ANY(%s) ORDER BY id"+(' FOR UPDATE' if apply else ''),(ids,)).fetchall()
        by_scope={queue['payload']['census_id']:queue for queue in queues}
        clear=[];resume=[];excluded=[]
        for row in scopes:
            clock=census._reference_clock(row)
            if row['reference_index_updated_at'] is not None and clock is None:clear.append(row['id'])
            if row['state']!='source_changed':continue
            pages=conn.execute('SELECT * FROM submission_census_pages WHERE scope_id=%s AND generation=%s ORDER BY created_at',(row['id'],row['generation']-1)).fetchall()
            eligible,reason=eligibility(row,by_scope.get(row['id']),pages)
            if eligible:resume.append({'scope_id':row['id'],'task_id':by_scope[row['id']]['id'],'proof':reason})
            else:excluded.append({'scope_id':row['id'],'reason':reason})
        affected=set(clear)|{item['scope_id'] for item in resume}
        result={'checked_at':store.timestamp(),'dry_run':not apply,'applied':False,'campaign_id':campaign_id,
            'clock_policy':census.CLOCK_POLICY,'official_documentation':census.CLOCK_POLICY_URL,
            'notes':'Feed.updated is query-feed metadata documented at local midnight, not a global transactional index generation. Actual native non-midnight times are retained as evidence. No timestamp is rounded or promoted to a generation.',
            'unproven_clock_fields_to_clear':clear,'clock_only_retries_to_resume':resume,'excluded_source_changed_scopes':excluded,
            'source_pages_ids_counts_generations_preserved':True,'verified_state_never_forced':True}
        if apply and affected:
            result['backup']=immutable('before-census-clock-repair',{'scopes':[row for row in scopes if row['id'] in affected],
                'queues':[queue for queue in queues if queue['payload']['census_id'] in affected],
                'policy':census.CLOCK_POLICY,'official_documentation':census.CLOCK_POLICY_URL})
            if clear:conn.execute('UPDATE submission_census_scopes SET reference_index_updated_at=NULL,updated_at=now() WHERE id=ANY(%s)',(clear,))
            for item in resume:
                conn.execute("UPDATE submission_census_scopes SET state='queued',error=NULL,updated_at=now() WHERE id=%s",(item['scope_id'],))
                conn.execute("UPDATE pipeline_queue SET state='queued',error=NULL,next_run_at=now(),claimed_by=NULL,completed_at=NULL WHERE id=%s",(item['task_id'],))
            result['applied']=True
    result['proof']=immutable('census-clock-repair-'+('applied' if apply else 'dry-run'),result)
    print(json.dumps({'dry_run':not apply,'applied':result['applied'],'clear_unproven_clocks':len(clear),
        'resume_clock_only_retries':len(resume),'excluded':len(excluded),'proof':result['proof']},ensure_ascii=False),flush=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--campaign-id');parser.add_argument('--apply',action='store_true')
    args=parser.parse_args();repair(args.campaign_id,args.apply)

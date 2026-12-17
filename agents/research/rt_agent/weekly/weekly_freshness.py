"""Author-scoped change detection and bounded reuse of completed investigations."""
import hashlib,json
from datetime import datetime,timedelta,timezone
from psycopg.types.json import Jsonb
VERSION='author-evidence-fingerprint-v1'
# These are existing author tables. Never query the full paper corpus here.
TABLES=('author_profiles','author_identity_claims','author_papers','author_external_works',
 'author_field_observations','author_facts','researcher_dd_reports','author_collection_scores',
 'author_dimension_gap_reviews','scholar_company_relationships')

def fingerprints(conn,author_ids):
    ids=sorted({str(a) for a in author_ids})
    if len(ids)>500:raise ValueError('Author fingerprint batch exceeds 500')
    if not ids:return {}
    parts={aid:{} for aid in ids}
    for table in TABLES:
        # Stable JSONB representation; scheduling/collection timestamps are not
        # scientific evidence changes. Actual content/status/identity changes are.
        rows=conn.execute(f'''SELECT author_id,md5(string_agg(h,',' ORDER BY h)) digest,count(*) n FROM (
          SELECT author_id,md5((to_jsonb(t)-'updated_at'-'created_at'-'collected_at'-'last_verified_at')::text) h
          FROM {table} t WHERE author_id=ANY(%s::uuid[])) q GROUP BY author_id''',(ids,)).fetchall()
        for row in rows:parts[str(row['author_id'])][table]=[row['digest'],row['n']]
    # Snapshot refresh timestamps are ignored; score content is relevant.
    rows=conn.execute("SELECT author_id,md5(COALESCE(document->'metrics','{}'::jsonb)::text) digest FROM author_profile_snapshots WHERE author_id=ANY(%s::uuid[])",(ids,)).fetchall()
    for row in rows:parts[str(row['author_id'])]['snapshot_metrics']=row['digest']
    return {aid:{'version':VERSION,'sha256':hashlib.sha256(json.dumps(p,sort_keys=True,separators=(',',':')).encode()).hexdigest()}
      for aid,p in parts.items()}

def previous_results(conn,author_ids,exclude_job=None):
    if not author_ids:return {}
    rows=conn.execute('''SELECT DISTINCT ON(i.author_id) i.* FROM weekly_scholar_items i
      WHERE i.author_id=ANY(%s::uuid[]) AND i.status IN ('completed','completed_with_gaps')
      AND (%s::uuid IS NULL OR i.job_id<>%s::uuid)
      ORDER BY i.author_id,i.completed_at DESC,i.job_id DESC''',(list(author_ids),exclude_job,exclude_job)).fetchall()
    return {str(r['author_id']):r for r in rows}

def reuse_state(prior,current,now=None,max_age_days=7):
    now=now or datetime.now(timezone.utc)
    result={'complete':False,'evidence_unchanged':False,'reason':'NO_PREVIOUS_COMPLETION','reusable_review':None}
    if not prior:return result
    cp=prior.get('checkpoint') or {};old=cp.get('source_fingerprint') or {}
    at=prior.get('completed_at')
    if isinstance(at,str):
        try:at=datetime.fromisoformat(at.replace('Z','+00:00'))
        except ValueError:at=None
    if not isinstance(at,datetime) or not at.tzinfo or not timedelta(0)<=now-at<=timedelta(days=max_age_days):
        result['reason']='PREVIOUS_COMPLETION_EXPIRED_OR_INVALID';return result
    if not old or old!=current:result['reason']='EVIDENCE_CHANGED_OR_BASELINE_MISSING';return result
    startup=cp.get('startup') or {};company=cp.get('company_saved') or {}
    if startup.get('status') in {'STARTUP_CANDIDATE','IDENTITY_UNCERTAIN'} or company.get('status')=='pending_review':
        result['reason']='RELATIONSHIP_REVIEW_UNRESOLVED';return result
    if not startup.get('completed_at') or not startup.get('search_receipts') or company.get('status') not in {'linked','not_applicable'}:
        result['reason']='PRIOR_REVIEW_RECEIPT_MISSING';return result
    if startup.get('status')=='FOUNDER_CONFIRMED' and (company.get('status')!='linked' or not company.get('relationship_evidence_ids')):
        result['reason']='FOUNDER_EVIDENCE_MISSING';return result
    scores=prior.get('score_status') or {}
    result.update(complete=len(scores)==6 and all(m.get('score_status')=='SCORED' for m in scores.values()),
      evidence_unchanged=True,reason='RECENT_SAME_EVIDENCE',
      reusable_review={'prior_job_id':str(prior['job_id']),'prior_completed_at':at.isoformat(),
        'source_fingerprint':current,'startup':startup,'company_saved':company})
    return result

def save_completion_fingerprint(conn,jid,aid):
    digest=fingerprints(conn,[aid])[str(aid)]
    conn.execute('UPDATE weekly_scholar_items SET checkpoint=checkpoint || %s WHERE job_id=%s AND author_id=%s',
      (Jsonb({'source_fingerprint':digest}),jid,aid))
    return digest

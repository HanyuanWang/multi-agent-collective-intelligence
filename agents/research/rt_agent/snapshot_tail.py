"""Official snapshot bootstrap plus a conservative OAI tail, with separate proofs.

The archive's source ID inventory is a denominator only for that frozen archive.
An independent whole-window source census and stratified checks remain required
by the caller; neither tail exhaustion nor local L1 counts substitutes for them.
"""
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from .storage_paths import stored_path
from psycopg.types.json import Jsonb
from . import history, monitor_store as ms, store

STRONG={'verified_v1_history','verified_submission_history','verified_snapshot_v1_history'}


def categories(campaign):
    c=campaign['config']
    return list(dict.fromkeys(c.get('core',history.CORE)+c.get('cross',history.CROSS)+c.get('science',history.SCIENCE)))


def bounds(campaign,manifest,overlap_days=7):
    if overlap_days<7:raise ValueError('At least seven days of source overlap required')
    stamp=datetime.fromisoformat(manifest['metadata_updated_at'].replace('Z','+00:00'))
    return max(campaign['target_start'],stamp.date()-timedelta(days=overlap_days)),campaign['harvest_cutoff'],stamp


def seed(campaign_id,snapshot_id='cornell-arxiv-v310',overlap_days=7):
    campaign=store.one('SELECT * FROM historical_campaigns WHERE id=%s',(campaign_id,))
    asset=store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s',(snapshot_id,))
    if not campaign or not asset:raise ValueError('Existing campaign and registered official snapshot required')
    manifest=asset['source_manifest'];wanted=categories(campaign)
    if (set(manifest['target_categories'])!=set(wanted) or manifest['target_start']!=str(campaign['target_start'])
        or manifest['target_end']!=str(campaign['target_end'])):
        raise ValueError('Snapshot selection differs from campaign; no coverage mode changed')
    start,end,stamp=bounds(campaign,manifest,overlap_days)
    if start>end:raise ValueError('Snapshot newer than frozen campaign cutoff; no tail fabricated')
    ids=[]
    with store.connection() as conn:
        conn.execute('SELECT id FROM historical_campaigns WHERE id=%s FOR UPDATE',(campaign_id,))
        for category in wanted:
            existing=conn.execute('''SELECT p.id,p.start_datestamp,p.end_datestamp,t.overlap_days
                FROM snapshot_oai_tails t JOIN historical_partitions p ON p.id=t.partition_id
                WHERE t.campaign_id=%s AND t.snapshot_id=%s AND t.category=%s''',(campaign_id,snapshot_id,category)).fetchone()
            if existing:
                if existing['start_datestamp']!=start or existing['end_datestamp']!=end or existing['overlap_days']!=overlap_days:
                    raise ValueError('Existing tail mapping has different bounds; retain it and plan a separately versioned snapshot scope')
                ids.append(existing['id']);continue
            exemplar=conn.execute("""SELECT * FROM historical_partitions WHERE campaign_id=%s AND category=%s
                AND metadata_prefix='arXivRaw' ORDER BY created_at LIMIT 1""",(campaign_id,category)).fetchone()
            if not exemplar:raise ValueError('No source-verified OAI set mapping for '+category)
            key=ms.digest(['snapshot-oai-tail',campaign_id,snapshot_id,category,str(start),str(end)])
            row=conn.execute('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,
                metadata_prefix,start_datestamp,end_datestamp) VALUES(%s,%s,%s,%s,%s,%s,'arXivRaw',%s,%s)
                ON CONFLICT(identity_key) DO UPDATE SET identity_key=excluded.identity_key RETURNING id''',
                (store.identifier(),campaign_id,key,category,exemplar['scope_type'],exemplar['set_spec'],start,end)).fetchone()
            conn.execute('''INSERT INTO snapshot_oai_tails(campaign_id,snapshot_id,category,partition_id,overlap_days,source_snapshot_time)
                VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(campaign_id,snapshot_id,category) DO NOTHING''',
                (campaign_id,snapshot_id,category,row['id'],overlap_days,stamp))
            ids.append(row['id'])
        conn.execute("UPDATE historical_campaigns SET config=config||%s WHERE id=%s",
            (Jsonb({'bulk_bootstrap_asset':snapshot_id,'bulk_bootstrap_policy':'official-snapshot-plus-oai-tail-and-independent-census-v1'}),campaign_id))
    history.event(campaign_id,'historical','official_snapshot_tail_planned','queued',
        {'snapshot_id':snapshot_id,'tail_from':str(start),'tail_through':str(end),'partitions':len(ids),'overlap_days':overlap_days,
         'existing_tasks_preserved':True,'complete_coverage_claimed':False})
    return {'snapshot_id':snapshot_id,'tail_from':str(start),'tail_through':str(end),'partition_ids':ids}


def _audit_receipt(asset,scan):
    from .bulk_snapshot_scan import _approved
    path=_approved(scan['cursor']['audit_path'])
    if not path.is_file():raise ValueError('Source ID audit file missing')
    # mode=ro prevents an absent evidence path silently creating an empty DB.
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=10)) as db:
        meta=dict(db.execute('SELECT key,value FROM scan_meta'))
        if meta.get('archive_sha256')!=asset['archive_sha256'] or meta.get('scan_complete')!='true':
            raise ValueError('Source ID inventory has no matching completed archive receipt')
        scope=json.loads(meta['scope']);counts=json.loads(meta['source_identity_counts'])
        if int(meta['scan_final_line'])!=scan['line_number'] or counts['source_lines']!=scan['total_records']:
            raise ValueError('EOF source inventory and durable scan checkpoint differ')
        actual=db.execute('SELECT count(*) FROM matched_ids').fetchone()[0]
        if counts['selected_unique_ids']!=actual or actual!=scan['matched_records']:
            raise ValueError('Selected source inventory count differs from scan ledger')
        return {'path':str(path),'archive_sha256':meta['archive_sha256'],'scope':scope,'counts':counts,
                'category_month_counts':json.loads(meta['source_category_month_counts'])}


def _source_id_comparison(receipt,asset_id):
    """Exact set comparison: equal counts alone cannot prove equal identities."""
    missing=[];missing_count=0;source_count=0
    with closing(sqlite3.connect(stored_path(receipt['path']).as_uri()+'?mode=ro',uri=True,timeout=10)) as source,store.connection() as conn:
        cursor=source.execute('SELECT arxiv_id FROM matched_ids ORDER BY arxiv_id')
        while True:
            batch=[r[0] for r in cursor.fetchmany(10000)]
            if not batch:break
            source_count+=len(batch)
            found={r['arxiv_id'] for r in conn.execute('SELECT arxiv_id FROM bulk_snapshot_record_ids WHERE snapshot_id=%s AND arxiv_id=ANY(%s)',
                                                     (asset_id,batch)).fetchall()}
            absent=[value for value in batch if value not in found]
            missing_count+=len(absent);missing.extend(absent[:max(0,100-len(missing))])
        local_count=conn.execute('SELECT count(*) n FROM bulk_snapshot_record_ids WHERE snapshot_id=%s',(asset_id,)).fetchone()['n']
    return {'source_unique_ids':source_count,'selected_ledger_ids':local_count,'missing_source_ids':missing_count,
            'missing_source_id_sample':missing,'unexpected_ledger_ids':local_count-(source_count-missing_count),
            'exact_id_set_match':not missing_count and local_count==source_count}


def scan_readiness(campaign,asset,scan):
    """Keep global anomalies, permit only an explicitly reviewed scope decision."""
    from .snapshot_proof import complete_receipt
    result={'ready':False,'global_scan_state':scan.get('state') if scan else None}
    if not scan or not asset or not complete_receipt(asset) or scan['unparsed_records'] or scan['unknown_date_records']:
        return result
    if scan['state']=='completed' and not scan['duplicate_records']:
        return dict(result,ready=True)
    if scan['state']=='completed_with_gaps' and scan['duplicate_records']:
        from .snapshot_duplicates import review
        scope={'categories':categories(campaign),'start_date':str(campaign['target_start']),'end_date':str(campaign['target_end'])}
        decision=review(asset,scan,scope,campaign['config'].get('snapshot_duplicate_review'))
        result['duplicate_review']=decision;result['ready']=decision['accepted']
    return result


def progress(campaign):
    asset_id=campaign.get('config',{}).get('bulk_bootstrap_asset')
    result={'configured':bool(asset_id),'passed':False,'snapshot_id':asset_id,'remaining_ranges':[],
       'parse_failures':0,'boundary':'Frozen archive enumeration plus OAI overlap only; whole-window independent census and strata must also pass.'}
    if not asset_id:return result
    asset=store.one('SELECT * FROM bulk_snapshot_assets WHERE id=%s',(asset_id,))
    if not asset:return dict(result,error='snapshot_asset_missing')
    result['asset']={k:asset[k] for k in ('id','state','archive_bytes','archive_sha256','member_name','member_uncompressed_bytes','member_crc32','verified_at')}
    result['source_url']=asset['source_manifest']['source_url'];result['snapshot_updated_at']=asset['source_manifest']['metadata_updated_at']
    scan=store.one('SELECT * FROM bulk_snapshot_scans WHERE snapshot_id=%s ORDER BY completed_at DESC NULLS LAST LIMIT 1',(asset_id,))
    result['scan']=scan
    pending=store.rows("""SELECT kind,state,count(*) n FROM pipeline_queue WHERE payload->>'snapshot_id'=%s
          AND kind IN ('bulk_metadata_page','bulk_taxonomy_page') GROUP BY kind,state""",(asset_id,))
    result['handoff_queue']=pending
    pending_l1=sum(r['n'] for r in pending if r['kind']=='bulk_metadata_page' and r['state']!='completed')
    result['pending_metadata_chunks']=pending_l1
    wanted=categories(campaign);start,end,_=bounds(campaign,asset['source_manifest'])
    rows=store.rows('''SELECT p.*,t.overlap_days,t.source_snapshot_time FROM snapshot_oai_tails t
        JOIN historical_partitions p ON p.id=t.partition_id WHERE t.campaign_id=%s AND t.snapshot_id=%s''',(campaign['id'],asset_id))
    by_category={r['category']:r for r in rows};completed=0
    tail_ids=[r['id'] for r in rows]
    tail_pending=store.rows('''WITH affected AS (
        SELECT q.id FROM pipeline_queue q WHERE q.role='normalization' AND q.payload->>'partition_id'=ANY(%s)
        UNION SELECT q.id FROM harvest_pages p JOIN pipeline_queue q ON q.payload->>'page_id'=p.id
          AND q.role='normalization' WHERE p.partition_id=ANY(%s)
        ) SELECT q.kind,q.state,count(*) n FROM affected a JOIN pipeline_queue q ON q.id=a.id
        GROUP BY q.kind,q.state''',(tail_ids,tail_ids)) if tail_ids else []
    result['tail_normalization_queue']=tail_pending
    pending_tail=sum(r['n'] for r in tail_pending if r['state']!='completed')
    result['pending_tail_normalization_tasks']=pending_tail
    for category in wanted:
        row=by_category.get(category)
        good=bool(row and row['metadata_prefix']=='arXivRaw' and row['start_datestamp']<=start and row['end_datestamp']>=end
            and row['state']=='completed' and row['pagination_complete'] and not row['parse_failures'])
        completed+=int(good)
        if not good:result['remaining_ranges'].append({'category':category,'start_datestamp':start,'end_datestamp':end,
            'partition_id':row['id'] if row else None,'state':row['state'] if row else 'not_planned',
            'cursor':row['cursor'] if row else None,'error':row['error'] if row else None})
    result.update(expected_partitions=len(wanted),completed_partitions=completed,tail_from=start,tail_through=end,
        parse_failures=sum(r['parse_failures'] for r in rows)+(scan['unparsed_records'] if scan else 0))
    readiness=scan_readiness(campaign,asset,scan);result['source_scan_readiness']=readiness
    if not readiness['ready']:return result
    acknowledged=readiness.get('duplicate_review',{}).get('acknowledged_duplicate_lines',0)
    if (scan['unparsed_records'] or scan['unknown_date_records'] or
        scan['cursor'].get('member_byte_offset')!=asset['member_uncompressed_bytes']):return result
    try:receipt=_audit_receipt(asset,scan)
    except (ValueError,KeyError,OSError,sqlite3.Error) as exc:return dict(result,error=str(exc))
    scope=receipt['scope']
    if set(scope.get('categories',[]))!=set(wanted) or scope.get('start_date')!=str(campaign['target_start']) or scope.get('end_date')!=str(campaign['target_end']):
        return dict(result,error='completed_scan_scope_differs_from_campaign')
    counts=receipt['counts'];result['source_inventory']=receipt
    if (counts['source_unique_ids']+acknowledged!=counts['source_lines'] or counts['parse_failures']
        or counts['duplicate_source_lines']!=acknowledged or counts['unknown_date_records']):return result
    local=store.one('''SELECT count(*) expected_from_source_inventory,
        count(*) FILTER(WHERE c.id IS NULL) missing_candidates,
        count(*) FILTER(WHERE c.id IS NOT NULL AND (s.candidate_id IS NULL OR COALESCE(s.submission_date_status,'unknown_date')<>ALL(%s)
           OR s.first_submitted_at IS NULL OR s.target_membership<>'in_target')) dates_unverified,
        count(*) FILTER(WHERE c.id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM candidate_observations o
           WHERE o.candidate_id=c.id AND o.job_id=%s)) missing_source_observations
        FROM bulk_snapshot_record_ids r LEFT JOIN research_candidates c ON c.candidate_key='arxiv:'||r.arxiv_id
        LEFT JOIN paper_index_state s ON s.candidate_id=c.id WHERE r.snapshot_id=%s''',(list(STRONG),scan['id'],asset_id))
    result['source_inventory_reconciliation']=local
    identities=_source_id_comparison(receipt,asset_id);result['source_identity_comparison']=identities
    result['passed']=bool(not result['remaining_ranges'] and not pending_l1 and not pending_tail and identities['exact_id_set_match']
        and local['expected_from_source_inventory']==counts['selected_unique_ids']
        and not any(local[k] for k in ('missing_candidates','dates_unverified','missing_source_observations')))
    return result

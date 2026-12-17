"""Fast HTTP coverage view of durable validation plus conservative freshness.

The independent background evaluator still performs every source-ID, date and
stratified comparison. This module never performs those comparisons, repairs,
downloads, or turns stored progress into a new verification result.
"""
import hashlib,json,threading
from collections import Counter,defaultdict
from concurrent.futures import Future
from datetime import datetime,timezone
from pathlib import Path
from .storage_paths import stored_path
from urllib.parse import urlsplit
from . import acquisition,monitor_store as ms
from . import history,store
from .snapshot_proof import complete_receipt

MODE='last_durable_report_with_freshness_check'
_COUNT_LOCK=threading.Lock()
_COUNT_INFLIGHT=None


def _same_duplicate_review_reference(reference,decision):
    """Authenticate one approved file even through preserved C/D junctions.

    A shared basename or content hash alone is insufficient: both paths must
    resolve to the same real file inside the existing acceptance directory.
    Recheck its current bytes within the native review's existing2MB bound.
    """
    digest=reference.get('sha256')
    if (decision.get('accepted') is not True or not isinstance(digest,str)
        or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest)
        or digest!=decision.get('evidence_sha256')):return False
    try:
        declared=stored_path(reference['path']).resolve(strict=True)
        evaluated=stored_path(decision['evidence_path']).resolve(strict=True)
        approved=(store.ROOT/'data/acceptance').resolve()
        if (declared!=evaluated or not declared.is_relative_to(approved)
            or declared==approved or not declared.is_file() or declared.stat().st_size>2_000_000):return False
        actual=hashlib.sha256()
        with declared.open('rb') as source:
            for chunk in iter(lambda:source.read(1024*1024),b''):actual.update(chunk)
        return actual.hexdigest()==digest
    except (OSError,ValueError,TypeError,KeyError):return False


def _explicit_arxiv_or_unknown_claim(obj):
    """A malformed explicit identity is uncertainty, never proof of absence."""
    if not isinstance(obj,dict):return True
    def present(value):return value is not None and value!='' and value!=[] and value!={}
    if any(present(obj.get(field)) for field in ('arxiv_id','canonical_arxiv_id','oai_identifier','raw_entry','raw_metadata_xml')):return True
    identifiers=obj.get('identifiers')
    return bool((present(identifiers) and (not isinstance(identifiers,dict) or present(identifiers.get('arxiv'))))
        or 'arxiv' in str(obj.get('doi') or '').lower())


def _current_non_arxiv_url_row(row):
    """Recheck mutable stored identity, not just its queued input snapshot."""
    try:
        metadata=row['metadata'];url=row['canonical_url']
        if _explicit_arxiv_or_unknown_claim(metadata) or not isinstance(url,str) or not url:return False
        key,_=ms.identity({'url':url,'metadata':metadata})
        return key.startswith('url:') and key==row['candidate_key']
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return False


def _official_non_arxiv_keys(row):
    """Return only a durably proved generic official URL page's identities.

    Missing provenance, unsupported links, any explicit arXiv data (including
    malformed IDs), or any uncertain candidate shape keep the strict barrier.
    """
    try:
        payload=row['payload'];coverage=payload['coverage'];page=row['page'];inventory=row['inventory'];registry=row['registry'];job=row['job']
        source_id=inventory['source_id'];raw_sha=page['raw_sha256'];source_url=page['source_url'];page_cov=page['coverage']
        if (row['identity_key']!='source-history:'+page['id'] or payload['job_id']!=inventory['task_id']
            or page['inventory_id']!=inventory['id'] or page['generation']!=inventory['generation']
            or inventory['provider']!='official_link_frontier' or inventory['scope'].get('provider')!='official_publications'
            or registry.get('owner_agent')!='research-technology' or registry.get('source_id')!=source_id
            or registry.get('connector')!='official_html' or job.get('provider')!='official_inventory' or job.get('source_id')!=source_id
            or coverage.get('source_inventory_id')!=inventory['id'] or coverage.get('source_id')!=source_id
            or page['parse_failures']!=[] or page_cov.get('unsupported_source_links')!=[]):return None
        if (not isinstance(raw_sha,str) or len(raw_sha)!=64 or any(c not in '0123456789abcdef' for c in raw_sha)
            or any(c.get('provider')!='official_publications' or c.get('raw_sha256')!=raw_sha
                or c.get('endpoint')!=source_url or c.get('raw_path')!=page['raw_path'] for c in (coverage,page_cov))):return None
        host=urlsplit(registry['original_url']).hostname
        if not host or urlsplit(inventory['scope']['url']).hostname!=host or urlsplit(source_url).hostname!=host:return None
        candidates=payload['candidates'];source_ids=page['source_ids']
        if not isinstance(candidates,list) or not 1<=len(candidates)<=10000 or not isinstance(source_ids,list):return None
        urls=[];keys=[]
        for candidate in candidates:
            meta=candidate['metadata'];url=candidate['url']
            if (candidate.get('kind')!='official_page' or not isinstance(meta,dict) or urlsplit(url).hostname!=host
                or meta.get('metadata_source')!='whitelist-source-history-1' or meta.get('source_id')!=source_id
                or meta.get('source_url')!=source_url or meta.get('raw_sha256')!=raw_sha or meta.get('raw_path')!=page['raw_path']):return None
            if any(_explicit_arxiv_or_unknown_claim(obj) for obj in (candidate,meta)):return None
            key,_=ms.identity(candidate)
            if not key.startswith('url:'):return None
            urls.append(url);keys.append(key)
        if len(set(urls))!=len(urls) or set(urls)!=set(source_ids) or len(set(keys))!=len(keys):return None
        path=stored_path(page['raw_path']).resolve(strict=True)
        if not acquisition.allowed_raw_path(path) or not path.is_file() or path.stat().st_size>20_000_000:return None
        digest=hashlib.sha256()
        with path.open('rb') as source:
            for chunk in iter(lambda:source.read(1024*1024),b''):digest.update(chunk)
        return keys if digest.hexdigest()==raw_sha else None
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return None


def count_snapshot(sql,args,*,timeout_seconds=8):
    """Share one current count query, without retaining a completed-value cache.

Only the count transaction receives a larger work area. A single in-flight query
also bounds memory while concurrent browser refreshes wait for that same exact
snapshot. Each caller receives its own dictionary before adding live coverage.
"""
    global _COUNT_INFLIGHT
    if type(timeout_seconds) is not int or not 1<=timeout_seconds<=180:
        raise ValueError("Bounded statistics timeout required")
    key=(sql,args,timeout_seconds)
    while True:
        with _COUNT_LOCK:
            future=_COUNT_INFLIGHT
            if future is None or future.done():
                future=Future();future._rt_count_key=key;_COUNT_INFLIGHT=future;shared=False;break
            if future._rt_count_key==key:shared=True;break
        # A different query/scope waits for the memory slot, then executes its
        # own query; it must never receive the previous query's result.
        try:future.result()
        except Exception:pass
    if not shared:
        try:
            with store.connection() as conn:
                conn.execute('SET TRANSACTION READ ONLY')
                conn.execute("SET LOCAL work_mem='64MB'")
                conn.execute(f"SET LOCAL statement_timeout='{timeout_seconds}s'")
                as_of=store.timestamp()
                result=conn.execute(sql,args).fetchone()
            future.set_result((dict(result),as_of))
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with _COUNT_LOCK:
                if _COUNT_INFLIGHT is future:_COUNT_INFLIGHT=None
    result,as_of=future.result()
    return dict(result),as_of,shared


def _time(value):
    if value is None:return None
    try:
        value=value if isinstance(value,datetime) else datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return value.astimezone(timezone.utc) if value.tzinfo else None
    except (ValueError,TypeError):return None


def _categories(campaign):
    c=campaign['config']
    return list(dict.fromkeys(c.get('core',history.CORE)+c.get('cross',history.CROSS)+c.get('science',history.SCIENCE)))


def _clean(row):return row['state']=='completed' and row['pagination_complete'] and not row['parse_failures']


def build(campaign,partitions):
    cid=campaign['id'];sid=campaign['config']['bulk_bootstrap_asset'];wanted=_categories(campaign)
    bounds=list(history.month_ranges(campaign['target_start'],campaign['target_end']))
    months=[start.strftime('%Y-%m') for start,_ in bounds]
    expected={(category,start,end) for category in wanted for start,end in bounds}
    errors=[]
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='3500ms'")
        def query(name,sql,args=(),one=False):
            try:
                with conn.transaction():
                    result=conn.execute(sql,args)
                    return result.fetchone() if one else result.fetchall()
            except Exception as exc:
                errors.append({'field':name,'code':type(exc).__name__,'message':str(exc)[:200]})
                return None if one else []
        current=query('campaign','SELECT * FROM historical_campaigns WHERE id=%s',(cid,),True)
        report_row=query('durable_report','''SELECT * FROM coverage_acceptance_reports WHERE campaign_id=%s
          ORDER BY created_at DESC LIMIT 1''',(cid,),True)
        asset=query('asset','SELECT * FROM bulk_snapshot_assets WHERE id=%s',(sid,),True)
        scan=query('scan','''SELECT id,snapshot_id,line_number,batch_count,total_records,matched_records,
          unknown_date_records,unparsed_records,duplicate_records,state,last_heartbeat,completed_at
          FROM bulk_snapshot_scans WHERE snapshot_id=%s ORDER BY completed_at DESC NULLS LAST LIMIT 1''',(sid,),True)
        tails=query('tail_mapping','SELECT * FROM snapshot_oai_tails WHERE campaign_id=%s AND snapshot_id=%s',(cid,sid))
        tail_ids=[row['partition_id'] for row in tails]
        bulk_queue=query('bulk_queue',"""SELECT kind,state,count(*) n FROM pipeline_queue
          WHERE payload->>'snapshot_id'=%s AND kind IN ('bulk_metadata_page','bulk_taxonomy_page') GROUP BY kind,state""",(sid,))
        tail_queue=query('tail_queue','''WITH affected AS (
          SELECT id FROM pipeline_queue WHERE role='normalization' AND payload->>'partition_id'=ANY(%s)
          UNION SELECT q.id FROM harvest_pages p JOIN pipeline_queue q ON q.role='normalization'
            AND q.payload->>'page_id'=p.id WHERE p.partition_id=ANY(%s))
          SELECT q.kind,q.state,count(*) n FROM affected a JOIN pipeline_queue q ON q.id=a.id GROUP BY q.kind,q.state''',
          (tail_ids,tail_ids)) if tail_ids else []
        census_rows=query('census_progress','''SELECT id,parent_id,category,start_date,end_date,state,generation,source_complete,
          source_total,page_count,updated_at,last_checked_at,verified_at,reference_index_updated_at,
          jsonb_array_length(source_ids) source_id_count,jsonb_array_length(missing_ids) missing_count,
          jsonb_array_length(pending_normalization_ids) pending_count,jsonb_array_length(date_unverified_ids) date_count,
          jsonb_array_length(scope_mismatch_ids) mismatch_count,jsonb_array_length(source_reference_missing_ids) reference_missing_count,
          jsonb_array_length(post_reference_update_ids) post_update_count FROM submission_census_scopes WHERE campaign_id=%s''',(cid,))
        audits=query('audit_progress','''SELECT id,category,sample_start,sample_end,state,source_total,checked_at,error,
          jsonb_array_length(source_ids) source_id_count,jsonb_array_length(missing_ids) missing_count
          ,jsonb_array_length(source_evidence) evidence_count
          FROM coverage_audits WHERE campaign_id=%s''',(cid,))
        normalization=query('pending_metadata',"""WITH active AS MATERIALIZED (
          SELECT id,identity_key,kind,state,payload FROM pipeline_queue WHERE role='normalization'
          AND kind IN ('metadata_page','bulk_metadata_page','parse_quarantine') AND state NOT IN ('completed','recovered'))
          SELECT q.kind,q.state,NOT COALESCE((q.kind='metadata_page' AND h.id IS NOT NULL
            AND h.provider IN ('acl_anthology','pmlr') AND h.scope->>'provider'=h.provider
            AND q.payload->'coverage'->>'provider'=h.provider
            AND starts_with(q.identity_key,'proceedings:'||h.id||':')
            AND q.payload->>'partition_id' IS NULL AND hp.id IS NULL
            AND EXISTS(SELECT 1 FROM proceedings_pages p WHERE p.harvest_id=h.id
              AND p.coverage->>'raw_sha256'=q.payload->'coverage'->>'raw_sha256')),false) applies_to_arxiv_scope,
            count(*) n FROM active q LEFT JOIN proceedings_harvests h ON h.id=q.payload->>'job_id'
            LEFT JOIN harvest_pages hp ON hp.id=q.payload->>'page_id' GROUP BY 1,2,3""")
        # Authenticate known official URL pages individually; provider names
        # alone never remove unknown metadata or parse tasks from this scope.
        official=query('pending_official_url_pages',"""SELECT q.id,q.kind,q.state,q.identity_key,q.payload,
          to_jsonb(p) page,to_jsonb(i) inventory,r.config registry,j.scope job
          FROM pipeline_queue q JOIN source_history_pages p ON q.identity_key='source-history:'||p.id
          JOIN source_history_inventories i ON i.id=p.inventory_id
          JOIN source_registry r ON r.id=i.source_id JOIN research_jobs j ON j.id=q.payload->>'job_id'
          WHERE q.role='normalization' AND q.kind='metadata_page' AND q.state NOT IN ('completed','recovered')
            AND i.provider='official_link_frontier' AND i.task_id=j.id
            AND q.payload->'coverage'->>'provider'='official_publications'""")
        official_scope_receipts=[]
        for task in official:
            keys=_official_non_arxiv_keys(task)
            if keys is None:continue
            values=query('official_url_candidate_scope',"""SELECT c.id,c.candidate_key,c.metadata,c.canonical_url,
              EXISTS(SELECT 1 FROM candidate_aliases a WHERE a.alias_candidate_id=c.id OR a.canonical_candidate_id=c.id) aliases,
              EXISTS(SELECT 1 FROM paper_work_aliases a WHERE a.alias_candidate_id=c.id OR a.canonical_candidate_id=c.id) work_aliases,
              EXISTS(SELECT 1 FROM paper_identifier_claims a WHERE a.candidate_id=c.id AND a.identifier_type='arxiv') arxiv_claims,
              starts_with(COALESCE(a.artifact_key,''),'arxiv:') arxiv_artifact
              FROM research_candidates c LEFT JOIN research_artifacts a ON a.id=c.artifact_id
              WHERE c.candidate_key=ANY(%s)""",(keys,))
            if (len(values)!=len(keys) or {v['candidate_key'] for v in values}!=set(keys)
                or any(v['aliases'] or v['work_aliases'] or v['arxiv_claims'] or v['arxiv_artifact']
                    or not _current_non_arxiv_url_row(v) for v in values)):continue
            group=next((g for g in normalization if g['kind']==task['kind'] and g['state']==task['state'] and g['applies_to_arxiv_scope']),None)
            if not group or not group['n']:continue
            group['n']-=1
            target=next((g for g in normalization if g['kind']==task['kind'] and g['state']==task['state'] and not g['applies_to_arxiv_scope']),None)
            if target:target['n']+=1
            else:normalization.append({'kind':task['kind'],'state':task['state'],'applies_to_arxiv_scope':False,'n':1})
            official_scope_receipts.append({'task_id':task['id'],'page_id':task['page']['id'],
              'source_id':task['inventory']['source_id'],'raw_sha256':task['page']['raw_sha256'],
              'non_arxiv_url_candidates':len(keys),'basis':'Exact native source page/job/registry/producer/bytes/identities; no arxiv fields or alias/claim/artifact connection'})
        source_queue=query('pending_source','''WITH active AS MATERIALIZED (
          SELECT kind,state,payload FROM pipeline_queue WHERE role='historical'
          AND kind IN ('independent_census','census_gap_repair','arxiv_record_repair')
          AND state NOT IN ('completed','completed_with_gaps','recovered'))
          SELECT kind,state,count(*) n FROM active WHERE payload->>'census_id'=ANY(%s) GROUP BY kind,state''',
          ([row['id'] for row in census_rows],)) if census_rows else []

        report=(report_row or {}).get('report') or {};level=report.get('levels',{}).get('arxiv_metadata') or {}
        raw=level.get('raw_oai') or {};proof_bulk=raw.get('official_snapshot_bootstrap') or {}
        proof_census=level.get('submission_census') or {};proof_strata=level.get('stratified_checks') or {}
        evaluated=_time(report.get('checked_at'));now=datetime.now(timezone.utc)
        reasons=[];integrity=False
        if not report_row:reasons.append('no_durable_evaluation')
        else:
            encoded=json.dumps(report,ensure_ascii=False,sort_keys=True,indent=2).encode('utf-8')
            integrity=report_row['artifact_status']=='written' and hashlib.sha256(encoded).hexdigest()==report_row['report_sha256']
            if not integrity:
                reasons.append('durable_report_integrity_or_outbox_pending')
            if report_row['acceptance_scope'] not in ('configured_metadata_sources','arxiv_configured_categories') or report.get('acceptance_scope')!=report_row['acceptance_scope']:
                reasons.append('evaluation_scope_mismatch')
        if not evaluated or evaluated>now:reasons.append('evaluation_timestamp_missing_or_future')
        if (report.get('campaign_id')!=cid or str(report.get('target_start'))!=str(campaign['target_start'])
            or str(report.get('target_end'))!=str(campaign['target_end']) or set(report.get('categories') or [])!=set(wanted)):
            reasons.append('campaign_date_or_category_scope_mismatch')
        if not current or current['config']!=campaign['config']:reasons.append('campaign_changed_during_read')
        if not asset or not complete_receipt(asset):reasons.append('snapshot_integrity_receipt_missing')
        proof_asset=proof_bulk.get('asset') or {};proof_scan=proof_bulk.get('scan') or {}
        if (proof_bulk.get('snapshot_id')!=sid or not asset or any(proof_asset.get(key)!=asset.get(key)
            for key in ('id','state','archive_sha256','archive_bytes','member_name','member_uncompressed_bytes','member_crc32'))):
            reasons.append('snapshot_asset_differs_from_evaluation')
        if not scan or any(proof_scan.get(key)!=scan.get(key) for key in ('id','snapshot_id','state','line_number','total_records',
             'matched_records','unknown_date_records','unparsed_records','duplicate_records')):
            reasons.append('snapshot_scan_differs_from_evaluation')
        if asset:
            manifest=asset['source_manifest']
            if (manifest.get('target_start')!=str(campaign['target_start']) or manifest.get('target_end')!=str(campaign['target_end'])
                or set(manifest.get('target_categories') or [])!=set(wanted)
                or str(proof_bulk.get('tail_through'))!=str(campaign['harvest_cutoff'])):
                reasons.append('snapshot_or_tail_bounds_mismatch')
        if scan and scan['duplicate_records']:
            reference=campaign['config'].get('snapshot_duplicate_review') or {}
            decision=(proof_bulk.get('source_scan_readiness') or {}).get('duplicate_review') or {}
            if not _same_duplicate_review_reference(reference,decision):
                reasons.append('duplicate_review_reference_changed_or_missing')

        roots=[row for row in census_rows if row['parent_id'] is None and (row['category'],row['start_date'],row['end_date']) in expected]
        root_scopes={(row['category'],row['start_date'],row['end_date']) for row in roots}
        enumeration=bool(expected) and root_scopes==expected and all(row['source_complete'] and row['source_total'] is not None
          and row['source_id_count']==row['source_total'] for row in roots)
        # checked_at is the END of a multi-query evaluation. A source generation
        # can change during that evaluation, before checked_at. Compare its saved
        # per-scope witnesses too; a simple MAX(updated_at)<=checked_at is unsafe.
        saved_scopes={(row.get('category'),str(row.get('start_date')),str(row.get('end_date'))):row
          for row in proof_census.get('scopes',[]) if isinstance(row,dict)}
        same_source_scopes=set(saved_scopes)=={(row['category'],str(row['start_date']),str(row['end_date'])) for row in roots}
        for row in roots:
            saved=saved_scopes.get((row['category'],str(row['start_date']),str(row['end_date'])),{})
            if (any(saved.get(field)!=row[field] for field in ('generation','state','source_total'))
                or saved.get('source_unique_ids')!=row['source_id_count']
                or any(_time(saved.get(field))!=_time(row[field]) for field in ('last_checked_at','verified_at','reference_index_updated_at'))):
                same_source_scopes=False
        if not same_source_scopes:reasons.append('source_scope_witnesses_differ_from_evaluation')
        census_last=max((_time(row['updated_at']) for row in census_rows if _time(row['updated_at'])),default=None)
        source_unchanged=bool(evaluated and (not census_last or census_last<=evaluated))
        source_total=proof_census.get('source_reference_unique_total')
        if (not enumeration or not source_unchanged or reasons or proof_census.get('source_enumeration_complete') is not True
            or proof_census.get('monthly_scopes_expected')!=len(expected) or not isinstance(source_total,int) or isinstance(source_total,bool) or source_total<0
            or source_total<max((row['source_total'] or 0 for row in roots),default=0)
            or source_total>sum(row['source_total'] or 0 for row in roots)):source_total=None
        if source_total is None:reasons.append('source_reference_denominator_not_reusable')
        active_children=[]
        frontier=[row for row in roots if (row['source_total'] or 0)>30000]
        while frontier:
            parent=frontier.pop();children=[row for row in census_rows if row['parent_id']==parent['id']]
            active_children+=children;frontier.extend(row for row in children if (row['source_total'] or 0)>30000)
        census_stored_verified=enumeration and all(row['state']=='verified' and row['verified_at'] for row in roots+active_children)
        selected=[row for row in partitions if row['id'] in set(tail_ids)]
        pagination=bool(wanted) and {row['category'] for row in selected}==set(wanted) and all(_clean(row) for row in selected)
        pending_l1=sum(row['n'] for row in bulk_queue if row['kind']=='bulk_metadata_page' and row['state']!='completed')
        pending_tail=sum(row['n'] for row in tail_queue if row['state']!='completed')
        pending_global=sum(row['n'] for row in normalization)
        pending_scope=sum(row['n'] for row in normalization if row.get('applies_to_arxiv_scope',True))
        pending_source=sum(row['n'] for row in source_queue)
        days=campaign['config'].get('required_audit_days') or [str(campaign['target_start']),'2025-11-03',str(campaign['target_end'])]
        required_audits={(category,day) for category in wanted for day in days}
        observed_audits={(row['category'],str(row['sample_start'])) for row in audits
          if row['sample_start']==row['sample_end'] and row['state']=='verified' and row['checked_at'] and not row['error'] and row['evidence_count']
          and row['source_total'] is not None and row['source_total']==row['source_id_count'] and not row['missing_count']}
        strata_stored=required_audits<=observed_audits
        if level.get('passed') is not True:reasons.append('last_durable_arxiv_evaluation_not_passed')
        if not all(value is True for value in (raw.get('passed'),proof_census.get('verified_complete'),proof_strata.get('passed'))):
            reasons.append('durable_component_proofs_not_passed')
        if not enumeration or not census_stored_verified:reasons.append('stored_source_census_not_complete_and_verified')
        if not source_unchanged:reasons.append('source_reference_changed_after_evaluation')
        if not pagination:reasons.append('tail_pagination_not_complete')
        if not strata_stored:reasons.append('stored_stratified_checks_not_verified')
        if pending_l1 or pending_tail or pending_scope:reasons.append('metadata_or_parse_work_pending')
        if pending_source:reasons.append('source_reference_or_repair_work_pending')
        # A failed historical report can never become green by inspecting local
        # counters. Expensive global write witnesses are needed only to retain a
        # previously passed, otherwise matching proof.
        witnesses={};witness_checked=False
        if not reasons:
            witness_checked=True
            for field,sql,args in (
              ('candidate_last_seen',"SELECT max(last_seen_at) value FROM research_candidates WHERE kind='paper' AND starts_with(candidate_key,'arxiv:')",()),
              ('paper_last_normalized',"SELECT max(s.normalized_at) value FROM paper_index_state s JOIN research_candidates c ON c.id=s.candidate_id WHERE c.kind='paper' AND starts_with(c.candidate_key,'arxiv:')",()),
              ('source_partition_progress','''SELECT max(GREATEST(created_at,heartbeat,completed_at,last_response_date)) value
                 FROM historical_partitions WHERE campaign_id=%s''',(cid,)),
              ('tail_mapping_created','SELECT max(created_at) value FROM snapshot_oai_tails WHERE campaign_id=%s',(cid,)),
              ('audit_last_checked','SELECT max(checked_at) value FROM coverage_audits WHERE campaign_id=%s',(cid,)),
              ('snapshot_updated','SELECT max(updated_at) value FROM bulk_snapshot_assets WHERE id=%s',(sid,)),
              ('resolved_alias_changes','''SELECT max(value) value FROM (
                 SELECT max(created_at) value FROM candidate_aliases UNION ALL SELECT max(updated_at) FROM paper_work_aliases) changes''',())):
                result=query(field,sql,args,True);value=_time(result.get('value')) if result else None;witnesses[field]=value
                if value and value>evaluated:reasons.append(field+'_after_evaluation')
            if scan and _time(scan['last_heartbeat']) and _time(scan['last_heartbeat'])>evaluated:reasons.append('snapshot_scan_changed_after_evaluation')
        if errors:reasons.append('runtime_read_incomplete')

    fresh=not reasons;verified=bool(level.get('passed') is True and fresh)
    proof_time=evaluated.isoformat() if evaluated else None
    census={'monthly_scopes_expected':len(expected),'monthly_scopes_created':len(roots),
      'monthly_scopes_verified':sum(row['state']=='verified' for row in roots),'source_enumeration_complete':enumeration,
      'verified_complete':bool(verified and proof_census.get('verified_complete')),'source_total':source_total,
      'source_reference_unique_total':source_total,'observed_reference_id_entries_with_category_overlap':sum(row['source_id_count'] for row in roots),
      'state_counts':dict(Counter(row['state'] for row in roots)),
      'missing_count':sum(row['missing_count'] for row in roots),'pending_normalization_count':sum(row['pending_count'] for row in roots),
      'date_unverified_count':sum(row['date_count'] for row in roots),'scope_mismatch_count':sum(row['mismatch_count'] for row in roots),
      'source_reference_missing_count':sum(row['reference_missing_count'] for row in roots),
      'post_reference_update_count':sum(row['post_update_count'] for row in roots),
      'missing_reference_scopes':[{'category':c,'start_date':a,'end_date':b} for c,a,b in sorted(expected-root_scopes)],
      'last_source_check_at':max((row['last_checked_at'] for row in census_rows if row['last_checked_at']),default=None),
      'live_recomputed':False,'verification_basis':'Stored source progress only; exact identities and date proof are evaluated by the independent background validator.',
      'source_total_as_of':proof_time if source_total is not None else None,
      'denominator_basis':'Distinct official API source IDs from the matching unchanged durable full-window census report; never local candidate totals or sums across overlapping categories.'}
    grouped=defaultdict(list)
    for row in selected:grouped[(row['category'],row['scope_type'],row['set_spec'])].append(row)
    category_rows=[{'category':key[0],'scope_type':key[1],'set_spec':key[2],'total_partitions':len(rows),
      'completed_partitions':sum(_clean(row) for row in rows),'state_counts':dict(Counter(row['state'] for row in rows)),
      'records_seen':sum(row['records_seen'] for row in rows),'target_records':sum(row['target_records'] for row in rows),
      'parse_failures':sum(row['parse_failures'] for row in rows),'source_total':None,'complete_coverage_verifiable':False}
      for key,rows in sorted(grouped.items())]
    runtime_bulk={'configured':True,'snapshot_id':sid,'asset':{key:asset.get(key) for key in ('id','state','archive_bytes','archive_sha256','member_name','member_uncompressed_bytes','member_crc32','verified_at')} if asset else None,
      'scan':scan,'handoff_queue':bulk_queue,'pending_metadata_chunks':pending_l1,'tail_normalization_queue':tail_queue,
      'pending_tail_normalization_tasks':pending_tail,'global_pending_metadata_states':normalization,'pending_arxiv_scope_metadata_tasks':pending_scope,
      'pending_other_proven_source_metadata_tasks':pending_global-pending_scope,'pending_official_url_scope_receipts':official_scope_receipts,'pending_source_tasks':source_queue,
      'expected_partitions':len(wanted),'completed_partitions':sum(_clean(row) for row in selected),
      'passed':bool(fresh and proof_bulk.get('passed')),'passed_at_last_evaluation':proof_bulk.get('passed') is True,
      'proof_as_of':proof_time,'live_recomputed':False,'source_id_comparison_recomputed':False,
      'boundary':'Live source/task counters. Exact archive-to-L1 identity reconciliation remains in the durable background evaluation; global archive anomalies remain visible.'}
    note=('完整核验时间：'+proof_time+'；'+('证明仍有效，当前范围已验证。' if verified else '当前保持待核验；上次结果不代表此刻已通过。')) if proof_time else '尚无可用的持久化完整核验报告；当前未宣称完整覆盖。'
    return {'campaign_id':cid,'target_start':campaign['target_start'],'target_end':campaign['target_end'],'harvest_cutoff':campaign['harvest_cutoff'],
      'earliest_datestamp':campaign['earliest_datestamp'],'status':campaign['status'],'verified_complete':verified,
      'verification_mode':MODE,'live_recomputed':False,'report_id':report_row['id'] if report_row else None,
      'evaluated_at':proof_time,'last_verified_at':proof_time if integrity and level.get('passed') is True else None,'verification_note_zh':note,
      'durable_report':{'id':report_row['id'],'acceptance_scope':report_row['acceptance_scope'],'state':report_row['state'],
        'evaluated_at':proof_time,'arxiv_metadata_passed':level.get('passed') is True,'artifact_status':report_row['artifact_status']} if report_row else None,
      'freshness':{'fresh':fresh,'global_write_witnesses_checked':witness_checked,'reasons':list(dict.fromkeys(reasons)),
        'source_reference_last_changed_at':census_last,'write_witnesses':witnesses,'read_errors':errors,
        'write_witness_scope':'Canonical arxiv: paper keys across all dates, matching the census comparison universe; source and alias guards remain conservative.',
        'boundary':'Scoped arXiv paper write timestamps and pending source work can invalidate a prior pass. Other-source acceptance remains separate. No HTTP source-ID validation is performed.'},
      'pagination_complete':pagination,'source_collection_complete':bool(fresh and raw.get('passed')),
      'source_collection_complete_at_last_evaluation':raw.get('passed') is True,'official_snapshot_bootstrap':runtime_bulk,
      'acquisition_path':'official_snapshot_plus_oai_tail','complete_coverage_verifiable':source_total is not None,
      'total_partitions':len(selected),'completed_partitions':sum(_clean(row) for row in selected),
      'original_planned_partitions':sum(row['partition_kind']=='historical' for row in partitions),
      'prior_window_partitions_retained':sum(row['partition_kind']=='historical' for row in partitions)-len(selected),
      'effective_datestamp_from':min((row['start_datestamp'] for row in selected),default=campaign['target_start']),
      'scope_basis':'Live tail transport counts plus the last durable independent verification. A previous verified timestamp is not a new live pass; pending/stale results remain unverified.',
      'partitions_with_gaps':sum(row['parse_failures']>0 or row['state']=='completed_with_gaps' for row in selected),
      'source_total':source_total,'target_expected_total':source_total,'denominator_basis':census['denominator_basis'],'submission_census':census,
      'records_seen':sum(row['records_seen'] for row in selected),'pages':sum(row['pages'] for row in selected),
      'target_records_observed':sum(row['target_records'] for row in selected),'parse_failures':sum(row['parse_failures'] for row in selected),
      'deleted_records':sum(row['deleted_records'] for row in selected),'categories':category_rows,
      'remaining_datestamp_ranges':[{'category':row['category'],'start_datestamp':row['start_datestamp'],
        'end_datestamp':row['end_datestamp'],'state':row['state'],'partition_id':row['id']} for row in selected if not _clean(row)],
      'missing_target_months':[] if verified else months,'missing_target_months_basis':'Unverified submission-month coverage, not zero-paper months.',
      'audits':{'total':len(audits),'successful':sum(row['state']=='verified' for row in audits),
        'passed_all_category_strata':bool(verified and proof_strata.get('passed')),'stored_required_strata_present':strata_stored,'live_recomputed':False},
      'last_source_sync_at':max((row['last_response_date'] for row in partitions if row['last_response_date']),default=None),
      'date_semantics':'Partition intervals are record-update dates; target dates are original first submission or evidenced publication dates.'}

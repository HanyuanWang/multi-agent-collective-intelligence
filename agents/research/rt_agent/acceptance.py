"""Periodic, source-bounded acceptance with immutable report assets and DB outbox.

This evaluator never inserts missing papers or changes source collection states.
Known positives, all-paper metadata coverage, fulltext, semantic verification and
current runtime are deliberately independent acceptance levels.
"""
import calendar
import hashlib
import json
import os
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from .storage_paths import stored_path
from psycopg.types.json import Jsonb
from . import arxiv_monitor,history,store,submission_census

VERSION='coverage-acceptance-1'
DATE_VERIFIED={'verified_v1_history','verified_submission_history','verified_snapshot_v1_history'}


def _day(value):
    try:return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:return None


def _inventory_proof(value,start,end):
    """A registration flag, page count, or local row count is never an inventory."""
    value=value or {};count=value.get('source_denominator',value.get('source_total'))
    ids=value.get('source_ids',value.get('expected_ids'))
    lower=_day(value.get('target_start') or value.get('start'))
    upper=_day(value.get('target_end') or value.get('end'))
    evidence=value.get('source_evidence') or []
    return bool((value.get('verified_complete') or value.get('complete')) and value.get('pagination_complete')
       and isinstance(count,int) and not isinstance(count,bool) and count>=0 and isinstance(ids,list) and all(isinstance(i,(str,int)) and not isinstance(i,bool) for i in ids)
       and len(set(ids))==count and lower and upper and lower<=start and upper>=end
       and not value.get('missing_ids') and not value.get('parse_failures') and isinstance(evidence,list) and evidence
       and all(isinstance(e,dict) and e.get('source_url') and e.get('raw_sha256') for e in evidence))


def _categories(campaign):
    config=campaign['config']
    return list(dict.fromkeys(config.get('core',history.CORE)+config.get('cross',history.CROSS)+config.get('science',history.SCIENCE)))


def _raw_progress(campaign,categories):
    expected={(category,start,end) for category in categories
              for start,end in history.month_ranges(campaign['target_start'],campaign['harvest_cutoff'])}
    rows=store.rows("SELECT * FROM historical_partitions WHERE campaign_id=%s AND partition_kind='historical' AND metadata_prefix='arXivRaw'",(campaign['id'],))
    by_scope={(r['category'],r['start_datestamp'],r['end_datestamp']):r for r in rows}
    remaining=[];completed=0;parse_failures=0
    for category,start,end in sorted(expected):
        row=by_scope.get((category,start,end))
        clean=bool(row and row['state']=='completed' and row['pagination_complete'] and not row['parse_failures'])
        if clean:completed+=1
        else:remaining.append({'category':category,'start_datestamp':start,'end_datestamp':end,
             'partition_id':row['id'] if row else None,'state':row['state'] if row else 'not_planned',
             'cursor':row['cursor'] if row else None,'next_run_at':row['next_run_at'] if row else None,
             'error':row['error'] if row else None})
        if row:parse_failures+=row['parse_failures']
    return {'passed':bool(expected) and not remaining and not parse_failures,'expected_partitions':len(expected),
      'completed_partitions':completed,'parse_failures':parse_failures,'remaining_ranges':remaining,
      'metadata_prefix':'arXivRaw','source_total':None,
      'denominator_basis':'Source OAI totals may be absent; independent submission census supplies the reference population',
      'boundary':'Datestamp intervals are update windows; first submission is verified from explicit v1 histories separately.'}


def _strata(campaign,categories):
    days=campaign['config'].get('required_audit_days') or [str(campaign['target_start']),'2025-11-03',str(campaign['target_end'])]
    expected={(category,_day(day)) for category in categories for day in days}
    rows=store.rows('SELECT * FROM coverage_audits WHERE campaign_id=%s',(campaign['id'],))
    by_scope={(r['category'],r['sample_start']):r for r in rows if r['sample_start']==r['sample_end']}
    failed=[];verified=0
    for category,day in sorted(expected):
        row=by_scope.get((category,day))
        good=bool(row and row['state']=='verified' and row['checked_at'] and row['source_total'] is not None
           and len(set(row['source_ids']))==row['source_total'] and not row['missing_ids'] and not row['error'] and row['source_evidence']
           and row['source_evidence'][-1].get('coverage',{}).get('calendar_date_policy')==getattr(arxiv_monitor,'DATE_SCOPE_POLICY','utc-calendar-half-open-v2'))
        if good:verified+=1
        else:failed.append({'category':category,'day':day,'audit_id':row['id'] if row else None,
                'state':row['state'] if row else 'not_planned','source_total':row['source_total'] if row else None,
                'missing_ids':row['missing_ids'] if row else [],'error':row['error'] if row else None})
    return {'passed':bool(expected) and not failed,'expected_samples':len(expected),'verified_samples':verified,'remaining_samples':failed,
            'boundary':'Predeclared early/middle/late query strata; sample success never replaces whole-period source enumeration.'}


def _sources(campaign):
    rows=store.rows("SELECT * FROM source_registry WHERE config->>'owner_agent'='research-technology' AND config->>'priority' IN ('P0','P1') ORDER BY config->>'priority',id")
    capabilities=store.rows('SELECT * FROM source_capabilities ORDER BY id');by_id={r['id']:r for r in capabilities}
    sources=[]
    for row in rows:
        checks=store.one('SELECT count(*) n,max(checked_at) last_checked_at FROM source_checks WHERE source_id=%s',(row['id'],))
        cap=by_id.get(row['id'],{});coverage=cap.get('history_coverage') or row['config'].get('historical_coverage') or {}
        complete=_inventory_proof(coverage,campaign['target_start'],campaign['target_end'])
        sources.append({'id':row['id'],'name':row['config'].get('name'),'priority':row['config'].get('priority'),
             'source_url':row['config'].get('original_url'),'entry_check_count':checks['n'],'last_checked_at':checks['last_checked_at'],
             'last_success_at':row['last_success_at'],'last_failure':row['last_failure'],'states':row['states'],
             'historical_inventory_verified':complete,'inventory_proof':coverage,
             'blocker':None if complete and checks['n'] else 'historical_inventory_not_verified' if checks['n'] else 'source_not_actually_checked'})
    extensions=[]
    for row in capabilities:
        connected=bool(row['states'].get('metadata_searchable') and row['last_success_at'])
        connection_evidence={'capability_registry_success':connected}
        # GitHub was connected before the extension capability table existed.
        # Preserve that table's flags, but do not call proven API runs unconnected.
        if row['id']=='extension:github-api':
            actual=store.one("""SELECT count(*) n,max(r.finished_at) last_success_at FROM monitor_runs r
                JOIN monitor_subscriptions s ON s.id=r.monitor_id WHERE s.provider LIKE 'github%%'
                  AND r.status='completed' AND r.metadata_seen>0 AND r.finished_at IS NOT NULL""")
            connection_evidence['actual_github_api_runs']=actual
            connected=connected or actual['n']>0
        complete=connected and _inventory_proof(row['history_coverage'],campaign['target_start'],campaign['target_end'])
        extensions.append({'id':row['id'],'name':row['config'].get('name'),'source_url':row['config'].get('original_url'),
             'connected':connected,'last_success_at':row['last_success_at'],'last_failure':row['last_failure'],
             'states':row['states'],'authorization':row['config'].get('authorization'),
             'connection_evidence':connection_evidence,
             'historical_inventory_verified':complete,'history_coverage':row['history_coverage'],
             'blocker':None if complete else 'source_not_connected' if not connected else 'source_history_not_verified'})
    return {'passed':bool(sources) and all(not s['blocker'] for s in sources),'owned_p0_p1_sources':len(sources),
            'actually_checked_sources':sum(s['entry_check_count']>0 for s in sources),'sources':sources,
            'extensions_passed':bool(extensions) and all(not s['blocker'] for s in extensions),'extensions':extensions,
            'boundary':'Entry readability and API registration do not prove historical publications inventories. Missing denominators remain blockers.'}


def _proceedings_manifest_digest(cursor):
    from .monitor_store import digest
    return digest({'volumes':cursor['volumes'],'manifest':cursor.get('manifest',{})})


def _proceedings_volume_ledger(proof):
    counts={p.get('source_document_paper_count') for p in proof
            if type(p.get('source_document_paper_count')) is int and p['source_document_paper_count']>=0}
    intervals=[];invalid=False
    for page in proof:
        start=page.get('page_start',0);size=page.get('upstream_records_in_page',0)
        if type(start) is not int or type(size) is not int or start<0 or size<0:invalid=True;continue
        intervals.append((start,start+size))
    offset=0
    for start,end in sorted(intervals):
        if start>offset:break
        offset=max(offset,end)
    # All slices must come from the same frozen source document, including an
    # explicit zero-record document. Different versions cannot fill each other.
    hashes={p.get('raw_sha256') for p in proof}
    good=bool(proof and not invalid and len(counts)==1 and len(hashes)==1
              and all(type(p.get('source_document_paper_count')) is int for p in proof)
              and offset==next(iter(counts))
              and all(p.get('raw_sha256') and p.get('raw_path') for p in proof))
    return good,{'reason':'missing_or_incomplete_raw_page_ledger',
                 'source_document_counts':sorted(counts),'covered_offset':offset}


def _proceedings_same_dates(left,right):
    return bool(_day(left.get('target_start')) and _day(left.get('target_end'))
                and left.get('target_start')==right.get('target_start')
                and left.get('target_end')==right.get('target_end'))


def _proceedings_pmlr_key(url):
    import re
    from urllib.parse import urlsplit
    part=urlsplit(url)
    if (part.scheme=='https' and part.netloc=='proceedings.mlr.press'
        and not part.query and not part.fragment and re.fullmatch(r'/v[0-9]+/?',part.path)):
        return part.path.rstrip('/')
    return None


def _proceedings():
    # Read one coherent, narrow snapshot. The former per-harvest SELECT * loaded
    # every unmatched record and repeated two round trips for hundreds of tasks.
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        harvests=conn.execute('''SELECT h.*,q.cursor,q.payload,q.identity_key,
             q.state AS queue_state,q.error AS queue_error FROM proceedings_harvests h
             JOIN pipeline_queue q ON q.id=h.id ORDER BY h.created_at''').fetchall()
        ids=[h['id'] for h in harvests]
        pages=conn.execute('SELECT id,harvest_id,coverage,unparsed FROM proceedings_pages WHERE harvest_id=ANY(%s)',(ids,)).fetchall() if ids else []
        pending={p['id']:p['n'] for p in conn.execute('''SELECT payload->>'job_id' id,count(*) n FROM pipeline_queue
            WHERE role='normalization' AND payload->>'job_id'=ANY(%s)
            AND state NOT IN ('completed','recovered') GROUP BY 1''',(ids,)).fetchall()} if ids else {}
    by_harvest={};base={}
    for page in pages:by_harvest.setdefault(page['harvest_id'],[]).append(page)
    for row in harvests:
        grouped={};failures=0;original=by_harvest.get(row['id'],[])
        for page in original:
            grouped.setdefault(page['coverage'].get('volume_url'),[]).append(page['coverage'])
            failures+=page['unparsed']
        base[row['id']]={'proofs':grouped,'parse_failures':failures,'pages':original}
    items=[]
    for row in harvests:
        volumes=row['cursor'].get('volumes') or [];position=int(row['cursor'].get('volume_index',0))
        info=base[row['id']];gaps=[];original_gaps=[];receipts=[]
        for volume in volumes:
            url=volume['url'];good,gap=_proceedings_volume_ledger(info['proofs'].get(url,[]))
            if good:continue
            gap={'volume_url':url,**gap};original_gaps.append(gap);replacement=None
            for other in harvests:
                if other['id']==row['id'] or other['provider']!=row['provider']:continue
                other_info=base[other['id']];other_volumes=other['cursor'].get('volumes') or []
                if (other['queue_state']!='completed' or int(other['cursor'].get('volume_index',0))!=len(other_volumes)
                    or other_info['parse_failures'] or pending.get(other['id'],0)
                    or not _proceedings_same_dates(row['scope'],other['scope'])):continue
                payload=other['payload'];repair=payload.get('repair_of_harvest')
                if repair:
                    from .monitor_store import digest
                    bound=_proceedings_manifest_digest(row['cursor'])
                    qualifies=(repair==row['id'] and payload.get('repair_manifest_sha256')==bound
                      and payload.get('repair_volume_url')==url and other['scope'].get('volume_url')==url
                      and other['identity_key']=='proceedings-ledger-repair:'+digest([row['id'],bound,url])
                      and {str(y) for y in other['scope'].get('years',[])}=={str(y) for y in row['scope'].get('years',[])}
                      and len(other_volumes)==1 and other_volumes[0]['url']==url)
                    proof=other_info['proofs'].get(url,[])
                    basis='native_repair_bound_to_original_frozen_manifest'
                else:
                    # An old single-volume wrapper without any ledger may use
                    # the same publisher URL from a completed broader manifest.
                    # This never fills holes in a multi-volume parent manifest.
                    key=_proceedings_pmlr_key(url) if row['provider']=='pmlr' else None
                    matches=[v['url'] for v in other_volumes if key and _proceedings_pmlr_key(v['url'])==key]
                    qualifies=(len(volumes)==1 and not info['pages'] and len(matches)==1
                      and {str(y) for y in row['scope'].get('years',[])}<={str(y) for y in other['scope'].get('years',[])})
                    proof=other_info['proofs'].get(matches[0],[]) if matches else []
                    basis='same_official_volume_and_date_scope_in_broader_manifest'
                if qualifies and _proceedings_volume_ledger(proof)[0]:
                    replacement={'volume_url':url,'evidence_harvest_id':other['id'],'basis':basis,
                      'source_document_paper_count':proof[0]['source_document_paper_count'],
                      'source_raw_sha256':proof[0]['raw_sha256'],
                      'source_urls':sorted({p.get('endpoint') for p in proof if p.get('endpoint')}),
                      'page_ids':[p['id'] for p in other_info['pages'] if p['coverage'] in proof]}
                    break
            if replacement:receipts.append(replacement)
            else:gaps.append(gap)
        parse_failures=info['parse_failures'];waiting=pending.get(row['id'],0)
        complete=bool(volumes) and position==len(volumes) and row['queue_state']=='completed' and not parse_failures and not gaps and not waiting
        broader=any(other['id']!=row['id'] and other['provider']==row['provider']
          and not other['payload'].get('repair_of_harvest')
          and _proceedings_same_dates(row['scope'],other['scope'])
          and len(other['cursor'].get('volumes') or [])>len(volumes)
          and {v['url'].rstrip('/') for v in volumes}<={v['url'].rstrip('/') for v in other['cursor'].get('volumes',[])}
          and {str(y) for y in row['scope'].get('years',[])}<={str(y) for y in other['scope'].get('years',[])}
          for other in harvests) if len(volumes)==1 else False
        eligible=not bool(row['payload'].get('repair_of_harvest')) and not broader
        items.append({'harvest_id':row['id'],'provider':row['provider'],'scope':row['scope'],'state':row['queue_state'],
          'manifest_volumes':len(volumes),'completed_volumes':position,'remaining_volumes':[v['url'] for v in volumes[position:]],
          'page_ledger_gaps':gaps,'original_page_ledger_gaps':original_gaps,'equivalent_native_receipts':receipts,
          'parse_failures':parse_failures,'pending_normalization_pages':waiting,
          'bounded_manifest_verified':complete,'eligible_provider_manifest':eligible,'whole_provider_history_verified':False,
          'last_success_at':row['last_synced_at'],'error':row['queue_error']})
    missing=[provider for provider in ('pmlr','acl_anthology') if not any(i['provider']==provider for i in items)]
    return {'passed':not missing and all(any(i['provider']==provider and i['bounded_manifest_verified'] and i['eligible_provider_manifest'] for i in items) for provider in ('pmlr','acl_anthology')),
            'missing_providers':missing,'inventories':items,
            'boundary':'Only frozen declared volume/XML manifests can pass. Repairs must bind the original manifest and source URL; their individual success is not a replacement provider denominator. All original ledger gaps remain visible. Even a completed manifest is not proof of all papers from the provider.'}


def _known_samples(campaign,assertions=None):
    if assertions is None:
        path=store.ROOT/'config/research_organizations.json'
        organizations=json.loads(path.read_text('utf-8-sig')).get('organizations',[]) if path.is_file() else []
    else:organizations=assertions
    results=[]
    from . import research_search
    for org in organizations:
        if not org.get('enabled',True):continue
        aliases=[claim['name'] for claim in org.get('aliases',[])]
        query='GIM AI' if 'GIM AI' in aliases else org['name']
        entity=store.one("SELECT * FROM research_entities WHERE identity_key=%s AND entity_type='organization'",(org['id'],))
        retrieval=research_search.search(query,limit=200) if entity else {'items':[]}
        retrieved={item['id'] for item in retrieval['items']}
        for expected in org.get('outputs',[]):
            paper=expected['kind']=='paper'
            candidate=store.one('''SELECT c.*,s.first_submitted_at,s.submission_date_status,s.submission_date_evidence,
                s.date_lower_bound,s.date_upper_bound FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id
                WHERE c.candidate_key=%s''' if paper else '''SELECT c.*,s.first_submitted_at,s.submission_date_status,s.submission_date_evidence,
                s.date_lower_bound,s.date_upper_bound FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id
                WHERE rtrim(c.canonical_url,'/')=rtrim(%s,'/') ORDER BY c.first_seen_at LIMIT 1''',
                ('arxiv:'+expected['arxiv_id'] if paper else expected['source_url'],))
            proofs=store.rows('''SELECT relation_type,status,evidence,version_id FROM research_entity_evidence
                WHERE candidate_id=%s AND entity_id=%s AND relation_type IN ('official_research_listing','official_inventory','paper_affiliation')
                AND status NOT IN ('rejected','disputed','invalidated')''',(candidate['id'],entity['id'])) if candidate and entity else []
            evidenced=any(p['evidence'].get('source_url') and p['evidence'].get('quote') and
                         (p['evidence'].get('raw_sha256') or p['evidence'].get('source_version')) for p in proofs)
            date_verified=bool(candidate and candidate['submission_date_status'] in DATE_VERIFIED and candidate['submission_date_evidence'].get('source_url') and candidate['first_submitted_at'] and
                         campaign['target_start']<=candidate['first_submitted_at']<=campaign['target_end']) if paper else False
            if candidate and not paper:
                meta=candidate['metadata'];lower=candidate['date_lower_bound'];upper=candidate['date_upper_bound']
                if not lower and meta.get('publication_date_precision')=='month' and len(str(meta.get('publication_date','')))==7:
                    value=str(meta['publication_date']);lower=_day(value+'-01')
                    upper=lower.replace(day=calendar.monthrange(lower.year,lower.month)[1]) if lower else None
                date_verified=bool(lower and upper and campaign['target_start']<=lower<=upper<=campaign['target_end'] and meta.get('publication_date_evidence'))
            results.append({'organization_id':org['id'],'query':query,'expected':expected,'candidate_id':candidate['id'] if candidate else None,
                'metadata_found':bool(candidate),'retrieval_verified':bool(candidate and candidate['id'] in retrieved),
                'official_relation_evidence':proofs,'relation_evidenced':evidenced,'date_verified_in_target':date_verified,
                'passed':bool(candidate and candidate['id'] in retrieved and evidenced and date_verified)})
    return {'passed':bool(results) and all(r['passed'] for r in results),'expected_known_positives':len(results),
            'verified_known_positives':sum(r['passed'] for r in results),'samples':results,
            'boundary':'Known organization examples and preview retrieval checks only; their count is never a global research denominator or all-company completeness claim.'}


def _content_levels(campaign):
    counts=store.one('''SELECT count(DISTINCT c.id) FILTER(WHERE v.document->>'content_status'='fulltext_acquired') fulltext,
       count(DISTINCT c.id) FILTER(WHERE v.document->>'content_status'='fulltext_acquired' AND
         v.extraction->>'analysis_status' IN ('complete','completed','deep_analysis_complete','technical_analysis_complete')
         AND v.extraction->'coverage'->>'deep_analysis_complete'='true' AND COALESCE(v.document->'coverage'->>'truncated','false')<>'true') deep,
       count(DISTINCT c.id) FILTER(WHERE EXISTS(SELECT 1 FROM paper_code_links l WHERE l.paper_key=c.candidate_key AND l.status IN ('official_implementation','third_party_reproduction'))) code_linked
       FROM research_candidates c JOIN paper_index_state s ON s.candidate_id=c.id
       LEFT JOIN research_artifacts a ON a.id=c.artifact_id LEFT JOIN artifact_versions v ON v.id=a.current_version
       WHERE c.kind='paper' AND s.index_date BETWEEN %s AND %s''',(campaign['target_start'],campaign['target_end']))
    queue=store.rows("SELECT state,count(*) n FROM pipeline_queue WHERE role='fulltext' GROUP BY state")
    pending=sum(r['n'] for r in queue if r['state'] not in ('completed','completed_with_gaps'))
    all_complete=sum(r['n'] for r in queue if r['state']=='completed')
    return {'fulltext':{'passed':bool(counts['fulltext'] and all_complete and not pending),'acquired_target_papers':counts['fulltext'],
                'pending_work_items':pending,'queue_states':queue,'boundary':'Acquired text and raw assets, not completed semantic analysis.'},
      'technical_analysis':{'passed':bool(counts['deep'] and counts['deep']==counts['fulltext'] and not pending),
                'completed_target_papers':counts['deep'],'boundary':'Extractive excerpts, numeric candidates and README text do not meet the deep-analysis completion flag.'},
      'research_links':{'passed':False,'verified_target_code_links':counts['code_linked'],
                'blocker':'Code/model/dataset/benchmark and company identity coverage has no complete audited reference inventory',
                'boundary':'No title/name/star similarity inference or independent reproduction claim.'}}


def evaluate(campaign_id,acceptance_scope='configured_metadata_sources',sample_assertions=None):
    campaign=store.one('SELECT * FROM historical_campaigns WHERE id=%s',(campaign_id,))
    if not campaign:raise ValueError('Existing historical campaign required')
    if acceptance_scope not in ('configured_metadata_sources','arxiv_configured_categories'):
        raise ValueError('An explicit supported acceptance scope is required')
    categories=_categories(campaign);raw=_raw_progress(campaign,categories);census=submission_census.coverage_summary(campaign_id)
    from .snapshot_tail import progress as snapshot_progress
    bulk=snapshot_progress(campaign)
    if bulk['configured']:
        full_raw=raw
        raw={**raw,'passed':bool(raw['passed'] or bulk['passed']),
             'acquisition_path':'official_snapshot_plus_oai_tail' if bulk['passed'] else 'collecting_snapshot_and_tail',
             'official_snapshot_bootstrap':bulk,'full_oai_fallback':full_raw}
        if bulk['passed'] or not full_raw['passed']:
            raw.update(expected_partitions=bulk['expected_partitions'],completed_partitions=bulk['completed_partitions'],
                remaining_ranges=bulk['remaining_ranges'],parse_failures=bulk['parse_failures'])
    strata=_strata(campaign,categories);sources=_sources(campaign);proceedings=_proceedings();samples=_known_samples(campaign,sample_assertions)
    arxiv=bool(raw['passed'] and census['verified_complete'] and strata['passed'])
    metadata=bool(arxiv and sources['passed'] and sources['extensions_passed'] and proceedings['passed'] and samples['passed'])
    levels={'arxiv_metadata':{'passed':arxiv,'raw_oai':raw,'submission_census':census,'stratified_checks':strata},
       'configured_metadata_sources':{'passed':metadata,'whitelist_and_extensions':sources,'proceedings_manifests':proceedings,
          'known_organization_positives':samples}}
    levels.update(_content_levels(campaign))
    blockers=[]
    if not raw['passed']:blockers.append({'code':'raw_oai_pagination_incomplete','remaining':len(raw['remaining_ranges']),
        'parse_failures':raw['parse_failures'],'acquisition_path':raw.get('acquisition_path','full_oai_pagination'),
        'snapshot_scan_state':(bulk.get('scan') or {}).get('state'),
        'pending_snapshot_metadata_chunks':bulk.get('pending_metadata_chunks'),
        'pending_tail_normalization_tasks':bulk.get('pending_tail_normalization_tasks')})
    if not census['verified_complete']:blockers.append({'code':'submission_reference_unverified','monthly_scopes':census['monthly_scopes_expected'],
             'verified_scopes':census['monthly_scopes_verified'],'source_total':census['source_total'],
             'missing_ids':census['missing_count'],'date_unverified':census['date_unverified_count'],'scope_mismatches':census['scope_mismatch_count']})
    if not census['verified_complete']:
        blockers[-1].update(source_reference_missing=census.get('source_reference_missing_count',0),
                            post_reference_updates=census.get('post_reference_update_count',0),
                            stale_verified_scopes=len(census.get('stale_verified_scopes',[])))
    if not strata['passed']:blockers.append({'code':'stratified_checks_incomplete','remaining':len(strata['remaining_samples'])})
    if not sources['passed']:blockers.append({'code':'whitelist_history_unverified','source_ids':[s['id'] for s in sources['sources'] if s['blocker']]})
    if not sources['extensions_passed']:blockers.append({'code':'extension_sources_unverified','sources':[{'id':s['id'],'reason':s['blocker']} for s in sources['extensions'] if s['blocker']]})
    if not proceedings['passed']:blockers.append({'code':'proceedings_frozen_manifests_unverified','missing_providers':proceedings['missing_providers']})
    if not samples['passed']:blockers.append({'code':'known_organization_samples_incomplete','missing_or_unverified':[s.get('candidate_id') or s['expected'].get('arxiv_id') or s['expected']['source_url'] for s in samples['samples'] if not s['passed']]})
    passed=arxiv if acceptance_scope=='arxiv_configured_categories' else metadata
    for blocker in blockers:
        blocker['applies_to']='arxiv_and_configured_metadata' if blocker['code'] in ('raw_oai_pagination_incomplete','submission_reference_unverified','stratified_checks_incomplete') else 'configured_metadata_sources'
        blocker['blocking_for_selected_scope']=acceptance_scope=='configured_metadata_sources' or blocker['applies_to']=='arxiv_and_configured_metadata'
    definite=bool(raw['parse_failures'] or census['scope_mismatch_count'] or census.get('source_reference_missing_count') or (acceptance_scope=='configured_metadata_sources' and any(s['blocker']=='source_not_connected' for s in sources['extensions'])))
    state='verified' if passed else 'failed_gaps' if definite else 'collecting'
    return {'schema_version':VERSION,'checked_at':store.timestamp(),'campaign_id':campaign_id,'state':state,'passed':passed,
       'acceptance_scope':acceptance_scope,'target_start':campaign['target_start'],'target_end':campaign['target_end'],
       'categories':categories,'levels':levels,'blockers':blockers,
       'requested_product_fully_verified':bool(metadata and all(levels[key]['passed'] for key in ('fulltext','technical_analysis','research_links'))),
       'boundary':'A verified state applies only to acceptance_scope. Technical analysis and all-company/all-provider completeness cannot be inferred from metadata counts or known-positive examples.'}


def _write_asset(row):
    target=stored_path(row['artifact_path']).resolve();directory=(store.ROOT/'data/acceptance').resolve()
    if not target.is_relative_to(directory):raise ValueError('Acceptance artifact must stay in the project evidence directory')
    data=json.dumps(row['report'],ensure_ascii=False,sort_keys=True,indent=2).encode('utf-8')
    if hashlib.sha256(data).hexdigest()!=row['report_sha256']:raise ValueError('Immutable report payload hash mismatch')
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest()!=row['report_sha256']:raise ValueError('Existing acceptance artifact differs; preserved for investigation')
    else:
        # Finish and fsync a unique temporary asset before atomically exposing
        # the report name. A crash leaves the DB outbox pending, never a partial
        # supposedly valid report. Hard-link installation cannot replace data.
        pending=target.with_name('.writing-'+store.identifier())
        with pending.open('xb') as output:
            output.write(data);output.flush();os.fsync(output.fileno())
        try:os.link(pending,target)
        except FileExistsError:
            if hashlib.sha256(target.read_bytes()).hexdigest()!=row['report_sha256']:raise ValueError('Concurrent report conflict; all assets preserved')
    store.one("UPDATE coverage_acceptance_reports SET artifact_status='written',artifact_written_at=now() WHERE id=%s RETURNING id",(row['id'],))


def flush_pending(strict=True,campaign_id=None):
    failures=[]
    for row in store.rows("SELECT * FROM coverage_acceptance_reports WHERE artifact_status='pending' AND (%s::text IS NULL OR campaign_id=%s) ORDER BY created_at LIMIT 10",(campaign_id,campaign_id)):
        try:_write_asset(row)
        except Exception as exc:
            failures.append({'report_id':row['id'],'artifact_path':row['artifact_path'],'code':type(exc).__name__,'message':str(exc)[:400]})
            if strict:raise
    return failures


def process(task):
    payload=task['payload'];invalidation=submission_census.invalidate_changed(payload['campaign_id'])
    outbox_failures=flush_pending(strict=False,campaign_id=payload['campaign_id'])
    report=evaluate(payload['campaign_id'],payload.get('acceptance_scope','configured_metadata_sources'),payload.get('sample_assertions'))
    report['prior_report_artifact_gaps']=outbox_failures
    report['invalidated_census_proofs']=invalidation
    report=json.loads(json.dumps(report,ensure_ascii=False,default=str));rid=store.identifier()
    target=store.ROOT/'data/acceptance'/('coverage-acceptance-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+rid+'.json')
    raw=json.dumps(report,ensure_ascii=False,sort_keys=True,indent=2).encode('utf-8')
    row=store.one('''INSERT INTO coverage_acceptance_reports(id,campaign_id,task_id,acceptance_scope,state,report,report_sha256,artifact_path)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (rid,payload['campaign_id'],task['id'],report['acceptance_scope'],report['state'],Jsonb(report),hashlib.sha256(raw).hexdigest(),str(target)))
    _write_asset(row)
    history.task_update(task,'queued',{'last_report_id':rid,'last_report_state':report['state'],'last_success_at':store.timestamp()},
                        delay=max(60,int(payload.get('interval_seconds',300))))
    history.event(task['id'],'linking','coverage_acceptance_reported',report['state'],
       {'report_id':rid,'report_path':str(target),'scope':report['acceptance_scope'],'passed':report['passed'],'blockers':report['blockers']})
    return report


def summary(campaign_id=None):
    row=store.one('''SELECT * FROM coverage_acceptance_reports WHERE (%s::text IS NULL OR campaign_id=%s)
                     ORDER BY created_at DESC LIMIT 1''',(campaign_id,campaign_id))
    if not row:return {'state':'collecting','passed':False,'report':None,'reason':'No automatic acceptance report has been generated yet','data_as_of':store.timestamp()}
    return {'id':row['id'],'state':row['state'],'created_at':row['created_at'],'report_sha256':row['report_sha256'],
            'artifact_path':row['artifact_path'],'artifact_status':row['artifact_status'],'report':row['report'],'data_as_of':store.timestamp()}

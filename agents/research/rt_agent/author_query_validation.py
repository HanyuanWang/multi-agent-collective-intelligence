# Verify exact official author-name queries, never person identities.
import hashlib
from pathlib import Path
from .storage_paths import stored_path
from urllib.parse import parse_qs,urlsplit
from . import acquisition,arxiv_monitor,monitor_store as ms


def validate(inventory,task,pages,children,rows):
    scope=inventory['scope'];query=arxiv_monitor.build_query(scope)
    by_key={r['candidate_key']:r for r in rows};expected={};source_ids=[];evidence=[];gaps=[];offset=0
    total=inventory['source_total'];child_map={}
    for child in children:
        coverage=child['payload'].get('coverage') or {}
        child_map.setdefault(coverage.get('raw_sha256'),[]).append(child)
    ordered=sorted(pages,key=lambda p:p['coverage'].get('page_start',-1))
    for page in ordered:
        path=stored_path(page['raw_path']);cov=page['coverage'];url=urlsplit(page['source_url']);params=parse_qs(url.query)
        if not acquisition.allowed_raw_path(path):raise ValueError('Source body is outside explicitly configured raw roots')
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=page['raw_sha256']:raise ValueError('Original source page SHA mismatch')
        parsed=arxiv_monitor.parse_feed(raw,source_url=page['source_url'],is_rss=False,matching_scope=scope)
        ids=[c['metadata']['canonical_arxiv_id'] for c in parsed['candidates']]
        checks={'official_endpoint':url.scheme=='https' and url.hostname=='export.arxiv.org' and url.path=='/api/query',
          'exact_query_in_primary_URL':params.get('search_query')==[query],
          'ordered_submitted_dates':params.get('sortBy')==['submittedDate'] and params.get('sortOrder')==['ascending'],
          'contiguous_primary_offset':params.get('start')==[str(offset)] and cov.get('page_start')==offset,
          'upstream_denominator_matches':str(parsed['feed'].get('opensearch_totalresults'))==str(total)==str(page['source_total']),
          'all_raw_entries_parse':not parsed['unparsed_entries'] and not page['parse_failures'],
          'exact_ledger_IDs_match':sorted(page['source_ids'])==sorted(ids)}
        if not all(checks.values()):gaps.append({'page_id':page['id'],'failed_checks':[k for k,v in checks.items() if not v]})
        offset+=parsed['raw_entry_count'];source_ids.extend(ids)
        source_children=child_map.get(page['raw_sha256'],[])
        if ids and (len(source_children)!=1 or source_children[0]['state']!='completed'):
            gaps.append({'page_id':page['id'],'reason':'metadata_handoff_not_uniquely_completed'})
        if ids and len(source_children)==1:
            original=sorted((c['metadata'].get('arxiv_id'),c['url']) for c in parsed['candidates'])
            handed=sorted((c['metadata'].get('arxiv_id'),c['url']) for c in source_children[0]['payload'].get('candidates',[]))
            if handed!=original:gaps.append({'page_id':page['id'],'reason':'normalization_payload_differs_from_primary_entries'})
        for candidate in parsed['candidates']:
            key=ms.identity(candidate)[0];expected[key]=candidate;row=by_key.get(key)
            if not row:gaps.append({'candidate_key':key,'reason':'candidate_missing'});continue
            primary_day=candidate['metadata']['first_submitted_at'][:10]
            primary_in_target=str(inventory['target_start'])<=primary_day<=str(inventory['target_end'])
            normalized_day=str(row['first_submitted_at'])[:10] if row['first_submitted_at'] else None
            if row['normalization_status']!='normalized' or row['kind']!='paper' or not primary_in_target or normalized_day!=primary_day or row['target_membership']!='in_target':
                gaps.append({'candidate_key':key,'reason':'candidate_date_or_normalization_not_verified','observed':row,'primary_first_submission_day':primary_day})
        evidence.append({'source_page_id':page['id'],'source_url':page['source_url'],'raw_sha256':page['raw_sha256'],
          'raw_path':page['raw_path'],'checked_at':cov['checked_at'],'source_total':page['source_total'],'primary_entry_count':parsed['raw_entry_count']})
    guards={'source_task_completed':task['state']=='completed','official_source_pages_present':bool(pages),
      'source_enumeration_complete':inventory['pagination_complete'] and inventory['parse_failures']==0,
      'source_denominator_is_nonnegative_integer':isinstance(total,int) and not isinstance(total,bool) and total>=0,
      'all_primary_offsets_and_unique_ids_match_denominator':offset==len(set(source_ids))==total,
      'inventory_IDs_exactly_match_primary_pages':sorted(inventory['source_ids'])==sorted(set(source_ids)),
      'all_source_candidates_and_normalization_verified':not gaps and len(expected)==len(rows),
      'all_normalization_tasks_completed':all(c['state']=='completed' for c in children)}
    ready=all(guards.values())
    coverage={'verified_complete':ready,'pagination_complete':inventory['pagination_complete'],
      'source_scope':'Exact official arXiv author-name query with frozen first-submission date bounds',
      'query':query,'query_scope':scope,'target_start':str(inventory['target_start']),'target_end':str(inventory['target_end']),
      'source_total':total,'source_ids':sorted(set(source_ids)),'source_evidence':evidence,
      'author_identity_verified':False,'all_person_works_verified':False,'all_organization_works_verified':False,
      'query_matches_are_not_identity_confirmation':True,'source_denominator_not_a_local_database_count':True,
      'not_a_fulltext_or_reproduction_proof':True,'frozen_source_observation_not_continuous_completeness':True}
    return {'ready':ready,'guards':guards,'gaps':gaps,'exact_query_coverage':coverage}

"""Fresh all-scope source-page and two-way index verification, read-only.

The denominator comes only from reparsed official API pages, never local rows.
All source/state observations share one REPEATABLE READ READ ONLY snapshot.
"""
from datetime import datetime,timezone
from collections import defaultdict
import hashlib,json,logging,os,sys,time,uuid
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import acquisition,arxiv_monitor,history,store,submission_census as census
from rt_agent.paper_dedup import normalize_arxiv
from defusedxml import ElementTree as SafeET


def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()


def verify():
    started=time.perf_counter();report={'started_at':store.timestamp(),'read_only':True,'production_mutations':0,
      'all_ai_worldwide_coverage_verified':False,'configured_arxiv_metadata_verified':False}
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='45s'");conn.execute("SET LOCAL work_mem='32MB'")
        report['snapshot']=conn.execute("SELECT transaction_timestamp() observed_at,pg_current_snapshot()::text snapshot,current_setting('transaction_read_only') read_only").fetchone()
        campaign=conn.execute("SELECT * FROM historical_campaigns WHERE target_start='2024-11-03' AND target_end='2026-11-02' ORDER BY created_at DESC LIMIT 1").fetchone()
        rows=conn.execute('SELECT * FROM submission_census_scopes WHERE campaign_id=%s AND parent_id IS NULL ORDER BY category,start_date',(campaign['id'],)).fetchall()
        pages=conn.execute('''SELECT p.* FROM submission_census_pages p JOIN submission_census_scopes s
          ON s.id=p.scope_id AND s.generation=p.generation WHERE s.campaign_id=%s
          AND s.parent_id IS NULL ORDER BY p.scope_id,COALESCE((p.request_cursor->>'start')::int,0),p.created_at''',(campaign['id'],)).fetchall()
        categories=sorted(set(campaign['config']['core']+campaign['config']['cross']+campaign['config']['science']))
        required={(category,start,end) for category in categories for start,end in history.month_ranges(campaign['target_start'],campaign['target_end'])}
        grouped=defaultdict(list)
        for page in pages:grouped[page['scope_id']].append(page)
        source_ids=set();page_results=[];source_scopes=[]
        for ordinal,row in enumerate(rows,1):
            scope={'provider':'arxiv_api','categories':[row['category']],'start_date':str(row['start_date']),
              'end_date':str(row['end_date']),'sort_by':'submittedDate','sort_order':'ascending'}
            expected_query=arxiv_monitor.build_query(scope);observed=set();page_ok=True;offset=0;terminal=False
            for page in grouped[row['id']]:
                path=Path(page['raw_path']).resolve()
                allowed=path.is_relative_to((ROOT/'data').resolve()) or acquisition.allowed_raw_path(path)
                item={'page_id':page['id'],'scope_id':row['id'],'raw_sha256':page['raw_sha256'],'raw_path':str(path),
                  'source_url':page['source_url'],'generation':page['generation'],'request_cursor':page['request_cursor'],
                  'next_cursor':page['next_cursor'],'source_total':page['source_total'],'exhausted':page['exhausted']}
                checks={'approved_existing_raw_file':allowed and path.is_file(),
                  'current_calendar_policy':page['coverage'].get('calendar_date_policy')==arxiv_monitor.DATE_SCOPE_POLICY,
                  'official_query_exact':urlsplit(page['source_url']).hostname=='export.arxiv.org' and parse_qs(urlsplit(page['source_url']).query).get('search_query')==[expected_query],
                  'source_total_matches_scope':page['source_total']==row['source_total'],
                  'cursor_chain_contiguous':int(page['request_cursor'].get('start',0))==offset and not terminal,
                  'no_persisted_parse_gaps':not page['unparsed']}
                if checks['approved_existing_raw_file']:
                    raw=path.read_bytes();checks['raw_sha256_matches']=hashlib.sha256(raw).hexdigest()==page['raw_sha256']
                    if checks['raw_sha256_matches']:
                        # This verification reparses identifiers, original
                        # published dates and source totals for EVERY entry.
                        # It need not reconstruct abstracts/author dictionaries
                        # a second time through the full discovery parser.
                        feed=SafeET.fromstring(raw);ns='{http://www.w3.org/2005/Atom}'
                        ids=[];invalid=[];outside=[]
                        for entry in feed.findall(ns+'entry'):
                            identifier=normalize_arxiv(entry.findtext(ns+'id'))
                            try:
                                stamp=datetime.fromisoformat(entry.findtext(ns+'published').replace('Z','+00:00'))
                                if stamp.tzinfo is None:raise ValueError('Original published timezone missing')
                                source_day=stamp.astimezone(timezone.utc).date()
                            except (AttributeError,TypeError,ValueError):source_day=None
                            if identifier is None or source_day is None:invalid.append(entry.findtext(ns+'id'))
                            if identifier is not None:ids.append(identifier)
                            if source_day is not None and not row['start_date']<=source_day<=row['end_date']:outside.append(identifier)
                        total_text=feed.findtext('{http://a9.com/-/spec/opensearch/1.1/}totalResults')
                        checks.update(raw_ids_exact=ids==page['source_ids'],raw_parse_complete=not invalid,
                          raw_published_dates_in_scope=not outside,raw_total_matches=int(total_text or -1)==row['source_total'])
                        observed.update(ids)
                offset=int(page['next_cursor'].get('start',-1));terminal=bool(page['exhausted'])
                item['checks']=checks;item['passed']=all(checks.values());page_ok=page_ok and item['passed'];page_results.append(item)
            source_ids.update(observed)
            passed=bool(grouped[row['id']] and page_ok and terminal and row['source_complete'] and row['state']=='verified'
              and row['verified_at'] and len(observed)==row['source_total'] and observed==set(row['source_ids']))
            source_scopes.append({'id':row['id'],'category':row['category'],'start_date':str(row['start_date']),
              'end_date':str(row['end_date']),'generation':row['generation'],'stored_state':row['state'],
              'source_unique_ids':len(observed),'source_total':row['source_total'],'source_ids_sha256':digest(sorted(observed)),
              'source_page_chain_verified':passed})
            if ordinal%25==0:print(json.dumps({'stage':'primary_source_pages','scopes_reparsed':ordinal,'scopes_total':len(rows)}),flush=True)
        print(json.dumps({'stage':'fresh_all_scope_index_comparison','scope_count':len(rows)}),flush=True)
        primary_path=ROOT/'data/acceptance'/('monthly-census-primary-pages-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
        primary={'checked_at':store.timestamp(),'snapshot':report['snapshot'],'source_page_checks':page_results,
          'source_scope_checks':source_scopes,'source_unique_total':len(source_ids),'source_ids_sha256':digest(sorted(source_ids)),
          'primary_source_passed':all(r['source_page_chain_verified'] for r in source_scopes),
          'fresh_index_comparison_completed':False,'overall_coverage_passed':False}
        primary_raw=json.dumps(primary,ensure_ascii=False,indent=2,default=str).encode()
        with primary_path.open('xb') as out:out.write(primary_raw);out.flush();os.fsync(out.fileno())
        report['primary_source_checkpoint']={'path':str(primary_path),'sha256':hashlib.sha256(primary_raw).hexdigest()}
        comparison_started=time.perf_counter();checks,policies=census._inspect_reference_batch(rows,connection=conn)
        report['batch_index_seconds']=round(time.perf_counter()-comparison_started,3)
        fresh_results=[]
        for row in rows:
            check=checks[row['id']]
            fresh_results.append({'scope_id':row['id'],'category':row['category'],'start_date':str(row['start_date']),
              'end_date':str(row['end_date']),'generation':row['generation'],'current_policy':policies[row['id']],
              'passed':policies[row['id']] and not census._actual_reference_change(row,check),'inspection':check})
        batch_path=ROOT/'data/acceptance'/('monthly-census-index-checkpoint-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
        batch_record={'checked_at':store.timestamp(),'snapshot':report['snapshot'],'source_primary_checkpoint':report['primary_source_checkpoint'],
          'fresh_index_comparisons':fresh_results,'verified_monthly_scopes':sum(r['passed'] for r in fresh_results),
          'batch_index_seconds':report['batch_index_seconds'],'independent_source_unique_total':len(source_ids),
          'additional_old_function_equivalence_completed':False,'global_ai_coverage_claimed':False}
        batch_raw=json.dumps(batch_record,ensure_ascii=False,indent=2,default=str).encode()
        with batch_path.open('xb') as out:out.write(batch_raw);out.flush();os.fsync(out.fileno())
        report['batch_index_checkpoint']={'path':str(batch_path),'sha256':hashlib.sha256(batch_raw).hexdigest()}
        # Verify exact implementation equivalence on distinct scope sizes in
        # this SAME snapshot; this is additional program validation, not the
        # source coverage population (which is all550 above).
        # Keep additional old-function checks bounded. The old random-PK
        # algorithm is precisely what times out on a cold full-month universe;
        # that optional performance problem must not discard the550-scope
        # completed comparison. All550 population checks above remain intact.
        clipped=[r for r in rows if r['end_date']==campaign['target_end']]
        ordered=sorted(clipped,key=lambda r:r['source_total'])
        samples=[ordered[0],ordered[len(ordered)//2],ordered[-1]]
        with patch.object(store,'rows',side_effect=lambda sql,args=():conn.execute(sql,args).fetchall()),\
             patch.object(store,'one',side_effect=lambda sql,args=():conn.execute(sql,args).fetchone()):
            equivalence=[]
            for row in samples:
                single=census._inspect_reference(row)
                equivalence.append({'scope_id':row['id'],'category':row['category'],'source_total':row['source_total'],
                  'all_comparison_fields_equal':single==checks[row['id']],
                  'single_sha256':digest(single),'batched_sha256':digest(checks[row['id']])})
        audit_rows=conn.execute('SELECT * FROM coverage_audits WHERE campaign_id=%s',(campaign['id'],)).fetchall()
        audit_required={(category,date) for category in categories for date in (str(campaign['target_start']),'2025-11-03',str(campaign['target_end']))}
        good_audits={(r['category'],str(r['sample_start'])) for r in audit_rows if r['sample_start']==r['sample_end']
          and r['state']=='verified' and r['source_total'] is not None and len(set(r['source_ids']))==r['source_total']
          and not r['missing_ids'] and not r['error'] and r['source_evidence']
          and r['source_evidence'][-1]['coverage'].get('calendar_date_policy')==arxiv_monitor.DATE_SCOPE_POLICY}
    all_scopes={(r['category'],r['start_date'],r['end_date']) for r in rows}
    passed=bool(required and required==all_scopes and all(r['source_page_chain_verified'] for r in source_scopes)
      and all(r['passed'] for r in fresh_results) and all(r['all_comparison_fields_equal'] for r in equivalence)
      and audit_required<=good_audits)
    report.update(checked_at=store.timestamp(),campaign_id=campaign['id'],target_start=str(campaign['target_start']),target_end=str(campaign['target_end']),
      categories=categories,required_monthly_scopes=len(required),verified_monthly_scopes=sum(r['passed'] for r in fresh_results),
      source_pages_reparsed=len(page_results),source_page_checks=page_results,source_scope_checks=source_scopes,
      independent_source_unique_total=len(source_ids),independent_source_ids_sha256=digest(sorted(source_ids)),
      fresh_index_comparisons=fresh_results,single_vs_batch_same_snapshot=equivalence,
      strata_expected=len(audit_required),strata_verified=len(good_audits&audit_required),
      configured_arxiv_metadata_verified=passed,elapsed_seconds=round(time.perf_counter()-started,3),
      boundary='This proves only the22 configured arXiv categories and frozen two-year first-submission window at the stated read snapshot. It does not prove worldwide AI, all institutions, fulltext/deep analysis or code correspondence.')
    path=ROOT/'data/acceptance'/('monthly-census-fresh-verification-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    raw=json.dumps(report,ensure_ascii=False,indent=2,default=str).encode()
    with path.open('xb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
    print(json.dumps({'proof':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'passed':passed,
      'monthly_scopes_verified':report['verified_monthly_scopes'],'source_unique_total':len(source_ids),
      'strata_verified':report['strata_verified'],'batch_index_seconds':report['batch_index_seconds'],
      'elapsed_seconds':report['elapsed_seconds']},ensure_ascii=False),flush=True)
    return report


if __name__=='__main__':
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    result=verify()
    if not result['configured_arxiv_metadata_verified']:raise SystemExit(2)

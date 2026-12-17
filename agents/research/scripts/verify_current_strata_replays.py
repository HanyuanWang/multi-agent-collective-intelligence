"""Reparse every current-generation independent daily sample, read-only."""
from datetime import datetime,timezone
import hashlib,json,os,sys,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from defusedxml import ElementTree as SafeET
from rt_agent import acquisition,arxiv_monitor,store
from rt_agent.paper_dedup import normalize_arxiv
from urllib.parse import urlsplit,parse_qs



def current_enumeration(source_evidence):
    """Use the newest page0 replay within the latest explicit generation.

    Old complete attempts remain historical evidence. An interrupted newest
    replay must fail rather than fall back or concatenate a previous attempt.
    """
    if not source_evidence:return None,[]
    latest=source_evidence[-1].get('reference_generation')
    pages=[e for e in source_evidence if e.get('reference_generation')==latest]
    starts=[i for i,e in enumerate(pages) if e.get('coverage',{}).get('page_start',0)==0]
    return latest,pages[starts[-1]:] if starts else []


def main():
    details=[]
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='30s'")
        observed=conn.execute('SELECT transaction_timestamp() as_of').fetchone()['as_of']
        campaign=conn.execute("SELECT * FROM historical_campaigns WHERE target_start='2024-11-03' AND target_end='2026-11-02' ORDER BY created_at DESC LIMIT 1").fetchone()
        rows=conn.execute('SELECT * FROM coverage_audits WHERE campaign_id=%s ORDER BY category,sample_start',(campaign['id'],)).fetchall()
        categories=set(campaign['config']['core']+campaign['config']['cross']+campaign['config']['science'])
        expected={(c,d) for c in categories for d in (str(campaign['target_start']),'2025-11-03',str(campaign['target_end']))}
        for row in rows:
            latest,evidence=current_enumeration(row['source_evidence'])
            ids=set();all_pages=True;offset=0;receipts=[]
            for page in evidence:
                coverage=page['coverage'];path=Path(coverage['raw_path']).resolve();raw=path.read_bytes()
                feed=SafeET.fromstring(raw);ns='{http://www.w3.org/2005/Atom}'
                entries=feed.findall(ns+'entry');identifiers=[];valid_dates=True
                for entry in entries:
                    identifier=normalize_arxiv(entry.findtext(ns+'id'));identifiers.append(identifier)
                    try:
                        stamp=datetime.fromisoformat(entry.findtext(ns+'published').replace('Z','+00:00'))
                        day=stamp.astimezone(timezone.utc).date() if stamp.tzinfo else None
                    except (AttributeError,ValueError):day=None
                    valid_dates=valid_dates and day is not None and row['sample_start']<=day<=row['sample_end']
                source_total=int(feed.findtext('{http://a9.com/-/spec/opensearch/1.1/}totalResults') or -1)
                checks={'approved_path':path.is_relative_to((ROOT/'data').resolve()) or acquisition.allowed_raw_path(path),
                  'raw_sha256':hashlib.sha256(raw).hexdigest()==coverage['raw_sha256'],
                  'current_policy':coverage.get('calendar_date_policy')==arxiv_monitor.DATE_SCOPE_POLICY,
                  'exact_page_ids':None not in identifiers and len(identifiers)==len(set(identifiers)) and set(identifiers)==set(page['source_ids']),
                  'official_query_exact':urlsplit(coverage.get('endpoint','')).hostname=='export.arxiv.org' and parse_qs(urlsplit(coverage.get('endpoint','')).query).get('search_query')==[arxiv_monitor.build_query({'categories':[row['category']],'start_date':str(row['sample_start']),'end_date':str(row['sample_end'])})],
                  'source_total':source_total==row['source_total'],'dates_within_sample':valid_dates,
                  'contiguous_pages':coverage.get('page_start',0)==offset,'parse_gaps_absent':not coverage.get('unparsed_entries')}
                all_pages=all_pages and all(checks.values());ids.update(i for i in identifiers if i)
                offset+=len(entries);receipts.append({'raw_path':str(path),'sha256':coverage['raw_sha256'],'checks':checks})
            keys=['arxiv:'+i for i in sorted(ids)]
            present={r['candidate_key'][6:] for r in conn.execute('SELECT candidate_key FROM research_candidates WHERE candidate_key=ANY(%s)',(keys,)).fetchall()} if keys else set()
            passed=bool(evidence and all_pages and row['state']=='verified' and not row['error'] and not row['missing_ids']
              and ids==set(row['source_ids']) and len(ids)==row['source_total']==offset and ids<=present)
            details.append({'id':row['id'],'category':row['category'],'sample_start':str(row['sample_start']),
              'sample_end':str(row['sample_end']),'source_total':row['source_total'],'reparsed_unique_ids':len(ids),
              'current_reference_generation':latest,'retained_source_evidence_count':len(row['source_evidence']),'current_attempt_page_count':len(evidence),'current_attempt_starts_at_zero':bool(evidence and evidence[0]['coverage'].get('page_start',0)==0),'missing_local_ids':sorted(ids-present),'passed':passed,'source_receipts':receipts})
    actual={(r['category'],str(r['sample_start'])) for r in rows if r['sample_start']==r['sample_end']}
    passed=actual==expected and all(d['passed'] for d in details)
    report={'checked_at':store.timestamp(),'database_as_of':observed,'campaign_id':campaign['id'],
      'read_only':True,'production_mutations':0,'expected_samples':len(expected),'verified_samples':sum(r['passed'] for r in details),
      'passed':passed,'source_attempt_policy':'Latest page0 attempt within current explicit reference generation; no prior-attempt fallback or mixed generation','samples':details,'whole_period_census_verified_by_this_sample':False}
    path=ROOT/'data/acceptance'/('strata-current-replay-primary-verification-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    raw=json.dumps(report,ensure_ascii=False,indent=2,default=str).encode()
    with path.open('xb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
    print(json.dumps({'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'passed':passed,'verified_samples':report['verified_samples']},ensure_ascii=False),flush=True)
    if not passed:raise SystemExit(2)


if __name__=='__main__':main()

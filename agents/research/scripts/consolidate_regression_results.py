"""Consolidate exact latest case results without claiming a second full run."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import uuid

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/acceptance/test-suite-20261103T150609536039Z.log'
CORRECTIONS=[ROOT/'data/acceptance/focused-test_census_bootstrap-20261103T151742207136Z-53a3056e.log',
             ROOT/'data/acceptance/focused-test_snapshot_tail-20261103T151756212136Z-2233c2f3.log']
PATTERN=re.compile(r'^(test_\S+) \(([^)]+)\) \.\.\. (.*?)(?=^test_\S+ \(|\Z)',re.M|re.S)


def main():
    cases={};runs=[]
    for index,path in enumerate([BASE]+CORRECTIONS):
        raw=path.read_bytes();content='\n'.join(raw.decode('utf-8').splitlines())+'\n'
        result=[]
        for method,name,body in PATTERN.findall(content):
            # Some tests deliberately log retry/error messages or maintenance
            # receipts before unittest emits the final per-case status line.
            status=re.search(r'^(ok|FAIL|ERROR|skipped[^\n]*)\r?$',body,re.M)
            if not status:raise ValueError('No explicit unittest outcome: '+name)
            result.append((method,name,status[1]))
        declared=re.search(r'^Ran (\d+) tests in ([\d.]+)s$',content,re.M)
        if not declared or len(result)!=int(declared[1]):
            raise ValueError('Exact case count cannot be independently parsed: '+str(path))
        if index and not re.search(r'^OK$',content,re.M):
            raise ValueError('Focused correction suite did not pass')
        run={'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'case_count':len(result),
          'passed_in_this_run':sum(status=='ok' for _,_,status in result),
          'failures_in_this_run':[name for _,name,status in result if status!='ok']}
        runs.append(run)
        for _,name,status in result:
            if index and name not in cases:
                raise ValueError('Correction is not a rerun of an original case: '+name)
            cases[name]={'outcome':status,'log':str(path)}
    report={'checked_at':datetime.now(timezone.utc).isoformat(),
      'verification_method':'full-suite-plus-exact-focused-fixture-correction-reruns',
      'a_second_full_suite_was_run':False,'original_full_suite_passed':False,
      'original_failures_retained':True,'runs':runs,'unique_latest_cases':len(cases),
      'all_latest_case_outcomes_passed':bool(cases) and all(c['outcome']=='ok' for c in cases.values()),
      'latest_case_outcomes':cases,'production_source_changes_from_fixture_fixes':False,
      'boundary':'Synthetic network fixtures and isolated PostgreSQL. These tests never establish live source coverage.',
      'current_application_source_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((ROOT/'rt_agent').glob('*.py'))}}
    target=ROOT/'data/acceptance'/('regression-consolidated-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    raw=json.dumps(report,ensure_ascii=False,sort_keys=True,indent=2).encode('utf-8')
    with target.open('xb') as stream:stream.write(raw)
    print(json.dumps({'path':str(target),'sha256':hashlib.sha256(raw).hexdigest(),
      'unique_latest_cases':len(cases),'all_latest_case_outcomes_passed':report['all_latest_case_outcomes_passed'],
      'original_full_suite_passed':False,'method':report['verification_method']}))
    if not report['all_latest_case_outcomes_passed']:raise SystemExit(1)


if __name__=='__main__':main()

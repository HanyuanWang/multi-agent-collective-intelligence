"""Validate an actual DB-backed immutable delivery and the installed runtime."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import csv
import hashlib
import io
import json
import re
from datetime import datetime,timezone
from zipfile import ZipFile
import httpx
import wi_db as db


def main():
    with httpx.Client(trust_env=False,timeout=120,headers={'X-Local-Request':'1'}) as client:
        response=client.post('http://127.0.0.1:18780/api/delivery/export')
        response.raise_for_status()
        package=response.json()
        downloaded=client.get('http://127.0.0.1:18780'+package['url'])
        downloaded.raise_for_status()
        health=client.get('http://127.0.0.1:18780/api/health').json()
    with ZipFile(io.BytesIO(downloaded.content)) as archive:
        names=set(archive.namelist())
        required=('scope_manifest.csv','history_coverage.csv','article_manifest.csv','company_facts.jsonl',
                  'industry_facts.jsonl','evidence.jsonl','exceptions.csv','acceptance_report.md')
        missing=[name for name in required if name not in names]
        if missing:raise RuntimeError('Missing delivery artifacts: '+str(missing))
        counts={name:len(list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig')))))
                for name in ('scope_manifest.csv','history_coverage.csv','article_manifest.csv','exceptions.csv')}
        checksums=json.loads(archive.read('checksums.json'))
        invalid=[item['path'] for item in checksums if hashlib.sha256(archive.read(item['path'])).hexdigest()!=item['sha256']]
        if invalid:raise RuntimeError('Delivery checksum validation failed')
        sys.path.insert(0,str(ROOT.parent/'integrations/ai_info_agent/src'))
        from ai_info_agent import wechat_runtime
        credentials=wechat_runtime.CredentialStore(wechat_runtime.DATA/'credentials.json').get_record().as_json()
        secrets=[str(credentials.get(k,'')) for k in ('accessToken','refreshToken','skey','wxAccessToken','guestToken','apiKey','wrTicket','wrWrpa')]
        # Platform flags such as wr_pf are public environment labels, not auth.
        secrets.extend(str(v) for k,v in credentials.get('cookies',{}).items() if re.search('skey|token|ticket|auth|refresh|session|vid|uid|key|login',k,re.I))
        needles=[s.encode() for s in secrets if len(s)>=8]
        leaks=0
        for name in names:
            raw=archive.read(name)
            leaks+=int(any(needle in raw for needle in needles))
        if leaks:raise RuntimeError('Export failed actual authentication credential scan; no values logged')
    report={'observed_at':datetime.now(timezone.utc).isoformat(),'status':'PARTIAL',
        'package':package,'package_download_sha256':hashlib.sha256(downloaded.content).hexdigest(),
        'package_files':len(names),'manifest_rows':counts,'health':health,
        'checksum_files_verified':len(checksums),'checksum_failures':len(invalid),'actual_auth_credential_leaks':leaks,
        'job_states':db.rows('SELECT kind,business_state,count(*) AS n FROM jobs GROUP BY kind,business_state'),
        'monitor_states':db.rows('SELECT business_state,count(*) AS n FROM monitor_runs GROUP BY business_state'),
        'coverage_states':db.rows('SELECT status,count(*) AS n FROM history_coverage GROUP BY status'),
        'identity_observations':db.rows('SELECT state,count(*) AS n FROM source_identity_observations GROUP BY state'),
        'seven_day_observation_complete':False,'independent_quality_verified':False,
        'history_directory_complete':False,'legacy_data_deleted':False}
    output=ROOT/'acceptance/two-year-runtime.json'
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'status':report['status'],'package':package,'manifest_rows':counts,
                     'background_healthy':health['ok']},ensure_ascii=False,default=str))


if __name__=='__main__':main()

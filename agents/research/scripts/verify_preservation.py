"""Verify original IDs and immutable evidence against the pre-upgrade backup."""
import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg import sql
from rt_agent import store


def main(source=None):
    source=Path(source) if source else ROOT.parent/'backups/research-before-history-20261103T082041207139Z.json.gz'
    result={'backup':str(source),'checked_at':store.timestamp(),'tables':{},'immutable_evidence_changes':[]}
    with gzip.open(source,'rt',encoding='utf-8') as stream:
        for line in stream:
            table=json.loads(line)
            name,old=table['table'],table['rows']
            if name not in ('research_artifacts','artifact_versions','evidence','research_jobs','job_events','change_events','source_registry',
                            'research_candidates','candidate_versions','candidate_observations','research_entities',
                            'research_entity_evidence','paper_code_links','source_checks','monitor_subscriptions','monitor_runs','monitor_snapshots'):
                continue
            with store.connection() as conn:
                conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                total=conn.execute(sql.SQL('SELECT count(*) n FROM {}').format(sql.Identifier(name))).fetchone()['n']
                fields=['id','quote','source_url','version_id','locator'] if name=='evidence' else ['id','document','extraction','raw_sha256'] if name=='artifact_versions' else ['id']
                current=[]
                # Compare original identities/evidence only. Loading the entire
                # expanded corpus would make preservation checks consume GBs.
                for offset in range(0,len(old),1000):
                    current.extend(conn.execute(sql.SQL('SELECT {} FROM {} WHERE id=ANY(%s)').format(
                        sql.SQL(',').join(map(sql.Identifier,fields)),sql.Identifier(name)),
                        ([row['id'] for row in old[offset:offset+1000]],)).fetchall())
            key='id'
            byid={row[key]:row for row in current}
            missing=[row[key] for row in old if row[key] not in byid]
            result['tables'][name]={'before':len(old),'after':total,'missing_original_ids':missing}
            if name=='evidence':
                for row in old:
                    existing=byid.get(row[key])
                    if existing and any(existing[field]!=row[field] for field in ('quote','source_url','version_id','locator')):
                        result['immutable_evidence_changes'].append(row[key])
            if name=='artifact_versions':
                result['changed_original_documents']=[row[key] for row in old if row[key] in byid and
                     any(row[field]!=byid[row[key]][field] for field in ('document','extraction','raw_sha256'))]
    result['passed']=not any(t['missing_original_ids'] for t in result['tables'].values()) and not result['immutable_evidence_changes'] and not result.get('changed_original_documents')
    dest=ROOT/'data/acceptance'/('preservation-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with dest.open('x',encoding='utf-8') as output:
        json.dump(result,output,ensure_ascii=False,indent=2,default=str)
    print(json.dumps(result,ensure_ascii=False),flush=True)
    if not result['passed']:
        raise SystemExit(1)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--backup')
    main(parser.parse_args().backup)

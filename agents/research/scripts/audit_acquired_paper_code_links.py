"""Audit every outgoing repository clue of current acquired target papers.

The source inventory is only the acquired fulltexts. No universe of all code or
all papers is inferred. --apply records explicit bibliographic/platform link
types and registers pending direct repository monitors; no implementation is
invented for absent or unreleased code.
"""
import argparse,hashlib,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import code_link_validation as check,github_monitor as gm,monitor_store as ms,store
from rt_agent.repository_code_links import paper_metadata
from import_code_link_source_bundle import immutable
from import_code_link_source_bundle import validate_bundle


def main(apply=False):
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='15s'")
        papers=conn.execute('''SELECT c.candidate_key,s.index_date,a.id artifact_id,v.id version_id,v.document
          FROM research_candidates c JOIN paper_index_state s ON s.candidate_id=c.id
          JOIN research_artifacts a ON a.id=c.artifact_id JOIN artifact_versions v ON v.id=a.current_version
          WHERE c.kind='paper' AND s.index_date BETWEEN '2024-11-03' AND '2026-11-02'
          AND v.document->>'content_status'='fulltext_acquired' ORDER BY c.candidate_key''').fetchall()
        old=conn.execute('SELECT * FROM paper_code_links ORDER BY id').fetchall()
    bypair={(r['paper_key'],r['repository_key']):r for r in old}
    renamed={}
    source_path=ROOT/'data/acceptance/code-connector-fixed-sha-20261104022701Z.json'
    fixed=json.loads(source_path.read_text('utf-8'))
    for bundle in fixed['bundles']:
        alias=bundle.get('original_repository_alias_response')
        if not alias:continue
        snap=validate_bundle(bundle)
        if int(alias['data']['id'])==snap['repository_id']:
            current=bypair.get(('arxiv:'+bundle['paper'],'github-name:'+bundle['repo'].casefold()))
            if current and current['status']=='prompt_only_repository':
                renamed[('arxiv:'+bundle['paper'],'github-name:'+alias['requested'].casefold())]=current
    report={'checked_at':store.timestamp(),'dry_run':not apply,'acquired_target_papers':len(papers),
      'source_inventory_scope':'Outgoing repository URLs in current acquired fulltext versions only',
      'global_code_coverage_verified':False,'all_target_paper_fulltexts_acquired':False,'papers':[],'new_monitor_ids':[]}
    if apply:
        report['backup']=immutable('before-acquired-code-link-audit',{'links':old,'paper_version_ids':[p['version_id'] for p in papers]})
        jobid=store.identifier();store.one("INSERT INTO research_jobs(id,mode,status,stage,scope,budget) VALUES(%s,'on_demand','completed_with_gaps','source_link_audit',%s,%s) RETURNING id",(jobid,Jsonb({'provider':'local_evidence','source_inventory':'acquired_paper_fulltexts','backup':report['backup']}),Jsonb({'network_requests':0})))
        report['job_id']=jobid
    for paper in papers:
        entry={'paper_key':paper['candidate_key'],'artifact_id':paper['artifact_id'],'artifact_version_id':paper['version_id'],
          'paper_source_url':paper['document']['source_url'],'paper_source_version':paper['document'].get('version'),
          'paper_raw_sha256':paper['document'].get('raw_sha256'),'repositories':[],'malformed_github_links':[]}
        links=paper_metadata(paper['document'])['code_links'];seen=set()
        for link in links:
            if 'github.com/' not in link.get('url',''):continue
            try:name=gm._repository_name({'url':link['url']})
            except Exception:
                entry['malformed_github_links'].append(link);continue
            key='github-name:'+name.casefold()
            if key in seen:continue
            seen.add(key);prior=bypair.get((paper['candidate_key'],key));kind=check.reference_kind(link)
            proof={'source_url':paper['document']['source_url'],'source_version':paper['document'].get('version'),
              'raw_sha256':paper['document'].get('raw_sha256'),'artifact_version_id':paper['version_id'],
              'quote':link.get('context') or link.get('text') or link['url'],'target_url':link['url'],'locator':link.get('locator',{})}
            alias_target=renamed.get((paper['candidate_key'],key))
            if alias_target:
                kind='prompt_only_repository'
                proof['repository_rename_evidence']={'source_record':str(source_path),'source_sha256':hashlib.sha256(source_path.read_bytes()).hexdigest(),
                  'canonical_repository_key':alias_target['repository_key'],'same_official_API_repository_id_verified':True}
            item={'repository_key':key,'source_link':link,'source_relation_type':kind,
              'current_assessment_status':prior['status'] if prior else None,'evidence':prior['evidence'] if prior else [],
              'reason':kind or 'Source-linked implementation identity remains pending unless corroborated by fixed repository evidence'}
            if apply and kind:
                with store.connection() as conn:
                    ms.save_code_assessment(conn,paper['candidate_key'],key,kind,['explicit_paper_source_link'],[proof],jobid)
                item['current_assessment_status']=kind
            elif apply and (not prior or prior['status']=='unverified_repository'):
                monitor=ms.register(name+' 论文仓库核验','github_repository',
                  {'url':'https://github.com/'+name,'max_documents':4,'max_code_files':2,'discovered_from_paper':paper['candidate_key']},86400)
                report['new_monitor_ids'].append(monitor['id'])
            entry['repositories'].append(item)
        entry['review_outcome']='outgoing_repository_clues_reviewed' if seen else 'no_valid_repository_link_observed_in_acquired_version'
        report['papers'].append(entry)
    report['unique_paper_count']=len({p['paper_key'] for p in report['papers']})
    report['papers_with_valid_repository_links']=sum(bool(p['repositories']) for p in report['papers'])
    report['official_implementation_paper_count']=sum(any(r['current_assessment_status']=='official_implementation' for r in p['repositories']) for p in report['papers'])
    report['pending_repository_links']=sum(r['current_assessment_status'] in (None,'unverified_repository') for p in report['papers'] for r in p['repositories'])
    proof=immutable('acquired-paper-code-link-audit-'+('applied' if apply else 'dry-run'),report)
    print(json.dumps({'proof':proof,'papers':len(papers),'official_implementation_papers':report['official_implementation_paper_count'],
      'pending_repository_links':report['pending_repository_links'],'malformed_links':sum(len(p['malformed_github_links']) for p in report['papers'])},ensure_ascii=False),flush=True)

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8');parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true')
    main(parser.parse_args().apply)

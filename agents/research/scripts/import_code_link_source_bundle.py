"""Validate fixed-commit connected-source receipts; dry default, no credentials.

Content SHA/Git blob identity and commit->tree->path linkage are checked before
any write. --apply backs up affected links/versions and imports additive source
artifacts/snapshots/assessments. Repository code is parsed, never run.
"""
import argparse,copy,hashlib,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import extraction,github_monitor as gm,monitor_store as ms,store
from rt_agent.repository_code_links import paper_metadata,snapshot_document


def immutable(prefix,value):
    raw=json.dumps(value,ensure_ascii=False,indent=2,default=str).encode()
    out=ROOT/'data/acceptance'/(prefix+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with out.open('xb') as f:f.write(raw)
    return {'path':str(out),'sha256':hashlib.sha256(raw).hexdigest()}


def validate_bundle(bundle):
    repo=bundle['repo'];head=bundle['commit_response']['data'][0];tree=bundle['tree_response']['data']
    if not gm._NAME.fullmatch(repo) or bundle.get('repository_metadata_error'):raise ValueError('Repository identity missing')
    repository_id=int(bundle['repository_metadata']['id'])
    if bundle['repository_metadata']['repository_full_name'].casefold()!=repo.casefold():raise ValueError('Repository identity differs')
    commit=head['sha']
    if not __import__('re').fullmatch('[a-f0-9]{40}',commit) or head['commit']['tree']['sha']!=tree['sha']:
        raise ValueError('Commit/tree receipt chain differs')
    if bundle['tree_response']['url']!='https://api.github.com/repos/'+repo+'/git/trees/'+head['commit']['tree']['sha']+'?recursive=1':raise ValueError('Tree endpoint was not commit-tree-pinned')
    files={r['path']:r['sha'] for r in tree['tree'] if r['type']=='blob'};documents={}
    for item in bundle['documents']:
        path=item['path'];record=item.get('result') or {};text=record.get('content')
        if item.get('error') or not isinstance(text,str):raise ValueError('File source unavailable')
        raw=text.encode('utf-8');blob=hashlib.sha1(('blob '+str(len(raw))+'\0').encode()+raw).hexdigest()
        if record.get('sha')!=files.get(path) or blob!=files[path]:raise ValueError('Git blob hash mismatch: '+path)
        url='https://github.com/'+repo+'/blob/'+commit+'/'+gm.quote(path,safe='/')
        if record.get('display_url')!=url:raise ValueError('Source file was not commit-pinned: '+path)
        documents[path]={'text':text,'blob_sha':blob,'source_url':url,'content_sha256':hashlib.sha256(raw).hexdigest(),
            'locator':{'path':path,'commit_sha':commit,'line_start':1,'line_end':len(text.splitlines()),'source_url':url}}
    return {'repository_id':repository_id,'full_name':repo,'source_url':'https://github.com/'+repo,
      'commit_sha':commit,'files':files,'documents':documents,'coverage':{'tree_truncated':tree.get('truncated'),
      'files_in_tree':len(files),'code_executed':False,'entire_repository_read':False,'release_history_complete':False,
      'tag_history_complete':False,'source_transport':'connected_github_read','background_has_this_authorization':False},
      'observed_at':bundle['captured_at']}


def run(source,apply=False):
    source=source.resolve();raw=source.read_bytes();record=json.loads(raw)
    if record.get('source_transport')!='connected_github_read' or record.get('credentials_transferred') is not False:raise ValueError('Unsupported source transport')
    snapshots=[(b,validate_bundle(b)) for b in record['bundles']]
    report={'checked_at':store.timestamp(),'source':{'path':str(source),'sha256':hashlib.sha256(raw).hexdigest()},
      'dry_run':not apply,'project_code_executed':False,'credentials_transferred':False,
      'background_has_this_authorization':False,'repository_count':len(snapshots),'results':[]}
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='15s'")
        papers=conn.execute("SELECT a.artifact_key,v.id version_id,v.document FROM research_artifacts a JOIN artifact_versions v ON v.id=a.current_version WHERE a.kind='paper'").fetchall()
        before={'paper_code_links':conn.execute('SELECT * FROM paper_code_links ORDER BY id').fetchall(),
          'paper_code_assessments':conn.execute('SELECT * FROM paper_code_assessments ORDER BY id').fetchall(),
          'repository_artifacts':conn.execute("SELECT a.*,v.document,v.raw_sha256 FROM research_artifacts a JOIN artifact_versions v ON v.id=a.current_version WHERE a.kind='repository'").fetchall()}
    if apply:report['before']=immutable('before-fixed-code-link-import',before)
    for bundle,snap in snapshots:
        document=snapshot_document(snap);relations=[]
        for paper in papers:
            for relation in gm.associate(document,paper_metadata(paper['document'])):
                if relation['paper_arxiv_id']==bundle['paper']:
                    relations.append({'paper_key':paper['artifact_key'],'paper_version_id':paper['version_id'],**relation})
        row={'paper_arxiv_id':bundle['paper'],'repository':bundle['repo'],'repository_id':snap['repository_id'],
          'commit_sha':snap['commit_sha'],'files_validated':list(snap['documents']),'relations':relations}
        if apply:
            monitor=ms.register(bundle['repo']+' 论文代码证据动态','github_repository',
              {'url':snap['source_url'],'max_documents':4,'max_code_files':2,'discovered_from_paper':bundle['paper']},86400)
            job_id=store.identifier()
            scope={'provider':'github','url':snap['source_url'],'monitor_id':monitor['id'],
              'source_receipt':report['source'],'credentials_transferred':False,'project_code_executed':False}
            store.one("INSERT INTO research_jobs(id,mode,status,stage,scope,budget) VALUES(%s,'on_demand','completed_with_gaps','fixed_source_code_import',%s,%s) RETURNING id",(job_id,Jsonb(scope),Jsonb({'network_requests':0})))
            encoded=json.dumps(snap,ensure_ascii=False,sort_keys=True).encode();digest=hashlib.sha256(encoded).hexdigest()
            dest=ROOT/'data/raw'/digest
            if not dest.exists():
                with dest.open('xb') as f:f.write(encoded)
            doc=dict(document,artifact_key='github:'+str(snap['repository_id']),kind='repository',title=snap['full_name'],
              version=snap['commit_sha'],raw_sha256=digest,raw_path=str(dest),links=[],assets=[],
              content_status='repository_partial',fetched_at=snap['observed_at'],extractor_version='fixed-sha-evidence-import-1',
              gaps=['Pinned source documents and selected implementation files only; no code execution/reproduction; release/tag history not imported'])
            result=store.ingest(doc,extraction.extract(doc),job_id)
            ms.connect_artifact(doc,result,store.job(job_id))
            ms.save_snapshot(store.job(job_id),'github:'+str(snap['repository_id']),snap['source_url'],snap,[])
            row.update(job_id=job_id,monitor_id=monitor['id'],artifact=result)
            store.event(job_id,'fixed_source_code_import','completed_with_gaps','固定commit源码及论文互链证据入库；未执行代码或继承连接器授权',{'repository':bundle['repo'],'source':report['source']})
        report['results'].append(row)
    receipt=immutable('fixed-code-link-import-'+('applied' if apply else 'dry-run'),report)
    print(json.dumps({'proof':receipt,'dry_run':not apply,'results':[{'paper':x['paper_arxiv_id'],'repo':x['repository'],
      'statuses':[r['classification'] for r in x['relations']]} for x in report['results']]},ensure_ascii=False),flush=True)
    return report

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser();parser.add_argument('source',type=Path);parser.add_argument('--apply',action='store_true')
    args=parser.parse_args();run(args.source,args.apply)

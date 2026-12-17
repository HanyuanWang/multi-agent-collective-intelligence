"""Import an actual authorized connector read; never transfer its credentials."""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from psycopg.types.json import Jsonb
from rt_agent import acquisition,extraction,github_monitor,monitor_store as ms,store


def main():
    source=max((ROOT/'data/acceptance').glob('official-code-authenticated-source-*.json'),key=lambda p:p.stat().st_mtime)
    record=json.loads(source.read_text('utf-8'))
    text=record['tool_result']['structuredContent']['content']
    paper=store.one("SELECT a.*,v.document FROM research_artifacts a JOIN artifact_versions v ON a.current_version=v.id WHERE a.artifact_key='arxiv:1706.03762'")
    raw_path=Path(paper['document']['raw_path']).resolve()
    if not raw_path.is_relative_to((ROOT/'data/raw').resolve()):
        raise ValueError('Raw paper path is outside service assets')
    parsed=acquisition.parse_html(raw_path.read_bytes(),'https://arxiv.org/html/1706.03762v7',paper=True)
    sha=hashlib.sha256(text.encode()).hexdigest()
    raw_dest=ROOT/'data/raw'/sha
    if not raw_dest.exists():
        with raw_dest.open('xb') as out:
            out.write(text.encode())
    acquired=datetime.strptime(record['captured_at'],'%Y-%m-%d %H:%M:%S UTC').replace(tzinfo=timezone.utc).isoformat()
    locator={'type':'code','path':record['path'],'commit_sha':record['commit_sha'],'source_url':record['source_url'],
             'line_start':1,'line_end':len(text.splitlines())}
    doc={'artifact_key':'github:'+str(record['repository_id']),'kind':'repository','title':'tensorflow/tensor2tensor',
         'source_url':record['repository_url'],'version':record['commit_sha'],'raw_sha256':sha,'raw_path':str(raw_dest),
         'metadata':{'repository_id':record['repository_id'],'commit_sha':record['commit_sha'],'archived':True,
                     'source_transport':record['source_transport'],'background_has_this_authorization':False,'reproduction_status':'not_run'},
         'sections':[{'heading':record['path'],'text':text,'locator':locator}], 'links':[],
         'fetched_at':acquired,'content_status':'repository_partial','extractor_version':'authorized-readme-import-1',
         'coverage':{'files_read':1,'entire_repository_read':False,'executed':False},
         'gaps':['Only exact-commit README verified through connected GitHub authorization; daemon still uses its own anonymous quota']}
    relations=github_monitor.associate(doc,dict(paper['metadata'],arxiv_id='1706.03762v7',source_url=paper['source_url'],code_links=parsed['links']))
    if not any(r['classification']=='official_implementation' for r in relations):
        raise RuntimeError('Actual mutual evidence is insufficient; no official classification written')
    store.migrate()
    job_id=store.identifier()
    scope={'provider':'github','url':record['repository_url'],'validation_type':'authenticated_connector_import',
           'source_record':source.name,'background_has_this_authorization':False}
    store.one("INSERT INTO research_jobs(id,mode,status,stage,scope,budget) VALUES(%s,'on_demand','completed_with_gaps','proof_import',%s,%s) RETURNING id",
              (job_id,Jsonb(scope),Jsonb({'max_items':1,'max_seconds':60})))
    result=store.ingest(doc,extraction.extract(doc),job_id)
    job=store.job(job_id)
    ms.connect_artifact(doc,result,job)
    with store.connection() as conn:
        for relation in relations:
            for signal in relation['signals']:
                signal['source_transport']=record['source_transport'] if signal['signal']!='paper_explicit_repository_link' else 'official_arxiv_html'
                if signal['signal'] in ('arxiv_identifier','doi'):
                    offset=text.find(signal['quote'])
                    signal['source_url']=record['source_url']
                    signal['locator']['line_start']=text[:offset].count('\n')+1
                    signal['locator']['line_end']=signal['locator']['line_start']+signal['quote'].count('\n')
            lid=ms.save_code_assessment(conn,'arxiv:1706.03762','github-name:tensorflow/tensor2tensor',relation['classification'],
                                       relation['signals'],relation['evidence'],job_id)
    report={'job_id':job_id,'link_id':lid,**result,'relations':relations,'source_record':source.name,
            'background_has_this_authorization':False,'not_an_independent_reproduction':True}
    dest=ROOT/'data/acceptance'/('official-code-import-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with dest.open('x',encoding='utf-8') as out:
        json.dump(report,out,ensure_ascii=False,indent=2)
    store.event(job_id,'proof_import','source_supported','实际论文作者声明与固定SHA仓库回指形成交叉证据；后台授权未因此改变',{'link_id':lid,'source_record':source.name})
    print(json.dumps({'record':str(dest),'job_id':job_id,'link_id':lid,**result}),flush=True)


if __name__=='__main__':
    main()

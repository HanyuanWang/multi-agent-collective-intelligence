"""Parse verified already-acquired paper HTML into L2; never fetch or run models.

The selected metadata version, versioned response URL and HTML arXiv banner
must agree. Ingestion is content-addressed and retains all existing evidence.
"""
import argparse
import copy
import json
from pathlib import Path
import re
import sys
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'scripts')]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from bs4 import BeautifulSoup
from psycopg.types.json import Jsonb
from rt_agent import acquisition,extraction,history,official_inventory,store,submission_dates
from rt_agent.paper_dedup import normalize_arxiv
from reconcile_cached_organization_evidence import cached_response


def validate_version(candidate,selected,response,configured_id):
    expected=normalize_arxiv(candidate['candidate_key'])
    actual=acquisition._arxiv_id(response['url'])
    match=re.fullmatch(r'(.+?)(v[1-9]\d*)',actual or '')
    if not match or normalize_arxiv(actual)!=configured_id or expected!=configured_id:
        raise ValueError('Cached response must identify this exact paper and explicit version')
    version=match[2];metadata=selected['metadata']
    explicit=metadata.get('arxiv_version')
    labels=[selected.get('version_label'),explicit]
    metadata_identifier=metadata.get('arxiv_id')
    if metadata_identifier and normalize_arxiv(metadata_identifier)!=configured_id:
        raise ValueError('Selected metadata identifier differs from the cached paper')
    suffix=re.search(r'v[1-9]\d*$',str(metadata_identifier or ''))
    if suffix:labels.append(suffix.group(0))
    if not any(label==version for label in labels) or any(label and label!='version_unknown' and label!=version for label in labels):
        raise ValueError('Current metadata and cached fulltext versions differ; old body/new metadata mixing refused')
    text=BeautifulSoup(response['body'],'html.parser').get_text(' ',strip=True)
    banners=[m for m in re.finditer(r'arXiv\s*:\s*(\d{4}\.\d{4,5})(v[1-9]\d*)',text,re.I) if m.group(1)==configured_id]
    if not banners or banners[0].group(2)!=version:
        raise ValueError('Actual HTML arXiv version banner does not verify the requested fulltext version')
    return version,{'quote':banners[0].group(0),'locator':{'type':'html_text','char_start':banners[0].start(),'char_end':banners[0].end()},
                     'source_url':response['url'],'raw_sha256':response['raw_sha256']}


def build_document(candidate,selected,index_state,response,configured_id):
    version,version_proof=validate_version(candidate,selected,response,configured_id)
    if index_state.get('submission_date_status') not in submission_dates.VERIFIED or not index_state.get('first_submitted_at'):
        raise ValueError('Verified original v1 submission history required; no date guessed from current revision')
    parsed=acquisition.parse_html(response['body'],response['url'],paper=True)
    if not parsed['sections'] or not any(section.get('text','').strip() for section in parsed['sections']):
        raise ValueError('Cached source has no parsed paper body')
    if parsed['coverage'].get('truncated'):
        raise ValueError('Truncated parse cannot become a complete acquired paper')
    metadata=copy.deepcopy(selected['metadata'])
    original_claim=metadata.get('first_submitted_at')
    verified_first=str(index_state['first_submitted_at'])[:10]
    metadata.update(first_submitted_at=verified_first,source_claimed_first_submitted_at=original_claim,
       first_submission_resolution={'status':index_state['submission_date_status'],'value':verified_first,
         'evidence':index_state.get('submission_date_evidence'),'original_metadata_field':original_claim,
         'metadata_version_id':selected['id']},
       content_source_url=response['url'],selected_metadata_version_id=selected['id'],
       cached_source_time_basis=response['source_time_basis'])
    pinned={'url':'https://arxiv.org/abs/'+configured_id+version,'title':candidate['title'],'metadata':metadata}
    document=acquisition._base(pinned,response,kind='paper',key=candidate['candidate_key'],version=version,
       parsed=parsed,metadata=metadata,gaps=['Full HTML text parsed from previously acquired verified raw asset; no new network request',
         'Extractive section and table candidates only; deep technical analysis, visual table/figure validation and independent reproduction remain incomplete'])
    document['assets']=[{'kind':'html','url':response['url'],'version':version,'raw_sha256':response['raw_sha256']}]
    document['version_evidence']=version_proof
    document['cached_reextraction']={'source_cache_metadata_path':response['cache_metadata_path'],
       'original_native_source_checked_at':response['fetched_at'],'source_time_basis':response['source_time_basis'],
       'network_requests':0,'model_calls':0,'research_code_executions':0}
    extracted=extraction.extract(document)
    if extracted.get('coverage',{}).get('deep_analysis_complete'):
        raise ValueError('Literal extraction unexpectedly claimed deep analysis')
    if any(item.get('result_origin')=='platform_reproduced' for item in extracted.get('experiments',[])):
        raise ValueError('A cached parse cannot claim platform experiment reproduction')
    return document,extracted


def version_count(key):
    return store.one('''SELECT count(*) AS n FROM artifact_versions v JOIN research_artifacts a ON a.id=v.artifact_id
       WHERE a.artifact_key=%s''',(key,))['n']


def ingest_one(org,entry,apply):
    identifier=entry['arxiv_id'];job_id=store.identifier()
    candidate=store.one("SELECT * FROM research_candidates WHERE candidate_key=%s AND kind='paper'",('arxiv:'+identifier,))
    if not candidate:raise ValueError('Existing exact-ID paper metadata is required')
    selected=store.one('SELECT * FROM candidate_versions WHERE id=%s AND candidate_id=%s',
                       (candidate['current_metadata_version'],candidate['id']))
    state=store.one('SELECT * FROM paper_index_state WHERE candidate_id=%s',(candidate['id'],)) or {}
    scope={'provider':'local_cached_fulltext','organization_id':org['id'],'url':entry['source_url'],
        'candidate_id':candidate['id'],'metadata_version_id':selected['id'],'network_requests':0,'model_calls':0,'research_code_executions':0}
    if apply:
        store.one('''INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
          VALUES(%s,'backfill','pipeline_managed','cached_fulltext_parse',%s,%s,'pipeline_reference') RETURNING id''',
          (job_id,Jsonb(scope),Jsonb({'network_requests':0,'model_calls':0,'local_existing_asset_parse':True})))
    try:
        source=cached_response(entry['source_url'])
        document,extracted=build_document(candidate,selected,state,source,identifier)
        headings=[section.get('heading','') for section in document['sections']]
        record={'candidate_id':candidate['id'],'candidate_key':candidate['candidate_key'],'metadata_version_id':selected['id'],
          'url':document['source_url'],'cached_content_url':source['url'],'version':document['version'],
          'version_evidence':document['version_evidence'],'raw_sha256':source['raw_sha256'],'raw_path':source['raw_path'],
          'original_source_checked_at':source['fetched_at'],'source_time_basis':source['source_time_basis'],
          'first_submitted_at':document['metadata']['first_submitted_at'],'submission_date_status':state['submission_date_status'],
          'coverage':document['coverage'],'section_count':len(headings),'section_headings':headings,
          'table_count':sum(section.get('locator',{}).get('table_kind')=='data' for section in document['sections']),
          'extracted_findings':len(extracted.get('findings',[])),'experiment_candidates':len(extracted.get('experiments',[])),
          'analysis_status':extracted['analysis_status'],'deep_analysis_complete':False,
          'network_requests':0,'model_calls':0,'research_code_executions':0,'apply':apply}
        if not apply:return record
        before=version_count(candidate['candidate_key'])
        saved=store.ingest(document,extracted,job_id)
        after=version_count(candidate['candidate_key'])
        replay=store.ingest(document,extracted,job_id)
        replay_count=version_count(candidate['candidate_key'])
        if replay['version_id']!=saved['version_id'] or replay['changed'] or replay_count!=after:
            raise ValueError('Content-hash replay did not preserve the same artifact version')
        with store.connection() as conn:
            linked=conn.execute('''UPDATE research_candidates SET artifact_id=%s,status=%s
                WHERE id=%s AND current_metadata_version=%s RETURNING id''',
                (saved['artifact_id'],document['content_status'],candidate['id'],selected['id'])).fetchone()
            if not linked:raise ValueError('Selected metadata changed while parsing; candidate layer was not promoted')
            conn.execute("UPDATE paper_index_state SET layer='L2_content_acquired' WHERE candidate_id=%s",(candidate['id'],))
            linking=history.enqueue(conn,'linking','link_artifact','link:'+saved['version_id'],
                                    dict(saved,job_id=job_id,priority='user_requested'))
            conn.execute("UPDATE research_jobs SET status='completed',stage='extractive_partial_not_deep_analysis',last_success_at=now() WHERE id=%s",(job_id,))
        stored=store.one('SELECT * FROM artifact_versions WHERE id=%s',(saved['version_id'],))
        texts=[section.get('text','') for section in stored['document']['sections']]
        quote_rows=store.rows('''SELECT e.quote,e.claim_type,e.locator FROM evidence e
           WHERE e.version_id=%s AND EXISTS(SELECT 1 FROM technical_findings f WHERE f.evidence_id=e.id)''',(saved['version_id'],))
        results=store.rows('SELECT data FROM experiment_results WHERE version_id=%s',(saved['version_id'],))
        actual_state=store.one('SELECT first_submitted_at,submission_date_status,submission_date_evidence FROM paper_index_state WHERE candidate_id=%s',(candidate['id'],))
        record.update(job_id=job_id,artifact_id=saved['artifact_id'],artifact_version_id=saved['version_id'],
           changed=saved['changed'],versions_before=before,versions_after=after,versions_after_idempotent_replay=replay_count,
           same_version_on_replay=True,linking_task_id=linking,persisted_findings=len(quote_rows),persisted_experiments=len(results),
           literal_finding_quotes_verified=all(e['quote'] and any(e['quote'] in text for text in texts) for e in quote_rows),
           literal_result_quotes_verified=all(e['data'].get('quote') and any(e['data']['quote'] in text for text in texts) for e in results),
           no_platform_reproduction_claim=all(e['data'].get('result_origin')!='platform_reproduced' for e in results),
           original_submission_unchanged=all(actual_state.get(field)==state.get(field) for field in ('first_submitted_at','submission_date_status','submission_date_evidence')),
           stored_analysis_status=stored['extraction'].get('analysis_status'),stored_deep_analysis_complete=stored['extraction'].get('coverage',{}).get('deep_analysis_complete',False))
        store.event(job_id,'cached_fulltext_ingested','saved','已有原始全文经版本校验后解析入库；原文摘录不等于技术分析完成',record)
        history.event(job_id,'fulltext','cached_fulltext_ingested','completed',record)
        return record
    except Exception as exc:
        if apply:
            error={'code':getattr(exc,'code',type(exc).__name__),'message':str(exc)}
            store.one("UPDATE research_jobs SET status='failed',stage='cached_fulltext_failed',error=%s WHERE id=%s RETURNING id",(Jsonb(error),job_id))
            store.event(job_id,'cached_fulltext_failed','failed','缓存正文未通过校验；未作为完成全文分析',error)
        raise


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--organization',default='organization:graceim.ai');parser.add_argument('--apply',action='store_true')
    args=parser.parse_args();org=official_inventory.organization(args.organization)
    result={'checked_at':store.timestamp(),'organization_id':org['id'],'apply':args.apply,'papers':[],'failures':[],
       'network_requests':0,'model_calls':0,'research_code_executions':0,
       'boundary':'Already acquired full HTML parsed and literally excerpted only; no completed deep technical analysis or independently reproduced experiments'}
    for entry in org['outputs']:
        if entry.get('kind')!='paper' or not entry.get('arxiv_id'):continue
        try:result['papers'].append(ingest_one(org,entry,args.apply))
        except Exception as exc:result['failures'].append({'arxiv_id':entry['arxiv_id'],'code':getattr(exc,'code',type(exc).__name__),'message':str(exc)})
    checks=('same_version_on_replay','literal_finding_quotes_verified','literal_result_quotes_verified','no_platform_reproduction_claim','original_submission_unchanged')
    passed=not result['failures'] and bool(result['papers']) and (not args.apply or all(all(paper.get(key) for key in checks) and not paper.get('stored_deep_analysis_complete') for paper in result['papers']))
    result['result']='PASS_CACHED_L2' if passed else 'COMPLETED_WITH_GAPS'
    path=ROOT/'data/acceptance'/('cached-organization-fulltext-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with path.open('x',encoding='utf-8') as output:json.dump(result,output,ensure_ascii=False,indent=2,default=str)
    print(json.dumps({'record':str(path),'result':result['result'],'papers':[{key:paper.get(key) for key in ('candidate_key','version','artifact_id','section_count','table_count','persisted_findings','persisted_experiments','same_version_on_replay','stored_analysis_status','stored_deep_analysis_complete')} for paper in result['papers']],
       'failures':result['failures'],'network_requests':0,'model_calls':0},ensure_ascii=False,default=str),flush=True)
    raise SystemExit(0 if passed else 2)

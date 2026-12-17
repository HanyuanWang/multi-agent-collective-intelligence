"""Bounded, read-only verification of retained PMLR source ledger recovery."""
import hashlib,json,os,re,sys,uuid
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import acceptance,acquisition,monitor_store as ms,proceedings,store
APPLY='pmlr-ledger-recovery-applied-20261104T040626300312Z-06dafc17.json'
APPLY_SHA='4cc953894a33008cda6096c3c588a7b6712cc3e1044c681c01d67e0a977b49d2'
EXCLUDED=('raw_sha256','raw_path','fetched_at','discovered_at','matched_scope','matching_scope','retrieved_at','source_url','discovered_on','link_locator','parser','discovery_component','last_synced_at','oai_response_date','metadata_locator')
def raw_source(info):
    path=Path(info['raw_path']).resolve()
    if not acquisition.allowed_raw_path(path):raise ValueError('Source body outside preserved raw roots')
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=info['raw_sha256']:raise ValueError('Source body hash differs')
    return raw

def stream_original_pages(path,tail):
    # The50MB backup is decoded one original page at a time, not fetchall.
    decoder=json.JSONDecoder()
    with Path(path).open(encoding='utf-8') as f:
        data=''
        token='"original_pages": ['
        while token not in data:
            extra=f.read(65536)
            if not extra:raise ValueError('Original page array is absent')
            data+=extra
        data=data.split(token,1)[1]
        while True:
            data=data.lstrip(' \r\n\t,')
            if data.startswith(']'):
                tail.update(json.loads('{"original_pages":[]'+data[1:]+f.read()));return
            try:
                item,end=decoder.raw_decode(data)
            except json.JSONDecodeError:
                extra=f.read(65536)
                if not extra:raise
                data+=extra;continue
            yield item
            data=data[end:]

def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,default=str,separators=(',',':'))
def main():
    path=ROOT/'data/acceptance'/APPLY;raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=APPLY_SHA:raise ValueError('Pinned recovery receipt differs')
    applied=json.loads(raw);ids=[t['id'] for t in applied['tasks']]
    original=Path(applied['backup']['path'])
    digest=hashlib.sha256()
    with original.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):digest.update(block)
    if digest.hexdigest()!=applied['backup']['sha256']:raise ValueError('Original backup differs')
    checks=[];old_page_checks=[];tail={}
    with store.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute("SET LOCAL statement_timeout='20s'")
        parent=conn.execute('SELECT * FROM pipeline_queue WHERE id=%s',(applied['parent_harvest_id'],)).fetchone()
        parent_h=conn.execute('SELECT * FROM proceedings_harvests WHERE id=%s',(applied['parent_harvest_id'],)).fetchone()
        tasks=conn.execute('SELECT * FROM pipeline_queue WHERE id=ANY(%s)',(ids,)).fetchall()
        pages=conn.execute('SELECT * FROM proceedings_pages WHERE harvest_id=ANY(%s)',(ids,)).fetchall()
        children=conn.execute('SELECT * FROM pipeline_queue WHERE identity_key=ANY(%s)',(['proceedings:'+tid+':'+ms.digest({}) for tid in ids],)).fetchall()
        child_by_job={r['payload']['job_id']:r for r in children}
        for old in stream_original_pages(original,tail):
            now=conn.execute('SELECT * FROM proceedings_pages WHERE id=%s',(old['id'],)).fetchone()
            old_page_checks.append({'page_id':old['id'],'unchanged':canonical(old)==canonical(now)})
        parent_unchanged=canonical(tail['parent_queue'])==canonical(parent) and canonical(tail['parent_harvest'])==canonical(parent_h)
        expected=[]
        for task in tasks:
            job=task['id'];page_rows=[p for p in pages if p['harvest_id']==job];scope=task['payload']['scope']
            child=child_by_job.get(job);coverage=[p['coverage'] for p in page_rows]
            good,gap=acceptance._proceedings_volume_ledger(coverage)
            if len(page_rows)!=1:raise ValueError('Expected one full original document per reviewed repair')
            page=page_rows[0];info=page['coverage'];proceedings._valid_url(info['endpoint'],'pmlr')
            body=raw_source(info);source={'provider':'pmlr','url':info['endpoint'],'raw_sha256':info['raw_sha256'],'raw_path':info['raw_path']}
            parser={'citeproc':proceedings.parse_citeproc,'bib':proceedings.parse_bib}[info['metadata_format']]
            candidates,unparsed=parser(body,source)
            volume=info['volume_source'];proceedings._valid_url(volume['url'],'pmlr')
            html=raw_source(volume);soup=proceedings._soup(html);description=soup.select_one('meta[name="description"]')
            text=description.get('content','') if description else ''
            match=re.search(r'Published as Volume\s+\d+.*?\bon\s+(\d{1,2})\s+([A-Za-z]+)\s+(20\d{2})',text,re.I)
            online=proceedings._date(match[3],match[2],match[1])[0] if match else None
            if online!=volume.get('online_publication_date'):raise ValueError('Literal original online publication evidence differs')
            for candidate in candidates:
                if online:candidate['metadata']['publication_date']=online;candidate['metadata']['publication_date_precision']='day'
            selected=[c for c in candidates if proceedings._membership(c['metadata'],scope)!='outside_scope']
            outside=[c for c in candidates if proceedings._membership(c['metadata'],scope)=='outside_scope']
            actual=(child or {}).get('payload',{}).get('candidates',[])
            matching=Counter(c['url'] for c in selected)==Counter(c['url'] for c in actual)
            for candidate in actual:
                key,version=ms.identity(candidate);meta=candidate.get('metadata',{})
                stable={k:v for k,v in meta.items() if k not in EXCLUDED}
                expected.append((job,key,version,ms.digest(stable),info['raw_sha256']))
            check={'harvest_id':job,'volume_url':scope['volume_url'],'source_url':info['endpoint'],
              'source_raw_sha256':info['raw_sha256'],'source_document_records':len(candidates),
              'source_parse_failures':len(unparsed),'source_publication_date':online,
              'selected_in_or_uncertain_window':len(selected),'outside_window_retained_in_original_page':len(outside),
              'page_ledger_complete':good,'reparsed_source_total_matches':len(candidates)==info['source_document_paper_count'],
              'all_matching_source_records_handed_off':matching,
              'all_outside_records_retained':Counter(c['url'] for c in outside)==Counter(r['candidate']['url'] for r in page['unmatched_records']),
              'native_normalization_state':(child or {}).get('state'),
              'child_candidate_count':len(actual),'source_date_is_not_arxiv_first_submission':True}
            check['source_passed']=bool(good and not unparsed and check['reparsed_source_total_matches'] and matching and check['all_outside_records_retained'])
            checks.append(check)
        keys=sorted({e[1] for e in expected})
        observed=conn.execute('''SELECT c.candidate_key,v.version_label,v.metadata_hash,o.job_id,o.provenance->'coverage'->>'raw_sha256' source_raw_sha256
          FROM research_candidates c JOIN candidate_observations o ON o.candidate_id=c.id
          JOIN candidate_versions v ON v.id=o.version_id WHERE c.candidate_key=ANY(%s) AND o.job_id=ANY(%s)''',(keys,ids)).fetchall() if keys else []
        observed={(o['job_id'],o['candidate_key'],o['version_label'],o['metadata_hash'],o['source_raw_sha256']) for o in observed}
        missing=[e for e in expected if e not in observed]
    native=acceptance._proceedings();parent_formal=next(r for r in native['inventories'] if r['harvest_id']==applied['parent_harvest_id'])
    doc={'checked_at':store.timestamp(),'read_only':True,'production_mutations':0,'source_raw_reparsed':True,
      'source_checks':checks,'parent_task_and_harvest_unchanged':parent_unchanged,'original_pages_checked':len(old_page_checks),
      'original_pages_changed':[p for p in old_page_checks if not p['unchanged']],
      'matching_records_with_exact_version_source_observation':len(expected)-len(missing),'missing_exact_source_observations':missing,
      'native_parent_manifest':parent_formal,'native_proceedings_passed':native['passed'],
      'applied_receipt':{'path':str(path),'sha256':APPLY_SHA},'original_backup':applied['backup'],
      'boundary':'133 frozen official PMLR volumes, not every AI publication; publication dates are publisher dates and zero filtered records are not missing source documents.'}
    doc['source_verification_passed']=bool(len(checks)==14 and all(c['source_passed'] for c in checks) and parent_unchanged and not doc['original_pages_changed'])
    doc['passed']=bool(doc['source_verification_passed'] and all(c['native_normalization_state']=='completed' for c in checks) and not missing and parent_formal['bounded_manifest_verified'])
    out=ROOT/'data/acceptance'/('pmlr-ledger-recovery-verified-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
    raw=json.dumps(doc,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode('utf-8')
    with out.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
    print(json.dumps({'receipt':str(out),'sha256':hashlib.sha256(raw).hexdigest(),'passed':doc['passed'],'source_verification_passed':doc['source_verification_passed'],'source_document_records':sum(c['source_document_records'] for c in checks),'matching_records':len(expected),'missing_exact_observations':len(missing),'normalization_states':dict(Counter(c['native_normalization_state'] for c in checks)),'parent_manifest_passed':parent_formal['bounded_manifest_verified']},ensure_ascii=False),flush=True)
if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
    main()
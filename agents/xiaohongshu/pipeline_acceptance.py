"""20 REAL production records replay. No fabricated notes and no forbidden browser access.

Saved-body replay is explicitly not fresh live fetching. Metadata-only cases must stay blocked.
External verification, persistence, extraction and candidate upsert are really executed.
"""
import argparse,datetime,json,time
import pg_store as s
import durable_pipeline as p
from psycopg.types.json import Jsonb

def make_manifest():
    chosen=[];seen=set()
    def add(rows,case,limit):
        for r in rows:
            if r['note_id'] in seen:continue
            chosen.append({'note_id':r['note_id'],'case':case});seen.add(r['note_id'])
            limit-=1
            if limit<=0:break
    with s.db() as c:
        add(c.execute('SELECT DISTINCT l.note_id FROM lead_publications lp JOIN strict_lead_candidates l ON l.id=lp.candidate_id ORDER BY l.note_id').fetchall(),'financing_primary_evidence',7)
        for kind in ('product','team','technology'):
            add(c.execute("SELECT a.note_id FROM note_analysis a WHERE EXISTS(SELECT 1 FROM jsonb_array_elements(a.model_result->'claims') x WHERE x->>'kind'=%s AND x->>'company_name' IS NOT NULL) ORDER BY a.value_score DESC NULLS LAST",(kind,)).fetchall(),kind,2)
        add(c.execute("SELECT n.note_id FROM raw_notes n WHERE n.note_id='69bb647f000000002200c990'").fetchall(),'anonymous_company_must_not_invent',1)
        add(c.execute("SELECT n.note_id FROM raw_notes n JOIN discovery_records d USING(note_id) WHERE length(n.body)>0 GROUP BY n.note_id HAVING count(*)>2 ORDER BY count(*) DESC").fetchall(),'repeated_search_discovery',3)
        add(c.execute("SELECT note_id FROM raw_notes WHERE fetch_status='METADATA_ONLY' AND payload->>'title' ~ '(融资|创业|产品|模型)' ORDER BY collected_at DESC").fetchall(),'metadata_only_access_paused',3)
    if len(chosen)!=20:raise RuntimeError('REAL_MANIFEST_SIZE_'+str(len(chosen)))
    return chosen

def run(network=True):
    run_id='acceptance-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S');folder=s.ROOT/'runtime/pipeline-repair'/run_id;folder.mkdir(parents=True)
    manifest=make_manifest();(folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    for item in manifest:
        nid=item['note_id'];checks={};before=None
        with s.db() as c:
            n=c.execute('SELECT * FROM raw_notes WHERE note_id=%s',(nid,)).fetchone()
            discovery=c.execute('SELECT d.*,j.target FROM discovery_records d JOIN collection_jobs j ON j.id=d.job_id WHERE d.note_id=%s LIMIT 1',(nid,)).fetchone()
            if discovery:
                before=c.execute('SELECT count(*) n FROM discovery_records WHERE note_id=%s',(nid,)).fetchone()['n']
                p.persist_discovery(c,{'id':discovery['job_id'],'target':discovery['target']},{'note_id':nid,'url':discovery['url'],'title':discovery['title'],'author_id':discovery['author_id'],'author_name':discovery['author_name']})
                after=c.execute('SELECT count(*) n FROM discovery_records WHERE note_id=%s',(nid,)).fetchone()['n']
                checks['discovery_replay_no_duplicate']=before==after
            checks['persisted']=True;checks['source_url']=n['original_url'];checks['title']=n['payload'].get('title')
            checks['fetch_mode']='saved_legally_obtained_body_replay' if n['body'] else 'not_attempted_browser_paused'
            checks['fetch_status']=n['fetch_status'];checks['live_browser_fetch']=False
            if n['body']:
                p.on_body(c,nid);p.enqueue(c,nid,'EXTRACT',run_id)
            else:
                p.sync_fetch(c)
                checks['metadata_retained_without_facts']=not c.execute('SELECT 1 FROM candidate_events WHERE note_id=%s',(nid,)).fetchone()
                checks['fetch_paused']=bool(c.execute("SELECT 1 FROM pipeline_tasks WHERE note_id=%s AND stage='FETCH' AND status='blocked'",(nid,)).fetchone())
        if n['body']:
            checks['extract']=p.run_local('EXTRACT',nid)
            checks['candidate_upsert']=p.run_local('UPSERT',nid)
            if network:
                # A dedicated test revision requires a real query/read, even if a previous task succeeded.
                with s.db() as c:p.enqueue(c,nid,'VERIFY',run_id)
                from pipeline_verify import verify_one
                checks['verify']=verify_one(nid)
                checks['post_verify_upsert']=p.run_local('UPSERT',nid)
            with s.db() as c:
                checks['candidate_entities']=c.execute('SELECT count(*) n FROM candidate_entities WHERE note_id=%s',(nid,)).fetchone()['n']
                checks['candidate_events']=c.execute('SELECT count(*) n FROM candidate_events WHERE note_id=%s',(nid,)).fetchone()['n']
                checks['invalid_evidence']=c.execute("SELECT count(*) n FROM candidate_events ce JOIN evidence_records e ON e.id=ce.evidence_id JOIN raw_notes n ON n.note_id=ce.note_id WHERE ce.note_id=%s AND (e.char_start IS NULL OR substring(n.body from e.char_start+1 for e.char_end-e.char_start)<>e.quote)",(nid,)).fetchone()['n']
        checks['case']=item['case'];checks['end_to_end_live_fetch_passed']=False
        with s.db() as c:c.execute('INSERT INTO pipeline_acceptance(run_id,note_id,case_type,result) VALUES(%s,%s,%s,%s)',(run_id,nid,item['case'],Jsonb(checks)))
        (folder/(nid+'.json')).write_text(json.dumps(checks,ensure_ascii=False,default=str,indent=2),encoding='utf-8')
        print(json.dumps({'note_id':nid,'case':item['case'],'fetch_mode':checks['fetch_mode'],'candidate_events':checks.get('candidate_events'),'verify':checks.get('verify')},ensure_ascii=False),flush=True)
    print('Real-record replay complete: '+str(folder),flush=True)
    return folder

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--no-network',action='store_true');args=a.parse_args();run(not args.no_network)

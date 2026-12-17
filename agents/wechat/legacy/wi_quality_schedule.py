"""Persist only new entity/funding context after the current quality batch ends.

Raw records and prior quality snapshots are immutable inputs. Incremental jobs
use the same verification worker/limits as a full run; this scheduler does not
perform searches, clear holds, or claim that fields are verified.
"""
from __future__ import annotations
import hashlib
import json
from datetime import datetime, timezone
import wi_db as db

VERSION='quality-incremental-scheduler-1.0'
WAITING={'queued','running','retry_wait','quota_exhausted','rate_limited','auth_required','blocked','needs_login','paused_budget'}


def _json(value):return db.Jsonb(json.loads(json.dumps(value,ensure_ascii=False,default=str)))


def _hash(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()


def context_signature(record_type,context):
    """Exclude operational timestamps/current-page navigation from change keys."""
    if record_type=='company':
        raw=context.get('raw_company',{})
        base={key:raw.get(key) for key in ('id','name','data')}
        rows=context.get('contexts',[])
        facts=sorted([{key:r.get(key) for key in ('fact_id','article_id','article_version','field','value','quote')}
                      for r in rows],key=lambda r:str(r.get('fact_id')))
    else:
        raw=context.get('raw_event',{})
        base={key:raw.get(key) for key in ('id','company_name','round','amount_original','currency','data','evidence_group')}
        rows=context.get('raw_fact_refs',[])
        facts=sorted([{key:r.get(key) for key in ('id','article_id','article_version','value','quote')}
                      for r in rows],key=lambda r:str(r.get('id')))
    return _hash({'raw':base,'facts':facts})


def _contexts(conn,name):
    # Keep the full-batch query shape so a first unchanged scan does not create
    # spurious runs from a different context limit/ordering or relevance guess.
    return conn.execute('''SELECT f.id AS fact_id,f.quote,f.field,f.value,f.article_id,f.article_version,
        f.document->>'source_url' AS source_url,a.url AS current_url,a.title,a.document->'links' AS links
        FROM facts f LEFT JOIN articles a ON a.id=f.article_id WHERE f.entity_name=%s
        ORDER BY f.extracted_at DESC LIMIT 20''',(name,)).fetchall()


def _insert_claim(conn,rid,kind,rawid,field,raw,proposed,subject,context):
    cid=db.uid()
    conn.execute('''INSERT INTO verification_claims(id,run_id,record_type,raw_record_id,field,raw_value,
        proposed_value,subject_name,context) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (cid,rid,kind,rawid,field,_json(raw),_json(proposed),subject,_json(context)))
    return cid


def schedule_quality_incremental():
    """Idempotent local dispatch only; no current-batch network work is preempted."""
    from wi_entities import assess_entity,funding_claims
    import wi_verification as verify
    with db.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('wi:quality-incremental-schedule'))")
        parent=conn.execute("SELECT * FROM quality_runs WHERE COALESCE(parameters->>'purpose','')<>'industry_citation_read' ORDER BY started_at DESC,id DESC LIMIT 1").fetchone()
        if not parent:return {'queued':0,'reason':'initial_quality_batch_not_started','network_requests':0}
        if parent['status'] in ('RUNNING','BLOCKED'):
            return {'queued':0,'reason':'current_quality_batch_not_finished','network_requests':0}
        waiting=conn.execute("""SELECT count(*) AS n FROM jobs WHERE kind IN ('quality_entity','quality_funding')
            AND status=ANY(%s)""",(list(WAITING),)).fetchone()['n']
        if waiting:return {'queued':0,'reason':'current_quality_batch_still_pending','pending_jobs':waiting,'network_requests':0}
        snapshots=conn.execute('''SELECT DISTINCT ON (v.record_type,v.raw_record_id)
            v.record_type,v.raw_record_id,v.context FROM verification_claims v JOIN quality_runs r ON r.id=v.run_id
            ORDER BY v.record_type,v.raw_record_id,r.started_at DESC,r.id DESC,v.created_at''').fetchall()
        observed={(r['record_type'],r['raw_record_id']):context_signature(r['record_type'],r['context']) for r in snapshots}
        changed=[];contexts={}
        for company in conn.execute('SELECT * FROM companies ORDER BY created_at,id').fetchall():
            context={'raw_company':company,'contexts':_contexts(conn,company['name'])}
            contexts[company['name']]=context['contexts']
            sig=context_signature('company',context)
            if observed.get(('company',company['id']))!=sig:changed.append(('company',company,context,sig))
        for event in conn.execute('SELECT * FROM funding_events ORDER BY created_at,id').fetchall():
            matching=conn.execute("SELECT id,quote,article_id,article_version,value,document FROM facts WHERE field='funding_event' AND entity_name=%s ORDER BY extracted_at",(event['company_name'],)).fetchall()
            linked=[f for f in matching if f['document'].get('evidence_group')==event['evidence_group'] or hashlib.sha256(f['quote'].encode()).hexdigest()==event['evidence_group']]
            raw={**(event.get('data') or {}),'company_name':event['company_name']}
            for field in ('round','amount_original','currency'):
                if not raw.get(field):raw[field]=event.get(field)
            context={'raw_event':event,'event':raw,'contexts':contexts.get(event['company_name']) or _contexts(conn,event['company_name']),
                     'raw_fact_ids':[f['id'] for f in linked],'raw_fact_refs':linked,'original_evidence_group':event['evidence_group']}
            sig=context_signature('funding',context)
            if observed.get(('funding',event['id']))!=sig:changed.append(('funding',event,context,sig))
        if not changed:return {'queued':0,'reason':'no_new_raw_records_or_context_versions','network_requests':0}
        root_id=parent['parameters'].get('root_run_id') or parent['parameters'].get('parent_run_id') or parent['id']
        trigger=_hash([(kind,row['id'],sig) for kind,row,context,sig in changed])
        rid=_hash([root_id,trigger])[:32]
        if conn.execute('SELECT id FROM quality_runs WHERE id=%s',(rid,)).fetchone():
            return {'queued':0,'reason':'same_snapshot_already_dispatched','run_id':rid,'network_requests':0}
        company_ids=[row['id'] for kind,row,_,_ in changed if kind=='company']
        funding_ids=[row['id'] for kind,row,_,_ in changed if kind=='funding']
        parameters={'run_kind':'INCREMENTAL','parent_run_id':parent['id'],'root_run_id':root_id,
            'trigger_signature':trigger,'raw_company_ids':company_ids,'raw_funding_event_ids':funding_ids,
            'raw_preservation':'append_only_trusted_projection','old_frozen_scope_unchanged':True,
            'scheduler_version':VERSION}
        conn.execute('''INSERT INTO quality_runs(id,agent_version,scope_version,window_start,window_end,counts,parameters)
            VALUES(%s,%s,%s,%s,%s,%s,%s)''',(rid,verify.VERSION,parent.get('scope_version'),parent['window_start'],
                datetime.now(timezone.utc),_json({'raw_companies':len(company_ids),'raw_funding_events':len(funding_ids)}),_json(parameters)))
        jobs=[]
        for kind,row,context,sig in changed:
            if kind=='company':
                assessment=assess_entity(row['name'],context['contexts'])
                normalized=assessment.get('normalized_name') or row['name'];context['assessment']=assessment
                conn.execute('''INSERT INTO entity_assessments(id,run_id,raw_company_id,raw_name,normalized_name,
                    entity_type,status,assessment,confidence) VALUES(%s,%s,%s,%s,%s,%s,'LOCALLY_REVIEWED',%s,%s)''',
                    (db.uid(),rid,row['id'],row['name'],normalized,assessment['entity_type'],_json(assessment),assessment['confidence']))
                ids=[]
                for field in ('identity','canonical_name','website','ai_relevance','founders','core_product'):
                    raw=row['name'] if field in ('identity','canonical_name') else row['data'].get(field)
                    ids.append(_insert_claim(conn,rid,kind,row['id'],field,raw,normalized if field in ('identity','canonical_name') else raw,normalized,context))
            else:
                context['local_funding_review']=funding_claims(context['event'],contexts=context['contexts'])
                ids=[_insert_claim(conn,rid,kind,row['id'],field,context['event'].get(field),context['event'].get(field),row['company_name'],context)
                     for field in ('company_name','round','amount_original','currency','investors','event_date')]
                conn.execute('''INSERT INTO verified_funding_events(id,run_id,raw_funding_event_id,raw_group_refs,status)
                    VALUES(%s,%s,%s,%s,'UNVERIFIED')''',(db.uid(),rid,row['id'],_json(context['raw_fact_ids'])))
            jid=db.uid();payload={'run_id':rid,'record_type':kind,'raw_record_id':row['id'],'claim_ids':ids,
                                 'channel_id':'verification_search','source_context_signature':sig}
            conn.execute('''INSERT INTO jobs(id,kind,payload,dedupe_key) VALUES(%s,%s,%s,%s)''',
                         (jid,'quality_entity' if kind=='company' else 'quality_funding',_json(payload),'quality-increment:'+rid+':'+kind+':'+row['id']))
            jobs.append(jid)
        conn.execute("INSERT INTO logs(level,message,details) VALUES('info',%s,%s)",
            ('新文章上下文/原始记录已进入持久增量核验队列，未改旧核验与原始值',_json({'run_id':rid,'root_run_id':root_id,'jobs':len(jobs),'scheduler_version':VERSION})))
        return {'queued':len(jobs),'run_id':rid,'root_run_id':root_id,'company_ids':company_ids,
                'funding_ids':funding_ids,'network_requests':0,'raw_records_changed':0}

"""Six durable stages. Raw retention and candidate admission never require fact verification.

Existing browser is the only XHS reader. This module does not access XHS directly.
Public web checks are independent of browser restrictions and model inference.
"""
import datetime, hashlib, json, re, time, uuid, contextlib
from urllib.parse import urlsplit, urlunsplit
import pg_store as s
from psycopg.types.json import Jsonb

STAGES = ('SEARCH','PERSIST','FETCH','EXTRACT','VERIFY','UPSERT')
def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()

def policy():
    return json.loads((s.ROOT/'pipeline-policy.json').read_text(encoding='utf-8-sig'))

def canonical_note(note_id, url):
    u=urlsplit(url or '')
    if u.scheme!='https' or (u.hostname or '').lower() not in ('xiaohongshu.com','www.xiaohongshu.com','xhslink.com'):
        raise ValueError('UNPROVEN_NOTE_URL')
    from note_identifiers import note_id_from_url
    proven=note_id_from_url(url)
    if proven:
        if note_id and note_id!=proven:raise ValueError('NOTE_ID_URL_MISMATCH')
        return proven,'https://www.xiaohongshu.com/explore/'+proven
    if note_id and re.fullmatch('[a-f0-9]{24}',note_id):return note_id,'https://www.xiaohongshu.com/explore/'+note_id
    # A stable public URL can retain a discovery even when no note id is exposed.
    stable=urlunsplit((u.scheme,u.netloc,u.path.rstrip('/'),'',''))
    if not u.path.strip('/'):raise ValueError('NOTE_URL_REQUIRED')
    return 'url:'+digest(stable),stable

def enqueue(c,nid,stage,revision,status='queued',outcome=None,provenance='live'):
    return c.execute('''INSERT INTO pipeline_tasks(note_id,stage,revision,status,outcome,provenance,finished_at)
      VALUES(%s,%s,%s,%s,%s,%s,CASE WHEN %s='succeeded' THEN now() END)
      ON CONFLICT(note_id,stage,revision) DO NOTHING RETURNING id''',
      (nid,stage,revision,status,outcome,provenance,status)).fetchone()

def persist_discovery(c,job,item,rank=None):
    nid,canonical=canonical_note(item.get('note_id'),item.get('url'))
    payload={'note_id':nid,'original_url':item['url'],'title':item.get('title'),
             'author_id':item.get('author_id'),'author_nickname':item.get('author_name'),
             'discovery_keyword':job['target'],'source':'dedicated_browser_search_dom',
             'media_policy':'text_only','body':None,'publication_time_status':'unknown'}
    c.execute('''INSERT INTO raw_notes(note_id,original_url,body_status,media_status,payload,content_hash,canonical_url)
      VALUES(%s,%s,'missing','not_collected_text_only',%s,%s,%s) ON CONFLICT DO NOTHING''',
      (nid,item['url'],Jsonb(payload),digest(payload),canonical))
    c.execute('''INSERT INTO discovery_records(job_id,note_id,url,title,author_id,author_name,search_result_rank)
      VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(job_id,note_id) DO UPDATE
      SET author_name=coalesce(discovery_records.author_name,excluded.author_name),
      search_result_rank=coalesce(discovery_records.search_result_rank,excluded.search_result_rank)''',
      (job['id'],nid,item['url'],item.get('title'),item.get('author_id'),item.get('author_name'),rank))
    if not c.execute('SELECT 1 FROM raw_notes WHERE note_id=%s',(nid,)).fetchone():raise RuntimeError('PERSIST_NOT_COMMITTED')
    for stage in ('SEARCH','PERSIST'):enqueue(c,nid,stage,'discovery-v1','succeeded','observed_and_persisted')
    enqueue(c,nid,'FETCH','fetch-v1')
    return nid

def on_body(c,nid):
    n=c.execute('SELECT * FROM raw_notes WHERE note_id=%s',(nid,)).fetchone()
    if not n or not n['body']:return
    status='PARTIAL_TEXT' if n['payload'].get('body_status') in ('partial','partial_text') else 'FULL_TEXT'
    c.execute('UPDATE raw_notes SET fetch_status=%s,fetch_error=NULL,fetched_at=coalesce(fetched_at,now()) WHERE note_id=%s',(status,nid))
    enqueue(c,nid,'FETCH','fetch-v1','succeeded',status)
    c.execute("UPDATE pipeline_tasks SET status='succeeded',outcome=%s,error=NULL,finished_at=now(),lease_until=NULL WHERE note_id=%s AND stage='FETCH'",(status,nid))
    enqueue(c,nid,'EXTRACT',n['content_hash'])
    # Commit independent industry work in the same transaction as the body.
    # Waiting for a later worker scan left newly fetched articles temporarily orphaned.
    from research_channel import seed
    seed(c,note_id=nid)

def recover_discoveries(c):
    # Replay proven stored search observations, not synthetic notes or new searches.
    count=c.execute('''WITH d AS (SELECT DISTINCT ON(note_id) * FROM discovery_records
        WHERE note_id ~ '^[a-f0-9]{24}$' AND url ~ '^https://www[.]xiaohongshu[.]com/(explore|search_result|user/profile)/'
        AND substring(url from '/([a-f0-9]{24})(?:[?]|$)')=note_id
        ORDER BY note_id,observed_at DESC)
      INSERT INTO raw_notes(note_id,original_url,body_status,media_status,payload,content_hash,collected_at,canonical_url)
      SELECT note_id,url,'missing','not_collected_text_only',
       jsonb_build_object('note_id',note_id,'title',title,'author_id',author_id,'author_nickname',author_name,'original_url',url,'source','recovered_discovery_records','media_policy','text_only'),
       encode(sha256(convert_to(note_id||url||coalesce(title,''),'UTF8')),'hex'),observed_at,'https://www.xiaohongshu.com/explore/'||note_id FROM d
      ON CONFLICT DO NOTHING RETURNING note_id''').fetchall()
    for stage in ('SEARCH','PERSIST'):
        c.execute('''INSERT INTO pipeline_tasks(note_id,stage,revision,status,outcome,provenance,created_at,finished_at)
          SELECT n.note_id,%s,'discovery-v1','succeeded','recovered_durable_observation','historical_recovery',min(d.observed_at),now()
          FROM raw_notes n JOIN discovery_records d USING(note_id) GROUP BY n.note_id ON CONFLICT DO NOTHING''',(stage,))
    c.execute('''INSERT INTO pipeline_tasks(note_id,stage,revision,status,outcome,provenance)
      SELECT note_id,'FETCH','fetch-v1',CASE WHEN length(coalesce(body,''))>0 THEN 'succeeded' ELSE 'queued' END,
       CASE WHEN length(coalesce(body,''))>0 THEN fetch_status ELSE 'awaiting_browser' END,'historical_recovery'
      FROM raw_notes ON CONFLICT DO NOTHING''')
    c.execute('''INSERT INTO pipeline_tasks(note_id,stage,revision,provenance)
      SELECT note_id,'EXTRACT',content_hash,'historical_recovery' FROM raw_notes WHERE length(coalesce(body,''))>0
      ON CONFLICT DO NOTHING''')
    # Bridge pending browser jobs. Metadata stubs must not suppress detail jobs.
    c.execute('''INSERT INTO collection_jobs(id,scope_id,kind,target,task_key,cursor)
      SELECT gen_random_uuid(),'scope-20250101-v1','detail',n.original_url,'note:'||n.note_id,
      jsonb_build_object('pipeline_note_id',n.note_id,'author_id',n.payload->>'author_id')
      FROM raw_notes n WHERE n.fetch_status='METADATA_ONLY' AND NOT EXISTS
      (SELECT 1 FROM collection_jobs j WHERE j.kind='detail' AND (j.task_key='note:'||n.note_id OR j.target=n.original_url)) ON CONFLICT DO NOTHING''')
    return len(count)

def proof(c,nid,quote,body):
    if not isinstance(quote,str) or len(quote)<4 or quote not in body:raise ValueError('EXACT_BODY_EVIDENCE_REQUIRED')
    row=c.execute("SELECT id FROM evidence_records WHERE note_id=%s AND locator='body' AND quote=%s LIMIT 1",(nid,quote)).fetchone()
    if row:return row['id']
    eid=uuid.uuid4();pos=body.index(quote)
    c.execute("INSERT INTO evidence_records(id,note_id,locator,quote,char_start,char_end) VALUES(%s,%s,'body',%s,%s,%s)",(eid,nid,quote,pos,pos+len(quote)))
    return eid

def clean_fields(fields,quote):
    capital_only=bool(re.search(r'注册资本|注册资金',quote)) and not re.search(r'完成.{0,30}融资|融资金额|融资额|募集资金|raised',quote,re.I)
    result={}
    for key,value in (fields or {}).items():
        if capital_only and key in ('amount_text','currency'):continue
        if key=='founder' and isinstance(value,str) and len(value.strip())<2:continue
        if key=='status':
            result[key]='unknown' if capital_only else value if value in ('completed_claim','fundraising','planned','intent','rumor','negated','opinion','unknown') else 'unknown'
        elif isinstance(value,str) and value and value in quote:result[key]=value
        elif isinstance(value,list):result[key]=[v for v in value if isinstance(v,str) and v and v in quote]
    if not result.get('investor_roles'):
        roles=[]
        for inv in result.get('investors',[]):
            m=re.search(re.escape(inv)+r'\s*(?:联合|共同|独家|本轮)?(?:领投|跟投)',quote)
            if m:roles.append(m[0])
        if roles:result['investor_roles']=roles
    return result

def field_positions(c,nid,claim_id,fields,quote,eid,body):
    base=body.index(quote)
    for key,value in fields.items():
        values=value if isinstance(value,list) else [value]
        for item in values:
            if not isinstance(item,str) or not item:continue
            if key=='status':start,end,basis=base,base+len(quote),'model_assertion_classification_not_verified'
            elif item in quote:
                start=base+quote.index(item);end=start+len(item);basis='literal_unverified'
            else:continue
            c.execute('''INSERT INTO candidate_field_evidence(claim_id,note_id,field,value,evidence_id,char_start,char_end,basis)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',(claim_id,nid,key,item,eid,start,end,basis))

def supplement_claim_fields(old,new):
    effective=dict(old);conflicts={}
    for key,value in new.items():
        if value in (None,'',[], 'unknown'):continue
        if effective.get(key) in (None,'',[],'unknown'):effective[key]=value
        elif effective[key]!=value:conflicts[key]={'old':effective[key],'proposed':value}
    return effective,conflicts

def extract_saved(c,n):
    import importlib,entity_gate
    name_gate=importlib.reload(entity_gate).name_gate
    a=c.execute('SELECT * FROM note_analysis WHERE note_id=%s',(n['note_id'],)).fetchone()
    result=(a or {}).get('model_result') or {}
    if not result or result.get('review_stage')=='screen':return {'defer':'awaiting_model_deep_extraction'}
    call=c.execute("SELECT id FROM model_calls WHERE status='completed' AND finished_at=%s AND note_ids ? %s ORDER BY finished_at DESC LIMIT 1",(a['extracted_at'],n['note_id'])).fetchone()
    body=n['body'] or '';nid=n['note_id'];entities=events=rejected=0
    if result.get('category') in ('tutorial','generic_finance','unrelated'):
        enqueue(c,nid,'VERIFY',n['content_hash'])
        enqueue(c,nid,'UPSERT',n['content_hash'])
        return {'entities':0,'events':0,'excluded_category':result.get('category')}
    for co in result.get('companies',[]):
        name=co.get('name');q=co.get('quote')
        if name_gate(name) or not isinstance(q,str) or q not in body or name not in q:
            rejected+=1;continue
        eid=proof(c,nid,q,body);key=digest([nid,name,q]);etype=co.get('entity_type','unknown')
        c.execute('''INSERT INTO candidate_entities(id,note_id,entity_key,name,entity_type,sector,evidence_id,details)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(entity_key) DO NOTHING''',
          (uuid.uuid4(),nid,key,name,etype,co.get('sector'),eid,Jsonb({'origin':'saved_model_result','aliases_claimed':co.get('aliases',[]),'identity':'candidate_not_legal_identity'})))
        entities+=1
    for claim in result.get('claims',[]):
        q=claim.get('quote');kind=claim.get('kind')
        if not isinstance(q,str) or len(q)<6 or q not in body or kind not in ('funding','team','product','technology','commercialization','viewpoint'):
            rejected+=1;continue
        subject=claim.get('company_name')
        if subject and (name_gate(subject) or subject not in q):subject=None
        eid=proof(c,nid,q,body);fields=clean_fields(claim.get('fields'),q);key=digest([nid,kind,subject,q])
        # Reuse existing exact claim evidence where available; don't duplicate legacy rows.
        old=c.execute('SELECT id FROM structured_claims WHERE note_id=%s AND kind=%s AND quote=%s LIMIT 1',(nid,kind,q)).fetchone()
        cid=old['id'] if old else uuid.uuid4()
        if not old:
            c.execute('INSERT INTO structured_claims(id,claim_key,note_id,kind,fields,quote,evidence_id,model_call_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',(cid,key,nid,kind,Jsonb(fields),q,eid,call['id'] if call else None))
        previous=c.execute('SELECT * FROM candidate_events WHERE claim_id=%s',(cid,)).fetchone()
        if previous:
            if not previous['subject'] and subject:
                c.execute("INSERT INTO pipeline_changes(note_id,entity_type,entity_id,old_value,new_value,reason) VALUES(%s,'candidate_event',%s,%s,%s,'fill previously missing subject from exact body quote; identity remains unverified')",(nid,str(previous['id']),Jsonb({'subject':None}),Jsonb({'subject':subject})))
                c.execute('UPDATE candidate_events SET subject=%s WHERE id=%s',(subject,previous['id']))
            effective,conflicts=supplement_claim_fields(previous['fields'],fields)
            if effective!=previous['fields'] or conflicts:
                c.execute("INSERT INTO pipeline_changes(note_id,entity_type,entity_id,old_value,new_value,reason) VALUES(%s,'candidate_event',%s,%s,%s,'supplement missing exact-quote fields; conflicting proposals retained for review, never overwrite existing values')",(nid,str(previous['id']),Jsonb(previous['fields']),Jsonb({'effective_fields':effective,'conflicting_proposals':conflicts})))
                c.execute("UPDATE candidate_events SET fields=%s,verification_status=%s WHERE id=%s",(Jsonb(effective),'CONFLICTED' if conflicts else 'UNVERIFIED',previous['id']))
            fields=effective
        c.execute('''INSERT INTO candidate_events(id,note_id,claim_id,subject,kind,fields,evidence_id)
           VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(claim_id) DO NOTHING''',(uuid.uuid4(),nid,cid,subject,kind,Jsonb(fields),eid));events+=1
        field_positions(c,nid,cid,fields,q,eid,body)
        if subject and not c.execute('SELECT 1 FROM candidate_entities WHERE note_id=%s AND name=%s',(nid,subject)).fetchone():
            c.execute('INSERT INTO candidate_entities(id,note_id,entity_key,name,entity_type,evidence_id) VALUES(%s,%s,%s,%s,\'unknown\',%s) ON CONFLICT DO NOTHING',(uuid.uuid4(),nid,digest([nid,subject,q]),subject,eid));entities+=1
    facts=c.execute('SELECT subject,kind,fields,evidence_id FROM candidate_events WHERE note_id=%s ORDER BY id',(nid,)).fetchall()
    entities_state=c.execute('SELECT name,entity_type,evidence_id FROM candidate_entities WHERE note_id=%s ORDER BY id',(nid,)).fetchall()
    downstream=n['content_hash']+':facts:'+digest([facts,entities_state])
    enqueue(c,nid,'VERIFY',downstream)
    # Candidate upsert can proceed before network verification finishes. Later verify requeues it.
    enqueue(c,nid,'UPSERT',downstream)
    return {'entities':entities,'events':events,'rejected_invalid_evidence':rejected}

def candidate_company(c,entity):
    from identity import normalize_name
    key=normalize_name(entity['name'])
    c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('candidate:'+key,))
    # Only exact normalized names or explicitly verified aliases; no fuzzy cross-entity merge.
    rows=c.execute('''SELECT co.id,co.name,array_agg(a.alias) FILTER(WHERE a.alias IS NOT NULL) aliases
       FROM companies co LEFT JOIN company_aliases a ON a.company_id=co.id AND a.verified
       WHERE co.merged_into IS NULL AND co.status NOT IN ('extraction_rejected','non_company','identity_review_required')
       GROUP BY co.id''').fetchall()
    rows=[r for r in rows if normalize_name(r['name'])==key or any(normalize_name(alias)==key for alias in r['aliases'] or [])]
    if len(rows)==1:return rows[0]['id']
    if len(rows)>1:return None
    if entity['entity_type'] not in ('startup_company','unregistered_project'):
        named_event=c.execute("SELECT 1 FROM candidate_events WHERE note_id=%s AND subject=%s AND kind IN ('funding','team') LIMIT 1",(entity['note_id'],entity['name'])).fetchone()
        if not named_event:return None # Products/unknown entities stay in entity candidates, not company facts.
    cid=uuid.uuid4()
    c.execute("INSERT INTO companies(id,name,sector,status) VALUES(%s,%s,%s,'candidate')",(cid,entity['name'],entity['sector']))
    c.execute('INSERT INTO company_aliases(company_id,alias,verified) VALUES(%s,%s,false)',(cid,entity['name']))
    c.execute('INSERT INTO pipeline_changes(note_id,entity_type,entity_id,new_value,reason) VALUES(%s,\'company\',%s,%s,\'candidate from exact body evidence, identity unverified\')',(entity['note_id'],str(cid),Jsonb({'name':entity['name'],'evidence_id':str(entity['evidence_id'])})))
    return cid

def upsert_candidates(c,n):
    linked=0;nid=n['note_id']
    for en in c.execute('SELECT * FROM candidate_entities WHERE note_id=%s',(nid,)).fetchall():
        if en['entity_type'] in ('investor','media','established_company','person'):continue
        cid=en['company_id'] or candidate_company(c,en)
        if not cid:continue
        c.execute('UPDATE candidate_entities SET company_id=%s WHERE id=%s',(cid,en['id']))
        quote=c.execute('SELECT quote FROM evidence_records WHERE id=%s',(en['evidence_id'],)).fetchone()['quote']
        c.execute('INSERT INTO note_company_mentions(note_id,company_id,quote) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',(nid,cid,quote))
        c.execute('UPDATE candidate_events SET company_id=%s WHERE note_id=%s AND subject=%s',(cid,nid,en['name']));linked+=1
    c.execute('UPDATE structured_claims sc SET company_id=ce.company_id FROM candidate_events ce WHERE ce.claim_id=sc.id AND ce.note_id=%s AND ce.company_id IS NOT NULL',(nid,))
    for ev in c.execute('SELECT ce.*,e.quote FROM candidate_events ce JOIN evidence_records e ON e.id=ce.evidence_id WHERE ce.note_id=%s',(nid,)).fetchall():
        fields=ev['fields'];group=None
        # Only link cross-note financing when exact date/round/amount and company are present.
        if ev['company_id'] and ev['kind']=='funding' and all(fields.get(k) for k in ('round','amount_text','event_date_text')) and re.search(r'20\d{2}[-年/.]\d{1,2}[-月/.]\d{1,2}',fields['event_date_text']):
            group=digest([str(ev['company_id']),ev['kind'],fields.get('status'),fields.get('round'),fields.get('amount_text'),fields.get('currency'),fields['event_date_text']])
        pub=c.execute('''SELECT lp.investment_event_id AS event_id FROM lead_publications lp JOIN strict_lead_candidates l ON l.id=lp.candidate_id
          WHERE l.note_id=%s AND l.quote=%s AND l.kind=%s LIMIT 1''',(nid,ev['quote'],ev['kind'])).fetchone()
        c.execute('UPDATE candidate_events SET event_group=coalesce(%s,event_group),formal_event_id=coalesce(%s,formal_event_id) WHERE id=%s',(group,pub['event_id'] if pub else None,ev['id']))
        if pub and pub['event_id']:c.execute("UPDATE candidate_events SET event_group=%s WHERE id=%s",('formal:'+str(pub['event_id']),ev['id']))
    return {'linked_candidate_entities':linked}

def claim_task(stage,note_id=None):
    with s.db() as c:
        c.execute("UPDATE pipeline_tasks SET status='queued',error='lease_expired',lease_until=NULL WHERE stage=%s AND status='running' AND lease_until<now()",(stage,))
        t=c.execute('''SELECT t.* FROM pipeline_tasks t WHERE stage=%s AND status IN ('queued','deferred') AND next_run<=now()
          AND (%s::text IS NULL OR note_id=%s) ORDER BY attempts,created_at,id FOR UPDATE SKIP LOCKED LIMIT 1''',(stage,note_id,note_id)).fetchone()
        if not t:return None
        c.execute("UPDATE pipeline_tasks SET status='running',attempts=attempts+1,started_at=now(),lease_until=now()+interval '10 minutes' WHERE id=%s",(t['id'],))
        attempt=c.execute("INSERT INTO pipeline_attempts(task_id,status) VALUES(%s,'running') RETURNING id",(t['id'],)).fetchone()['id']
        return t,attempt

def finish(c,t,aid,result):
    defer=result.get('defer');state='waiting_model' if defer=='awaiting_model_deep_extraction' else 'deferred' if defer else 'succeeded'
    c.execute("UPDATE pipeline_tasks SET status=%s,outcome=%s,error=NULL,finished_at=CASE WHEN %s THEN NULL ELSE now() END,lease_until=NULL,next_run=now()+interval '5 minutes' WHERE id=%s",(state,defer or result.get('conclusion') or 'processed',bool(defer),t['id']))
    c.execute('UPDATE pipeline_attempts SET status=%s,finished_at=now(),details=%s WHERE id=%s',(state,Jsonb(result),aid))

def run_local(stage,note_id=None):
    item=claim_task(stage,note_id)
    if not item:return None
    t,aid=item
    try:
        with s.db() as c:
            n=c.execute('SELECT * FROM raw_notes WHERE note_id=%s',(t['note_id'],)).fetchone()
            result=extract_saved(c,n) if stage=='EXTRACT' else upsert_candidates(c,n)
            finish(c,t,aid,result)
        return {'note_id':t['note_id'],'stage':stage,**result}
    except Exception as e:
        fail(t,aid,e);return {'stage':stage,'error':type(e).__name__+':'+str(e)[:200]}

def fail(t,aid,e):
    error=type(e).__name__+':'+str(e)[:500]
    with s.db() as c:
        state='failed' if t['attempts']>=2 else 'deferred'
        c.execute("UPDATE pipeline_tasks SET status=%s,error=%s,lease_until=NULL,next_run=now()+interval '10 minutes' WHERE id=%s",(state,error,t['id']))
        c.execute("UPDATE pipeline_attempts SET status='failed',error=%s,finished_at=now() WHERE id=%s",(error,aid))

def pressure(c):
    p=policy();counts={r['stage']:r['n'] for r in c.execute("SELECT stage,count(*) n FROM pipeline_tasks WHERE status IN ('queued','deferred','running','blocked','waiting_model') GROUP BY stage")}
    reasons=[stage for stage in ('FETCH','EXTRACT','VERIFY') if counts.get(stage,0)>p[stage.lower()+'_backlog_limit']]
    return {'pause_discovery':bool(reasons),'reasons':reasons,'pending':counts}

def sync_fetch(c):
    c.execute("UPDATE pipeline_tasks t SET status='queued',next_run=now(),error=NULL FROM note_analysis a WHERE t.note_id=a.note_id AND t.stage='EXTRACT' AND t.status IN ('waiting_model','deferred') AND t.outcome='awaiting_model_deep_extraction' AND a.model_result IS NOT NULL AND a.model_result->>'review_stage' IS DISTINCT FROM 'screen'")
    # Browser latch affects access tasks only. Saved body queues remain independent.
    blocked=c.execute("SELECT reason FROM browser_state WHERE id=1 AND status IN ('blocked','login_required')").fetchone()
    if blocked:
        c.execute("UPDATE pipeline_tasks SET status='blocked',outcome='awaiting_user_verification',error=%s WHERE stage='FETCH' AND status IN ('queued','deferred')",(blocked['reason'],))
    else:
        c.execute("UPDATE pipeline_tasks SET status='queued',error=NULL WHERE stage='FETCH' AND status='blocked' AND outcome='awaiting_user_verification'")
    c.execute('''UPDATE pipeline_tasks t SET status='succeeded',outcome=n.fetch_status,error=NULL,finished_at=coalesce(t.finished_at,n.fetched_at),lease_until=NULL
       FROM raw_notes n WHERE t.note_id=n.note_id AND t.stage='FETCH' AND length(coalesce(n.body,''))>0 AND t.status<>'succeeded' ''')
    # Only an actually attempted restricted note gets ACCESS_RESTRICTED; queued notes remain METADATA_ONLY.
    c.execute('''UPDATE raw_notes n SET fetch_status=CASE WHEN j.status='blocked' THEN 'ACCESS_RESTRICTED' ELSE 'FETCH_FAILED' END,fetch_error=j.blocked_reason
      FROM collection_jobs j WHERE j.kind='detail' AND j.status IN ('blocked','failed') AND n.fetch_status<>'FULL_TEXT'
      AND j.task_key='note:'||n.note_id''')
    c.execute("UPDATE pipeline_tasks t SET status='failed',outcome='FETCH_FAILED',error=n.fetch_error,finished_at=coalesce(t.finished_at,now()) FROM raw_notes n WHERE t.note_id=n.note_id AND t.stage='FETCH' AND n.fetch_status='FETCH_FAILED' AND t.status<>'running'")

def metrics(connection=None):
    with (contextlib.nullcontext(connection) if connection else s.db()) as c:
        stages=c.execute('''SELECT stage,count(*) input,count(distinct note_id) unique_notes,count(distinct note_id) FILTER(WHERE status='succeeded') unique_succeeded,
          count(distinct note_id) FILTER(WHERE status NOT IN ('succeeded','failed')) unique_pending,count(*) FILTER(WHERE status='succeeded') success,
          count(*) FILTER(WHERE status='failed') failed,count(*) FILTER(WHERE status NOT IN ('succeeded','failed')) pending
          FROM pipeline_tasks GROUP BY stage''').fetchall()
        timing={r['stage']:r for r in c.execute('''SELECT t.stage,avg(extract(epoch from a.finished_at-a.started_at)) avg_seconds,
          count(*) attempts,count(*) FILTER(WHERE a.status='failed') failed_attempts FROM pipeline_attempts a JOIN pipeline_tasks t ON t.id=a.task_id GROUP BY 1''')}
        for r in stages:r.update(timing.get(r['stage'],{'avg_seconds':None,'attempts':0,'failed_attempts':0}))
        counts={t:c.execute('SELECT count(*) n FROM '+t).fetchone()['n'] for t in ('raw_notes','discovery_records','candidate_entities','candidate_events','companies','pipeline_verifications')}
        counts.update(c.execute('''SELECT count(*) FILTER(WHERE fetch_status='FULL_TEXT') full_text,count(*) FILTER(WHERE fetch_status='PARTIAL_TEXT') partial_text,count(*) FILTER(WHERE fetch_status='FETCH_FAILED') fetch_failed,
          count(*) FILTER(WHERE fetch_status='METADATA_ONLY') metadata_only,count(*) FILTER(WHERE fetch_status='ACCESS_RESTRICTED') access_restricted FROM raw_notes''').fetchone())
        counts['unique_discovered']=c.execute('SELECT count(distinct note_id) n FROM discovery_records').fetchone()['n']
        counts['network_verifications']=c.execute('SELECT count(*) n FROM pipeline_verifications WHERE network_executed').fetchone()['n']
        counts['actual_search_requests']=c.execute("SELECT count(*) n FROM pipeline_verifications WHERE network_executed AND (field_results->>'request_kind'='search' OR source_url LIKE 'https://www.bing.com/search?format=rss%%' OR (source_url IS NULL AND error IS NOT NULL AND error<>'NO_NAMED_ENTITY_TO_VERIFY'))").fetchone()['n']
        counts['actual_source_reads']=c.execute("SELECT count(*) n FROM (SELECT DISTINCT task_id,source_url,checked_at FROM pipeline_verifications WHERE network_executed AND source_url IS NOT NULL AND source_url NOT LIKE 'https://www.bing.com/search?format=rss%%') x").fetchone()['n']
        counts['externally_checked_notes']=c.execute('SELECT count(distinct note_id) n FROM pipeline_verifications WHERE network_executed').fetchone()['n']
        counts['formal_events']=c.execute("SELECT count(*) n FROM investment_events WHERE verification_status IN ('verified','disclosure_verified') AND announcement_status NOT LIKE 'duplicate_of:%%'").fetchone()['n']
        counts['active_companies']=c.execute("SELECT count(*) n FROM companies WHERE merged_into IS NULL AND status NOT IN ('extraction_rejected','non_company','identity_review_required')").fetchone()['n']
        from verification_metrics import metrics as field_metrics
        import fulltext_review,importlib
        fulltext_metrics=importlib.reload(fulltext_review).metrics
        return {'fulltext_external_review':fulltext_metrics(c),'independent_verification':field_metrics(c),'counts':counts,'stages':sorted(stages,key=lambda x:STAGES.index(x['stage'])),'backpressure':pressure(c),
          'errors':c.execute("SELECT stage,error,count(*) n FROM pipeline_tasks WHERE error IS NOT NULL GROUP BY 1,2 ORDER BY count(*) DESC LIMIT 20").fetchall(),
          'recent_failures':c.execute("SELECT t.note_id,t.stage,a.* FROM pipeline_attempts a JOIN pipeline_tasks t ON t.id=a.task_id WHERE a.status='failed' ORDER BY a.id DESC LIMIT 20").fetchall(),
          'recent_upserts':c.execute("SELECT t.note_id,n.original_url,t.finished_at FROM pipeline_tasks t JOIN raw_notes n USING(note_id) WHERE stage='UPSERT' AND t.status='succeeded' ORDER BY t.finished_at DESC LIMIT 20").fetchall(),
          'browser':c.execute('SELECT * FROM browser_state WHERE id=1').fetchone(),
          'months':c.execute("SELECT to_char(published_at,'YYYY-MM') AS month_key,count(*) notes,count(*) FILTER(WHERE fetch_status='FULL_TEXT') bodies FROM raw_notes GROUP BY 1 ORDER BY 1").fetchall(),
          'candidates_by_verification':c.execute('SELECT verification_status,count(*) n FROM candidate_events GROUP BY 1').fetchall(),
          'candidate_companies':c.execute('SELECT count(distinct company_id) n FROM candidate_entities').fetchone()['n'],
          'model_execution':c.execute("SELECT status,count(*) calls,avg(extract(epoch from finished_at-started_at)) avg_seconds,sum(jsonb_array_length(note_ids)) note_inputs FROM model_calls WHERE provider='durable_pipeline_extract' GROUP BY 1").fetchall()}

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--recover',action='store_true');parser.add_argument('--stage',choices=STAGES);parser.add_argument('--note-id');parser.add_argument('--limit',type=int,default=25);args=parser.parse_args()
    if args.recover:
        with s.db() as c:print(json.dumps({'recovered_metadata':recover_discoveries(c)}))
    if args.stage in ('EXTRACT','UPSERT'):
        for _ in range(args.limit):
            result=run_local(args.stage,args.note_id)
            if result is None:break
            print(json.dumps(result,ensure_ascii=False))
    elif args.stage=='PERSIST':
        with s.db() as c:print(json.dumps({'recovered_metadata':recover_discoveries(c)}))
    elif args.stage=='VERIFY':
        from pipeline_verify import verify_one
        for _ in range(args.limit):
            result=verify_one(args.note_id)
            if result is None:break
            print(json.dumps(result,ensure_ascii=False))
    elif args.stage in ('SEARCH','FETCH'):
        from worker import tick
        with s.db() as c:sync_fetch(c);state=pressure(c)
        if args.stage=='SEARCH' and state['pause_discovery']:print(json.dumps({'status':'backpressure','details':state}))
        else:print(json.dumps({'executed':tick('detail' if args.stage=='FETCH' else 'keyword',exclusive_lane=True)}))
    elif not args.stage:print(json.dumps(metrics(),ensure_ascii=False,default=str))

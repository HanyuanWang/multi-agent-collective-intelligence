"""Materialize typed candidates and reconcile legacy note/version jobs with event verification work."""
import json,uuid,re
import pg_store as s
import durable_pipeline as p
import verification_engine as v
from psycopg.types.json import Jsonb

def materialize(c):
    if c.execute("SELECT 'candidate_events'::regclass='xhs_venture.candidate_events'::regclass production,to_regclass('external_review_batches') IS NOT NULL installed").fetchone()=={'production':True,'installed':True}:
        import fulltext_review,importlib
        importlib.reload(fulltext_review)
        fulltext_review.refresh(c)
    counts={'funding':0,'technology_team_product_commercialization':0}
    rows=c.execute("SELECT ce.*,e.quote FROM candidate_events ce JOIN evidence_records e ON e.id=ce.evidence_id WHERE (ce.kind='funding' AND ce.investment_event_id IS NULL) OR (ce.kind IN ('team','product','technology','commercialization') AND ce.technology_event_id IS NULL)").fetchall()
    for ev in rows:
        if ev['kind']=='funding':
            fields=ev['fields'];key='candidate-event:'+str(ev['id'])
            row=c.execute('SELECT id FROM investment_events WHERE event_key=%s',(key,)).fetchone()
            eid=ev['formal_event_id'] or (row['id'] if row else uuid.uuid4())
            if not row and not ev['formal_event_id']:
                c.execute("INSERT INTO investment_events(id,company_id,event_key,announcement_status,round,amount_text,currency,investors,verification_status,evidence_id,verification_scope) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'unverified',%s,'raw_author_claim_not_verified')",(eid,ev['company_id'],key,'unverified:'+fields.get('status','unknown'),fields.get('round'),fields.get('amount_text'),fields.get('currency'),Jsonb(fields.get('investors',[])),ev['evidence_id']))
            c.execute('UPDATE candidate_events SET investment_event_id=%s WHERE id=%s',(eid,ev['id']));counts['funding']+=1
        else:
            old=c.execute('SELECT id FROM technology_events WHERE claim_id=%s',(ev['claim_id'],)).fetchone();eid=old['id'] if old else uuid.uuid4()
            if not old:c.execute("INSERT INTO technology_events(id,company_id,kind,description,evidence_id,verification_status,claim_id) VALUES(%s,%s,%s,%s,%s,'unverified',%s)",(eid,ev['company_id'],ev['kind'],ev['quote'],ev['evidence_id'],ev['claim_id']))
            c.execute('UPDATE candidate_events SET technology_event_id=%s WHERE id=%s',(eid,ev['id']));counts['technology_team_product_commercialization']+=1
    return counts

def rules_for_subject(c,subject):
    exact=c.execute("SELECT source_rules,search_query FROM verification_work WHERE subject=%s AND source_rules<>'[]'::jsonb ORDER BY id LIMIT 1",(subject,)).fetchone()
    if exact:return exact
    # Only a previously evidence-linked common company ID allows source reuse across aliases.
    return c.execute("""SELECT w.source_rules,w.search_query FROM verification_work w JOIN verification_work_events l ON l.work_id=w.id
      JOIN candidate_events old ON old.id=l.event_id JOIN candidate_events fresh ON fresh.company_id=old.company_id
      WHERE fresh.subject=%s AND fresh.company_id IS NOT NULL AND w.source_rules<>'[]'::jsonb ORDER BY w.id LIMIT 1""",(subject,)).fetchone()

def seed_pending(c):
    before=c.execute('SELECT count(*) n FROM verification_work').fetchone()['n']
    rows=c.execute("""SELECT ce.* FROM candidate_events ce WHERE ce.subject IS NOT NULL AND ce.kind<>'viewpoint'
      AND ce.verification_status NOT IN ('VERIFIED','EXTRACTION_ERROR') AND EXISTS(SELECT 1 FROM pipeline_tasks t WHERE t.note_id=ce.note_id AND t.stage='VERIFY' AND t.status IN ('queued','deferred','running'))
      """).fetchall()
    previous={(str(r['event_id']),r['fields_hash']) for r in c.execute('SELECT event_id,fields_hash FROM event_verification_results')}
    active={(str(r['event_id']),r['fields_hash']) for r in c.execute("SELECT l.event_id,l.fields_hash FROM verification_work_events l JOIN verification_work w ON w.id=l.work_id WHERE w.status IN ('queued','running','awaiting_search_provider')")}
    for ev in rows:
        if (str(ev['id']),v.facts_hash(ev)) in previous|active:continue
        known=rules_for_subject(c,ev['subject']);wid=v.register_event(c,ev,known['search_query'] if known else None,known['source_rules'] if known else None,priority=10 if ev['kind']=='funding' and re.search('[一-龥]',ev['subject']) else 30 if ev['kind']=='funding' else 60)
    return c.execute('SELECT count(*) n FROM verification_work').fetchone()['n']-before

def can_reuse(ev,work):
    return ev['result_fields_hash']==v.facts_hash(ev) and ev.get('result_source_rules')==work['source_rules'] and (ev.get('result_context') or {}).get('field_checker_version')==(work.get('context') or {}).get('field_checker_version')

def supersede(c):
    reused=0;covered={}
    for work in c.execute("SELECT id,search_query,source_rules,context FROM verification_work WHERE status IN ('queued','awaiting_search_provider') ORDER BY id FOR UPDATE SKIP LOCKED").fetchall():
        events=c.execute("SELECT ce.*,r.fields_hash result_fields_hash,r.result_source_rules,r.result_context FROM verification_work_events l JOIN candidate_events ce ON ce.id=l.event_id LEFT JOIN LATERAL(SELECT er.fields_hash,w.source_rules result_source_rules,w.context result_context FROM event_verification_results er JOIN verification_work w ON w.id=er.work_id WHERE er.event_id=ce.id ORDER BY er.at DESC,er.id DESC LIMIT 1) r ON true WHERE l.work_id=%s",(work['id'],)).fetchall()
        if events and all(can_reuse(ev,work) for ev in events):
            c.execute("UPDATE verification_work SET status='succeeded',conclusion='REUSED_FIELD_RESULTS',finished_at=now(),context=context||'{\"new_network_request\":false,\"terminal_reason\":\"matching_persisted_field_results\"}'::jsonb WHERE id=%s",(work['id'],));reused+=1
            continue
        group=p.digest([work['search_query'],work['source_rules']]);seen=covered.setdefault(group,{})
        keys={(str(ev['id']),v.facts_hash(ev)) for ev in events}
        if keys and keys<=set(seen):
            canonical=sorted({seen[key] for key in keys})
            c.execute("UPDATE verification_work SET status='superseded',conclusion='DUPLICATE_PENDING_WORK_NOT_EXECUTED',finished_at=now(),context=context||%s WHERE id=%s",(Jsonb({'canonical_work_ids':canonical,'new_network_request':False,'reason':'same current claims and exact query/source rules; preserve old work without executing twice'}),work['id']));reused+=1
        else:
            for key in keys:seen.setdefault(key,work['id'])
    return reused

def reconcile(c):
    # Complete only note tasks whose actionable claims have an outcome; no fabricated network success.
    rows=c.execute("SELECT * FROM pipeline_tasks WHERE stage='VERIFY' AND status IN ('queued','deferred') FOR UPDATE SKIP LOCKED").fetchall()
    terminal=0
    for task in rows:
        events=c.execute("SELECT ce.*,r.status result_status,r.fields_hash result_fields_hash FROM candidate_events ce LEFT JOIN LATERAL(SELECT status,fields_hash FROM event_verification_results er WHERE er.event_id=ce.id ORDER BY at DESC,id DESC LIMIT 1) r ON true WHERE ce.note_id=%s AND ce.subject IS NOT NULL AND ce.kind<>'viewpoint'",(task['note_id'],)).fetchall()
        if not events:
            outcome='UNVERIFIED_NO_ACTIONABLE_NAMED_CLAIM'
        elif all(ev['verification_status']=='VERIFIED' or (ev['result_status'] and ev['result_fields_hash']==v.facts_hash(ev)) for ev in events):
            outcome='FIELD_CHECKS_PERSISTED_NOT_ALL_FACTS_VERIFIED'
        else:continue
        c.execute("UPDATE pipeline_tasks SET status='succeeded',outcome=%s,finished_at=now(),lease_until=NULL,error=NULL WHERE id=%s",(outcome,task['id']))
        c.execute("INSERT INTO pipeline_changes(note_id,entity_type,entity_id,old_value,new_value,reason) VALUES(%s,'verification_task',%s,%s,%s,'reuse persisted event/field outcomes or explicitly classify no actionable claim; no new network request implied')",(task['note_id'],str(task['id']),Jsonb({'status':task['status']}),Jsonb({'status':'succeeded','outcome':outcome})));terminal+=1
    return terminal

def tick():
    with s.db() as c:
        mapped=materialize(c);reused=supersede(c);queued=seed_pending(c);done=reconcile(c)
    return {'materialized':mapped,'event_links':queued,'legacy_note_tasks_reconciled':done}

if __name__=='__main__':print(json.dumps(tick(),ensure_ascii=False))

"""Whole-corpus audit ledger; completed model work never means external verification."""
import pg_store as s

def refresh(c):
 batch=c.execute("SELECT id FROM external_review_batches WHERE status='REVIEWING' ORDER BY created_at DESC LIMIT 1").fetchone()
 if not batch:return {'status':'no_active_batch'}
 # A recorded check is reported separately from a verified claim. Stale results do not
 # release the batch. Final note acceptance is an explicit reviewed decision.
 c.execute('''WITH ev AS (
   SELECT note_id,count(*) n,count(*) FILTER(WHERE EXISTS(SELECT 1 FROM event_verification_results r WHERE r.event_id=e.id AND jsonb_array_length(r.source_ids)>0)) checked
   FROM candidate_events e WHERE kind<>'viewpoint' GROUP BY note_id),
 rc AS (SELECT note_id,count(*) n,count(*) FILTER(WHERE EXISTS(SELECT 1 FROM research_field_checks f WHERE f.claim_id=r.id AND f.source_id IS NOT NULL)) checked
   FROM research_claims r WHERE status<>'EXTRACTION_ERROR' GROUP BY note_id)
 UPDATE external_review_notes n SET event_claims=coalesce(ev.n,0),event_checks=coalesce(ev.checked,0),
 research_claims=coalesce(rc.n,0),research_checks=coalesce(rc.checked,0),
 status=CASE WHEN NOT EXISTS(SELECT 1 FROM pipeline_tasks t WHERE t.note_id=n.note_id AND t.stage='EXTRACT' AND t.status='succeeded' AND t.revision=n.body_hash) THEN 'WAITING_EXTRACTION'
 WHEN coalesce(ev.checked,0)+coalesce(rc.checked,0)>0 THEN 'PARTIAL_EXTERNAL_EVIDENCE'
 WHEN coalesce(ev.n,0)+coalesce(rc.n,0)=0 THEN 'NO_ACTIONABLE_CLAIM_NEEDS_REVIEW'
 ELSE 'AWAITING_EXTERNAL_REVIEW' END,
 reason='Whole-article verification is incomplete. Source-backed checks, partial support, views and conflicts remain distinct; no automatic acceptance.'
 FROM (SELECT note_id FROM external_review_notes WHERE batch_id=%s) q
 LEFT JOIN ev ON ev.note_id=q.note_id LEFT JOIN rc ON rc.note_id=q.note_id
 WHERE n.batch_id=%s AND n.note_id=q.note_id AND n.status NOT IN ('ACCEPTED_AFTER_FULL_REVIEW','REVIEWED_NO_FACTS','REVIEWED_SOURCE_SUPPORTED','REVIEWED_WITH_GAPS','REVIEWED_WITH_CONFLICTS')''',(batch['id'],batch['id']))
 return {'batch':batch['id'],'notes':c.execute('SELECT status,count(*) n FROM external_review_notes WHERE batch_id=%s GROUP BY 1',(batch['id'],)).fetchall()}

def tick():
 with s.db() as c:return refresh(c)

def metrics(c):
 row=c.execute("SELECT * FROM external_review_batches ORDER BY created_at DESC LIMIT 1").fetchone()
 if not row:return None
 notes=c.execute('SELECT status,count(*) n FROM external_review_notes WHERE batch_id=%s GROUP BY 1',(row['id'],)).fetchall()
 total=sum(n['n'] for n in notes);verified=sum(n['n'] for n in notes if n['status']=='ACCEPTED_AFTER_FULL_REVIEW')
 return {'batch':row,'notes':notes,'held_proposals':c.execute('SELECT kind,count(*) n FROM pending_formal_promotions WHERE batch_id=%s GROUP BY 1',(row['id'],)).fetchall(),'whole_batch_verified':total>0 and verified==total,'accepted_notes':verified,'reviewed_notes':sum(n['n'] for n in notes if n['status'].startswith('REVIEWED_')),'total_notes':total,'corpus_progress':__import__('corpus_review').metrics(c)}

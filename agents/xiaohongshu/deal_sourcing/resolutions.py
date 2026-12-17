"""Audited primary-source supplementation and project-reference resolution.
Never equates a project reference merge with a legal entity or financing merger.
"""
import uuid,json,re
from urllib.parse import urlsplit
from . import service as v
s=v.s
DDL='''
CREATE TABLE IF NOT EXISTS venture_resolution_actions(
 action_id uuid PRIMARY KEY,review_id uuid REFERENCES venture_project_reviews(review_id),project_id uuid REFERENCES venture_projects(project_id),
 kind text NOT NULL,old_value jsonb NOT NULL,new_value jsonb NOT NULL,source_ids jsonb NOT NULL,reason text NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS venture_entity_role_overrides(
 company_id uuid PRIMARY KEY REFERENCES companies(id),role text NOT NULL,source_id uuid NOT NULL REFERENCES verification_sources(id),
 quote text NOT NULL,reason text NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS venture_manual_field_checks(
 check_id uuid PRIMARY KEY,project_id uuid NOT NULL REFERENCES venture_projects(project_id),event_id uuid REFERENCES candidate_events(id),field_name text NOT NULL,
 claimed_value jsonb,observed_value jsonb NOT NULL,verdict text NOT NULL,source_id uuid NOT NULL REFERENCES verification_sources(id),
 source_quote text NOT NULL,source_start int NOT NULL,source_end int NOT NULL,query text NOT NULL,reason text NOT NULL,
 verification_scope text NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
'''

def migrate():
 with s.db() as c:c.execute(DDL)

def proof(c,sid,quote):
 src=c.execute('select * from verification_sources where id=%s',(uuid.UUID(str(sid)),)).fetchone()
 if not src or not quote or len(quote)<8 or quote not in (src['content'] or ''):raise ValueError('actual fetched source quote required')
 if src['source_type'] not in ('project_resolution_primary_company','project_resolution_primary_investor','issuer_filing'):raise ValueError('source publisher identity must first be reviewed')
 start=src['content'].find(quote)
 return {'source_id':str(src['id']),'source_url':src['url'],'quote':quote,'char_start':start,'char_end':start+len(quote),'content_hash':src['content_hash'],'source_type':src['source_type'],'collected_at':str(src['collected_at'])}

def add_field(pid,event_id,field,value,sid,quote,query,reason,verdict='VERIFIED',scope='PRIMARY_PUBLIC_DISCLOSURE_NOT_INDEPENDENT_AUDIT'):
 if verdict not in ('VERIFIED','PARTIALLY_VERIFIED','CONFLICTED','UNVERIFIED','EXTRACTION_ERROR'):raise ValueError('unsupported verdict')
 with s.db() as c:
  ext=proof(c,sid,quote);p=c.execute('select * from venture_projects where project_id=%s',(pid,)).fetchone()
  if not p or p['merged_into']:raise ValueError('active project required')
  link=c.execute('''select l.*,e.fields,e.subject,n.body,r.quote from venture_project_links l join candidate_events e on e.id=l.event_id
   join raw_notes n on n.note_id=l.note_id join evidence_records r on r.id=l.evidence_id where l.project_id=%s and l.event_id=%s''',(pid,event_id)).fetchone()
  if not link or not link['quote'] or link['quote'] not in (link['body'] or ''):raise ValueError('located original project claim required')
  old=link['subject'] if field=='subject' else link['fields'].get(field)
  cid=v.uid(str(pid)+str(event_id)+field+v.digest([value,sid,quote,verdict,scope]));key='manual:'+str(cid)
  created=c.execute('''insert into venture_manual_field_checks(check_id,project_id,event_id,field_name,claimed_value,observed_value,verdict,source_id,source_quote,source_start,source_end,query,reason,verification_scope)
   values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing''',(cid,pid,event_id,field,s.Jsonb(old),s.Jsonb(value),verdict,sid,quote,ext['char_start'],ext['char_end'],query,reason,scope)).rowcount
  pos=link['body'].find(link['quote'])
  c.execute('''insert into venture_project_evidence(evidence_id,project_id,event_id,note_id,evidence_type,field_name,claimed_value,original_quote,original_locator,verdict,external_evidence,review_reason,source_key)
   values(%s,%s,%s,%s,'NOTE_TEXT',%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing''',
   (cid,pid,event_id,link['note_id'],field,s.Jsonb(value),link['quote'],s.Jsonb({'char_start':pos,'char_end':pos+len(link['quote']),'manual_check_id':str(cid),'original_claimed_value':old,'verification_scope':scope}),verdict,s.Jsonb([ext]),reason,key))
  return {'check_id':str(cid),'created':bool(created),'project_id':str(pid),'field':field,'value':value,'verdict':verdict,'url':ext['source_url']}

def note_decision(review_id,status,reason,source_ids=(),details=None):
 with s.db() as c:
  row=c.execute('select * from venture_project_reviews where review_id=%s for update',(review_id,)).fetchone()
  if not row:raise ValueError('review not found')
  newid=v.uid(str(review_id)+status+reason+v.digest(details or {}))
  inserted=c.execute('insert into venture_resolution_actions(action_id,review_id,project_id,kind,old_value,new_value,source_ids,reason) values(%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing',
   (newid,review_id,row['project_id'],'REVIEW_CONCLUSION',s.Jsonb(v.jsonable(row)),s.Jsonb({'status':status,'details':details or {}}),s.Jsonb(list(source_ids)),reason)).rowcount
  if inserted:c.execute('update venture_project_reviews set status=%s where review_id=%s',(status,review_id))
  return bool(inserted)

def merge_project_references(source_pid,target_pid,sid,quote,source_event,target_event,anchors,reason):
 """Explicit, reviewed reference-level association. Company/event records are untouched."""
 if source_pid==target_pid:raise ValueError('different projects required')
 if len(anchors)<2:raise ValueError('at least two contextual discriminators required')
 with s.db() as c:
  c.execute("select pg_advisory_xact_lock(hashtext('venture_project_sync_v1'))")
  ext=proof(c,sid,quote)
  projects=c.execute('select * from venture_projects where project_id=any(%s) for update',([uuid.UUID(source_pid),uuid.UUID(target_pid)],)).fetchall()
  if len(projects)!=2 or any(p['merged_into'] for p in projects):raise ValueError('two active projects required')
  notes=[]
  for pid,eid in [(source_pid,source_event),(target_pid,target_event)]:
   x=c.execute('select e.quote from venture_project_links l join evidence_records e on e.id=l.evidence_id where l.project_id=%s and l.event_id=%s',(pid,eid)).fetchone()
   if not x:raise ValueError('event not linked to project')
   notes.append(x['quote'])
  names={p['project_name'] for p in projects}
  for a in anchors:
   if a in names or len(a)<2 or not all(a.casefold() in t.casefold() for t in [*notes,quote]):raise ValueError('every non-name discriminator must occur in both original contexts and primary quote')
  action=v.uid('reference-merge:'+source_pid+target_pid)
  c.execute('insert into venture_resolution_actions(action_id,project_id,kind,old_value,new_value,source_ids,reason) values(%s,%s,%s,%s,%s,%s,%s)',
   (action,source_pid,'SAME_DISCOVERY_PROJECT_NOT_LEGAL_ENTITY_MERGE',s.Jsonb(v.jsonable(projects)),s.Jsonb({'canonical_project_id':target_pid,'anchors':anchors,'proof':ext,'source_event':source_event,'target_event':target_event}),s.Jsonb([sid]),reason))
  c.execute('update venture_projects set merged_into=%s,updated_at=now() where project_id=%s',(target_pid,source_pid))
  c.execute('insert into venture_project_links(project_id,event_id,note_id,evidence_id,match_basis) select %s,event_id,note_id,evidence_id,%s from venture_project_links where project_id=%s on conflict do nothing',(target_pid,'reviewed_primary_context_reference_merge',source_pid))
  c.execute('''insert into venture_project_evidence(evidence_id,project_id,event_id,note_id,image_id,image_index,evidence_type,field_name,claimed_value,original_quote,original_locator,verdict,external_evidence,review_result_id,review_reason,source_key)
   select gen_random_uuid(),%s,event_id,note_id,image_id,image_index,evidence_type,field_name,claimed_value,original_quote,original_locator,verdict,external_evidence,review_result_id,review_reason,source_key from venture_project_evidence where project_id=%s on conflict do nothing''',(target_pid,source_pid))
  return {'source_project_id':source_pid,'canonical_project_id':target_pid,'legal_company_merge':False}

def validate_identity_side(name,note_quote,source_quote,anchors):
 """Each reference needs its own contextual match; unrelated event dates need not match."""
 normal=lambda x:re.sub(r'\s+','',x).casefold()
 if normal(name) not in normal(note_quote) or normal(name) not in normal(source_quote):raise ValueError('named project must occur in both located quotes')
 if len(set(anchors))<2:raise ValueError('two distinct contextual anchors required per side')
 for a in anchors:
  if len(a)<2 or normal(a)==normal(name) or not all(normal(a) in normal(t) for t in [note_quote,source_quote]):raise ValueError('context anchor absent or name-only')

def merge_identity_references(source_pid,target_pid,identity_label,sides,reason):
 """Audited same public project association, never a transaction/legal-company merge."""
 if source_pid==target_pid or set(sides)!={source_pid,target_pid}:raise ValueError('exactly two different sides required')
 action=v.uid('identity-reference-merge:'+source_pid+target_pid)
 with s.db() as c:
  c.execute("select pg_advisory_xact_lock(hashtext('venture_project_sync_v1'))")
  prior=c.execute('select new_value from venture_resolution_actions where action_id=%s',(action,)).fetchone()
  if prior:return {**prior['new_value'],'created':False}
  projects=c.execute('select * from venture_projects where project_id=any(%s) for update',([uuid.UUID(source_pid),uuid.UUID(target_pid)],)).fetchall()
  if len(projects)!=2 or any(p['merged_into'] for p in projects):raise ValueError('two active projects required')
  if len({v.norm(p['project_name']) for p in projects})!=1:raise ValueError('cross-name aliases require separate legal identity proof')
  evidence=[]
  for p in projects:
   spec=sides[str(p['project_id'])];ext=proof(c,spec['source_id'],spec['source_quote'])
   link=c.execute('''select e.quote,n.body,l.note_id from venture_project_links l join evidence_records e on e.id=l.evidence_id join raw_notes n on n.note_id=l.note_id where l.project_id=%s and l.event_id=%s''',(p['project_id'],spec['event_id'])).fetchone()
   if not link or not link['quote'] or link['quote'] not in (link['body'] or ''):raise ValueError('original located note required')
   validate_identity_side(p['project_name'],link['quote'],spec['source_quote'],spec['anchors'])
   src=c.execute('select content from verification_sources where id=%s',(spec['source_id'],)).fetchone()
   if identity_label not in src['content']:raise ValueError('identity label missing from inspected primary document')
   evidence.append({**ext,'event_id':spec['event_id'],'note_id':link['note_id'],'anchors':spec['anchors'],'original_quote':link['quote']})
  # One original document or the same reviewed corporate site must bridge both sides.
  same_document=len({x['source_id'] for x in evidence})==1
  same_company_site=len({urlsplit(x['source_url']).hostname for x in evidence})==1 and all(x['source_type']=='project_resolution_primary_company' for x in evidence)
  if not (same_document or same_company_site):raise ValueError('unproven bridge between different publishers')
  result={'canonical_project_id':target_pid,'source_project_id':source_pid,'identity_label':identity_label,'proof':evidence,'legal_company_merge':False,'financing_event_merge':False}
  c.execute('insert into venture_resolution_actions(action_id,project_id,kind,old_value,new_value,source_ids,reason) values(%s,%s,%s,%s,%s,%s,%s)',(action,source_pid,'PRIMARY_IDENTITY_REFERENCE_MERGE',s.Jsonb(v.jsonable(projects)),s.Jsonb(result),s.Jsonb([e['source_id'] for e in evidence]),reason))
  c.execute('update venture_projects set merged_into=%s,updated_at=now() where project_id=%s',(target_pid,source_pid))
  c.execute('insert into venture_project_links(project_id,event_id,note_id,evidence_id,match_basis) select %s,event_id,note_id,evidence_id,%s from venture_project_links where project_id=%s on conflict do nothing',(target_pid,'reviewed_primary_identity_bridge',source_pid))
  c.execute('''insert into venture_project_evidence(evidence_id,project_id,event_id,note_id,image_id,image_index,evidence_type,field_name,claimed_value,original_quote,original_locator,verdict,external_evidence,review_result_id,review_reason,source_key)
   select gen_random_uuid(),%s,event_id,note_id,image_id,image_index,evidence_type,field_name,claimed_value,original_quote,original_locator,verdict,external_evidence,review_result_id,review_reason,source_key from venture_project_evidence where project_id=%s on conflict do nothing''',(target_pid,source_pid))
  return {**result,'created':True}

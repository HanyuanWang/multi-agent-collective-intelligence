"""Bounded existing-identity selection; unresolved authors remain an explicit gap."""
from psycopg.types.json import Jsonb
from .weekly_jobs import add_candidates
from .weekly_selection import select_candidates
from .weekly_publication_changes import drain_changes
from .weekly_freshness import fingerprints,previous_results,reuse_state
from .weekly_background import background_from_observation

def preview_existing(c,target=20,exclude_job=None):
    """Read-only preview of the exact selector used by the worker."""
    rows=c.execute('''SELECT p.*,a.author_id,a.author_position,f.name,f.identity_status
      FROM weekly_scholar_publications p JOIN author_papers a ON a.paper_id=p.paper_id AND a.binding_status='confirmed'
      JOIN author_profiles f ON f.author_id=a.author_id
      WHERE p.formal_publication_date<=CURRENT_DATE
      ORDER BY p.formal_publication_date DESC,p.paper_id,a.author_position LIMIT 2000''').fetchall()
    aids=list({r['author_id'] for r in rows})
    obs=c.execute("""SELECT * FROM author_field_observations WHERE author_id=ANY(%s::uuid[])
      AND (field_name='collection.eligibility' OR field_name LIKE 'education.%%' OR field_name LIKE 'employment.%%') AND source_type IN ('A','B')
      AND verification_status IN ('source_supported','reviewed_existing','verified') ORDER BY collected_at DESC""",(aids,)).fetchall() if aids else []
    papers={};people={}
    for row in rows:
        aid=str(row['author_id']);pid=row['paper_id']
        people.setdefault(aid,{'identity_status':row['identity_status'],'name':row['name']})
        paper=papers.setdefault(pid,{'paper_id':pid,'formal_publication_date':str(row['formal_publication_date']),
          'publication_status':row['metadata'].get('publication_status','published_conference'),
          'formal_date_evidence':{'url':row['source_url'],'status':'source_supported','basis':row['date_basis']},'author_ids':[]})
        pos=row['author_position']
        if not isinstance(pos,int) or not 1<=pos<=10000:continue
        while len(paper['author_ids'])<pos:paper['author_ids'].append(None)
        paper['author_ids'][pos-1]=aid
    for o in obs:
        person=people[str(o['author_id'])]
        evidence=background_from_observation(o)
        if evidence and 'background_evidence' not in person:person['background_evidence']=evidence
    eligible_ids=[aid for aid,p in people.items() if p['identity_status']=='confirmed' and p.get('background_evidence')]
    current=fingerprints(c,eligible_ids);previous=previous_results(c,eligible_ids,exclude_job)
    reused=0
    for aid,person in people.items():
        if aid not in current:continue
        state=reuse_state(previous.get(aid),current[aid])
        person.update(complete=state['complete'],evidence_unchanged=state['evidence_unchanged'])
        person['reuse_state']=state
        if state['complete'] and state['evidence_unchanged']:reused+=1
    result=select_candidates(list(papers.values()),people,target)
    for selected in result['selected']:
        selected['name']=people[selected['author_id']]['name']
        selected['source_fingerprint']=current[selected['author_id']]
        review=people[selected['author_id']]['reuse_state']['reusable_review']
        if review:selected['resume_checkpoint']={'reusable_review':review}

    report={'scope':'bounded_existing_confirmed_authors','formal_date_order_verified':False,
      'acceptance_eligible':False,'binding_rows_examined':len(rows),'recent_complete_unchanged_authors_skipped':reused,'preview_read_only':True,'eligible_background_authors':len(eligible_ids),'binding_window_truncated':len(rows)==2000,
      'shortfall_reason':f"符合身份及背景条件的现有作者不足：缺{result['shortfall']}位" if result['shortfall'] else None,
      'limitations':['尚未覆盖未归并作者及缺少日级发表日期的论文','旧完成记录缺少指纹时不推断未变化；仅新完成记录自动保存基线']}
    return result,report

def select_existing(connection,job):
    with connection() as c:
        c.execute("SET LOCAL statement_timeout='8s'")
        drain=drain_changes(c,100)
        result,report=preview_existing(c,job['target_count'],job['job_id'])
        report.update(preview_read_only=False,projection_changes=drain)
        add_candidates(c,job['job_id'],result['selected'])
        c.execute('UPDATE weekly_scholar_jobs SET config=config || %s,updated_at=now() WHERE job_id=%s',(Jsonb(report),job['job_id']))
        c.execute("INSERT INTO weekly_scholar_events(job_id,step,event_type,details) VALUES(%s,'selection','bounded_selection_saved',%s)",(job['job_id'],Jsonb({**report,'selected':len(result['selected']),'excluded_count':len(result['excluded'])})))
        return result

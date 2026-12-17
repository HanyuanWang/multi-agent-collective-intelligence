"""Add an independently reviewed session interpretation to an immutable paper source.

No provider calls, automatic model choice or invented API receipts. Input drafts
and separate reviews are pinned assets; current source changes abort publication.
"""
import copy,hashlib,json
from pathlib import Path
from .storage_paths import stored_path
from psycopg.types.json import Jsonb
from . import acquisition,history,store,technical_analysis

VERSION='interactive-fulltext-review-1'
RELATIONS={'uses_dataset','uses_model','benchmark','technical_route'}


def _relations(draft):
    result=copy.deepcopy(draft.get('relations') or [])
    for relation in result:
        if relation.get('kind') and relation.get('relation_type') and relation['kind']!=relation['relation_type']:
            raise ValueError('Conflicting relation type aliases')
        relation['relation_type']=relation.get('relation_type') or relation.get('kind')
    return result


def validate(source,draft,review,draft_sha):
    document=source['document'];sections=document.get('sections',[])
    technical_analysis.chunks(document)
    expected={'artifact_id':source['artifact_id'],'version_id':source['id'],'raw_sha256':source['raw_sha256']}
    if draft.get('source')!=expected or review.get('source')!=expected:
        raise ValueError('Pinned source identity mismatch')
    raw_path=stored_path(document.get('raw_path',''))
    if not acquisition.allowed_raw_path(raw_path) or not raw_path.is_file() or hashlib.sha256(raw_path.read_bytes()).hexdigest()!=source['raw_sha256']:
        raise ValueError('Original source SHA or path invalid')
    coverage=draft.get('read_coverage')
    if not isinstance(coverage,list) or len(coverage)!=len(sections):raise ValueError('Incomplete full-body reading coverage')
    expected_coverage=[{'section_index':i,'characters':len(s.get('text','')),
        'sha256':hashlib.sha256(s.get('text','').encode('utf8')).hexdigest()} for i,s in enumerate(sections)]
    if coverage!=expected_coverage:raise ValueError('Reading coverage differs from source sections')
    drafter=draft.get('drafted_by');reviewer=review.get('reviewed_by')
    if not isinstance(drafter,str) or not drafter or not isinstance(reviewer,str) or not reviewer or drafter==reviewer:
        raise ValueError('Separate reviewer required')
    if review.get('draft_sha256')!=draft_sha or review.get('status')!='approved':raise ValueError('Review does not approve these draft bytes')
    if review.get('independently_reproduced') is not False:raise ValueError('Cannot claim an independent reproduction')
    findings=copy.deepcopy(draft.get('findings'))
    blocks=[{'section_index':i,'text':s.get('text','')} for i,s in enumerate(sections)]
    technical_analysis.validate_findings({'findings':findings},blocks)
    if technical_analysis.REQUIRED-{f['kind'] for f in findings}:raise ValueError('Required technical fields not supported')
    technical_analysis.validate_review({'decisions':review.get('decisions')},findings)
    for decision in review['decisions']:
        if not isinstance(decision.get('reason'),str) or not decision['reason'].strip():raise ValueError('Review reason missing')
    for f in findings:
        i=f['section_index'];s=sections[i];start=s['text'].find(f['quote'])
        f['locator']={**s.get('locator',{}),'section':s.get('heading'),
            'document_section_index':i,'char_start':start,'char_end':start+len(f['quote'])}
        f['verification_status']='literal_and_separate_session_semantic_review'
    experiments=copy.deepcopy(draft.get('experiments') or [])
    if experiments:
        technical_analysis.validate_review({'decisions':review.get('experiment_decisions')},experiments)
    for e in experiments:
        i=e.get('section_index');quote=e.get('quote')
        if type(i) is not int or not 0<=i<len(sections) or not isinstance(quote,str) or not quote.strip() or quote not in sections[i]['text']:
            raise ValueError('Experiment lacks exact source quote')
        if not e.get('metric') or not e.get('dataset') or not e.get('conditions'):raise ValueError('Experiment evaluation conditions missing')
        if e.get('result_origin')!='author_reported' or e.get('independently_reproduced') is not False:raise ValueError('Experiment origin must be author reported')
        e['evidence_locator']={**sections[i].get('locator',{}),'document_section_index':i,'section':sections[i].get('heading')}
        e['verification_status']='source_and_conditions_reviewed_not_reproduced'
    for relation in _relations(draft):
        i=relation.get('finding_index')
        if relation.get('relation_type') not in RELATIONS or not isinstance(relation.get('target'),str) or not relation['target'].strip() or type(i) is not int or not 0<=i<len(findings):
            raise ValueError('Unsupported entity relation or evidence')
    return findings,experiments


def ingest(draft_path,review_path,apply=False):
    paths=[stored_path(draft_path).resolve(),stored_path(review_path).resolve()]
    allowed=(store.ROOT/'data/acceptance').resolve()
    if any(p==allowed or not p.is_relative_to(allowed) or not p.is_file() for p in paths):raise ValueError('Review inputs must be retained acceptance assets')
    draft_raw,review_raw=[p.read_bytes() for p in paths]
    draft_sha=hashlib.sha256(draft_raw).hexdigest();review_sha=hashlib.sha256(review_raw).hexdigest()
    draft,review=[json.loads(raw) for raw in (draft_raw,review_raw)]
    source_key=draft.get('source') or {}
    source=store.one('SELECT * FROM artifact_versions WHERE id=%s AND artifact_id=%s',
        (source_key.get('version_id'),source_key.get('artifact_id')))
    if not source:raise ValueError('Original stored paper version missing')
    findings,experiments=validate(source,draft,review,draft_sha)
    receipt={'checked_at':store.timestamp(),'apply':apply,'source':source_key,
        'draft_path':str(paths[0]),'draft_sha256':draft_sha,'review_path':str(paths[1]),'review_sha256':review_sha,
        'findings':len(findings),'new_experiments':len(experiments),'independently_reproduced':False,
        'external_model_calls':0,'original_source_retained':True,'reviewer':review['reviewed_by']}
    if not apply:return receipt
    extraction=copy.deepcopy(source['extraction'])
    extraction['prior_extracts_retained_in_source_version']=source['id']
    extraction['findings']=findings
    extraction['session_review_notes']={'review_flags':draft.get('review_flags',[]),'analyst_flags':draft.get('analyst_flags',[]),'source_draft_sha256':draft_sha}
    extraction['prior_experiment_records_retained_in_source_version']=len(extraction.get('experiments',[]))
    extraction['experiments']=experiments
    extraction.update(analysis_status='technical_analysis_complete',extractor_version=VERSION+':'+draft_sha[:16],
        analysis_provenance={'execution_context':'interactive_codex_session','model_id':'not_exposed',
            'source_version_id':source['id'],'source_raw_sha256':source['raw_sha256'],
            'drafter':draft['drafted_by'],'reviewer':review['reviewed_by'],'separate_semantic_review':True,
            'full_sections_read':len(source['document']['sections']),
            'complete_text_characters':sum(s['characters'] for s in draft['read_coverage']),
            'draft_receipt':receipt['draft_path'],'draft_sha256':draft_sha,
            'review_receipt':receipt['review_path'],'review_sha256':review_sha,
            'independently_reproduced':False,'figure_visual_review':False,'external_model_calls':0})
    extraction['coverage']=dict(extraction.get('coverage',{}),deep_analysis_complete=True,
        fulltext_all_chunks_read=True,semantic_review_complete=True,independent_reproduction=False)
    extraction['gaps']=list(dict.fromkeys((draft.get('gaps') or [])+[
        'No independent experimental reproduction; no visual figure/OCR verification',
        'Reviewed in the current Codex session; background inference provider remains independently configured']))
    with store.connection() as c:
        current=c.execute('SELECT current_version FROM research_artifacts WHERE id=%s FOR UPDATE',(source['artifact_id'],)).fetchone()
        latest=c.execute('SELECT extraction FROM artifact_versions WHERE id=%s',(current['current_version'],)).fetchone()
        if latest and latest['extraction'].get('analysis_provenance',{}).get('draft_sha256')==draft_sha:
            return dict(receipt,already_persisted=True,analysis_version_id=current['current_version'])
        if current['current_version']!=source['id']:raise ValueError('Current source advanced; draft retained, nothing published')
        queued=c.execute("SELECT * FROM pipeline_queue WHERE kind='technical_analysis' AND payload->>'source_version_id'=%s AND payload->>'artifact_id'=%s FOR UPDATE",
            (source['id'],source['artifact_id'])).fetchall()
        task=next((q for q in queued if q['state'] not in ('paused','cancelled','canceled','running')),None)
        if any(q['state'] in ('paused','cancelled','canceled','running') for q in queued):raise ValueError('Analysis is paused, cancelled, or owned by a running task')
        jid=task['id'] if task else store.identifier()
        if task:
            # Retain the complete original checkpoint/error before a genuine completion.
            c.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'linking','before_session_review_completion',%s,%s)",
                (jid,task['state'],Jsonb(json.loads(json.dumps(task,default=str)))))
        c.execute("""INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
            VALUES(%s,'on_demand','pipeline_managed','interactive_technical_review',%s,%s,'linking') ON CONFLICT DO NOTHING""",
            (jid,Jsonb({'provider':'interactive_codex_session','source_version_id':source['id']}),Jsonb({'external_model_calls':0})))
        result=store.ingest(copy.deepcopy(source['document']),extraction,jid,owned_connection=c)
        c.execute("UPDATE evidence SET verification_status='literal_and_separate_session_semantic_review' WHERE version_id=%s AND id IN (SELECT evidence_id FROM technical_findings WHERE version_id=%s)",(result['version_id'],result['version_id']))
        for relation in _relations(draft):
            f=findings[relation['finding_index']]
            evidence=c.execute('SELECT id FROM evidence WHERE version_id=%s AND quote=%s ORDER BY id LIMIT 1',
                (result['version_id'],f['quote'].strip())).fetchone()
            if not evidence:raise ValueError('Reviewed relation evidence was not persisted; transaction preserved')
            c.execute('''INSERT INTO entity_relations(id,artifact_id,version_id,relation_type,target,status,evidence_id,details)
                VALUES(%s,%s,%s,%s,%s,'paper_reported_not_independently_verified',%s,%s) ON CONFLICT DO NOTHING''',
                (store.identifier(),source['artifact_id'],result['version_id'],relation['relation_type'],relation['target'],
                 evidence['id'],Jsonb(dict(relation,source_quote=f['quote'],source_version_id=source['id']))))
        history.enqueue(c,'linking','link_artifact','link:'+result['version_id'],dict(result,job_id=jid))
        if task:
            cursor=dict(task['cursor'],analysis_version_id=result['version_id'],source_version_id=source['id'],
                interactive_review_receipts={'draft_sha256':draft_sha,'review_sha256':review_sha})
            c.execute("UPDATE pipeline_queue SET state='completed',cursor=%s,error=NULL,claimed_by=NULL,completed_at=now() WHERE id=%s",(Jsonb(cursor),jid))
        c.execute("UPDATE research_jobs SET status='completed',stage='technical_analysis',last_success_at=now() WHERE id=%s",(jid,))
        c.execute("INSERT INTO pipeline_events(task_id,role,stage,state,details) VALUES(%s,'linking','interactive_fulltext_review_persisted','completed',%s)",
            (jid,Jsonb(dict(receipt,analysis_version_id=result['version_id']))))
    return dict(receipt,**result,analysis_version_id=result['version_id'])

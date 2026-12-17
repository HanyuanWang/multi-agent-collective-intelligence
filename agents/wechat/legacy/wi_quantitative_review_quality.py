"""Withdraw reviewed non-measurements; immutable claims and frozen cohort remain."""
from datetime import datetime, timezone
import wi_db as db
import wi_corpus_quality as cq

def withdraw_nonmeasurements(run_id):
    # Only substantive source-bound reviews or imported attributed-opinion cases.
    locals=db.rows("""SELECT DISTINCT ON(l.research_id) l.* FROM qv_local_reviews l
        JOIN qv_items i USING(run_id,research_id) WHERE l.run_id=%s
        AND l.decision IN ('NON_FACTUAL_MEASUREMENT','INVALID_COMPOUND_EXTRACTION')
        AND i.status='REVIEWED_NON_FACTUAL' ORDER BY l.research_id,l.created_at DESC""",(run_id,))
    opinions=db.rows("""SELECT i.research_id,k.id AS case_id,k.conclusion,k.packet_case
        FROM qv_items i JOIN rq_cases k ON k.id=i.case_id
        WHERE i.run_id=%s AND i.status='OPINION_ORIGIN_CONFIRMED'
        AND k.outcome='OPINION_ATTRIBUTED'""",(run_id,))
    reasons={}
    for r in locals:
        reasons[r['research_id']]=cq.verdict('QUARANTINED','REVIEWED_NON_MEASUREMENT',
          '原文逐条复核已确认该提取不构成实测定量证据：'+r['reason'],
          local_review_id=r['review_id'],review_file_sha256=r['review_file_sha256'],
          original_context_preserved=True,external_fact_confirmed=False)
    for r in opinions:
        reasons[r['research_id']]=cq.verdict('QUARANTINED','ATTRIBUTED_SCENARIO_NOT_MEASURED',
          '已核对原作者出处，但属作者假设、规则、推算或方案，移出实测定量数据集；原研究观点和全部证据保留。'+r['conclusion'],
          attribution_case_id=r['case_id'],original_opinion_preserved=True,
          external_fact_confirmed=False)
    records=[]
    for rid in sorted(reasons):
        row=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,))
        if not row:raise ValueError('Reviewed quantity missing: '+rid)
        if row['verification_status'] in ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED'):
            raise ValueError('A later confirmed fact needs explicit human resolution before withdrawal: '+rid)
        prior=db.one("SELECT quality_status,reason_code FROM corpus_record_state WHERE record_type='QUANTITY' AND record_id=%s",(rid,))
        if prior and prior['quality_status']=='REMOVED':continue
        if prior and prior['quality_status']=='QUARANTINED' and prior['reason_code']==reasons[rid]['reason_code']:continue
        records.append({'record_type':'QUANTITY','record_id':rid,'row':row,'table':'rq_quantities'})
    if records:
        sid='qv-nonmeasured-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        cq.review_supplement(records,lambda r:reasons[r['record_id']],'reviewed-nonmeasurement-1.0',sid)
        with db.connection() as c:
            for r in records:
                state=c.execute("SELECT decision_id FROM corpus_record_state WHERE record_type='QUANTITY' AND record_id=%s",(r['record_id'],)).fetchone()
                c.execute("UPDATE qv_items SET checkpoint=checkpoint||%s,updated_at=now() WHERE run_id=%s AND research_id=%s",
                  (db.Jsonb({'formal_measured_quantity_withdrawn':True,'corpus_decision_id':state['decision_id'],'corpus_run_id':sid,'original_claim_retained':True}),run_id,r['record_id']))
    else:sid=None
    return {'run_id':run_id,'supplement_id':sid,'new_formal_quantity_withdrawals':len(records),
      'reviewed_candidates':len(reasons),'cohort_denominator_unchanged':True,
      'original_records_physically_deleted':0,'articles_or_observations_modified':False,
      'states':db.rows("""SELECT s.quality_status,s.reason_code,count(*) records FROM qv_items i
          JOIN corpus_record_state s ON s.record_type='QUANTITY' AND s.record_id=i.research_id
          WHERE i.run_id=%s GROUP BY s.quality_status,s.reason_code ORDER BY s.quality_status,s.reason_code""",(run_id,))}


def withdraw_proven_navigation(run_id,manifest_path):
    """Remove derived knowledge only with an actual post-article boundary proof."""
    import json
    from pathlib import Path
    import wi_quantitative_transport as qv
    path=Path(manifest_path).resolve()
    if not path.is_relative_to(qv.ROOT/'acceptance'):raise ValueError('Navigation review must stay in D acceptance')
    manifest=json.loads(path.read_text('utf-8'));records=[];reasons={};checked=[]
    if manifest['run_id']!=run_id:raise ValueError('Frozen run mismatch')
    for item in manifest['items']:
        review=json.loads(Path(item['review_path']).read_text('utf-8'));proof=review.get('navigation_contamination_proof')
        if not proof:continue
        qv.record_local_review(run_id,item['research_id'],item['decision'],item['reason'],item['review_path'])
        source=qv.source_for_packet(proof['source_receipt_id']);text=source['text']
        qv.validate_native_source(source,{'quote':review['original_evidence']})
        if source['raw_path']!=proof['source_raw_path'] or source['raw_sha256']!=proof['source_raw_sha256']:raise ValueError('Navigation actual source hash/path mismatch')
        if source['url']!=review['source_url']:raise ValueError('Navigation source URL mismatch')
        boundary=text.index(proof['other_story_navigation_boundary']);polluted=text.index(review['original_evidence']);end=text.index(proof['main_article_end_before'])
        if boundary!=proof['boundary_offset'] or polluted!=proof['polluted_quote_offset'] or not end<boundary<polluted:raise ValueError('Actual page does not support post-main navigation boundary')
        rid=item['research_id'];claim=db.one('SELECT * FROM rq_claims WHERE research_id=%s',(rid,));obs=db.one('SELECT * FROM research_observations WHERE id=%s',(claim['observation_id'],));quant=db.one('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,))
        if claim['original_evidence']!=review['original_evidence'] or obs['quote']!=review['original_evidence']:raise ValueError('Navigation claim/observation binding mismatch')
        for kind,table,row,key in [('OBSERVATION','research_observations',obs,obs['id']),('CLAIM','rq_claims',claim,rid),('QUANTITY','rq_quantities',quant,rid)]:
            prior=db.one('SELECT quality_status,reason_code FROM corpus_record_state WHERE record_type=%s AND record_id=%s',(kind,key))
            if prior and prior['quality_status']=='REMOVED' and prior['reason_code']=='PROVEN_POSTARTICLE_NAVIGATION':continue
            record={'record_type':kind,'record_id':key,'row':row,'table':table};records.append(record)
            reasons[(kind,key)]=cq.verdict('REMOVED','PROVEN_POSTARTICLE_NAVIGATION','已核对真实公开响应：原主文结束后的其他文章导航误入AI研究证据。'+item['reason'],source_receipt_id=proof['source_receipt_id'],source_raw_sha256=proof['source_raw_sha256'],main_end_offset=end,navigation_boundary_offset=boundary,polluted_quote_offset=polluted,original_article_retained=True,physical_delete=False)
        checked.append(rid)
    sid=None
    if records:
        sid='qv-navigation-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        cq.review_supplement(records,lambda r:reasons[(r['record_type'],r['record_id'])],'proven-postarticle-navigation-1.0',sid)
        with db.connection() as c:
            c.execute("UPDATE rq_verification_backlog SET status='REMOVED_LOW_QUALITY',reason='真实公开原响应证明为其他文章导航，已归档并移出正式研究证据',assigned_batch=NULL,lease_until=NULL,updated_at=now() WHERE research_id=ANY(%s)",(checked,))
            for rid in checked:c.execute('UPDATE qv_items SET checkpoint=checkpoint||%s,updated_at=now() WHERE run_id=%s AND research_id=%s',(db.Jsonb({'formal_navigation_removed':True,'corpus_run_id':sid,'original_article_retained':True,'physical_delete':False}),run_id,rid))
    return {'run_id':run_id,'supplement_id':sid,'unique_navigation_claims':len(checked),'new_derived_records_removed':len(records),'physical_rows_deleted':0,'article_versions_modified':False,'cohort_denominator_unchanged':True,'navigation_ids':checked}


# Versioned, source-bound isolation of human-reviewed invalid extractions.
# This never judges the linked article, its author, or the numeric world claim.
INVALID_DERIVATION_RULE='reviewed-invalid-derivations-1.0'
INVALID_DERIVATION_REASON='REVIEWED_INVALID_DERIVATION'
_INVALID_CONFIRMED={'PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED'}

def _invalid_actual_transcript(local,frozen):
    import json
    from pathlib import Path
    import wi_quantitative_transport as qv
    path=Path(local['review_path']).resolve()
    if not path.is_relative_to(qv.ROOT/'acceptance') or not path.is_file():
        raise ValueError('Actual D acceptance review transcript required')
    raw=path.read_bytes()
    if qv.sha(raw)!=local['review_file_sha256']:raise ValueError('Actual persisted review transcript SHA mismatch')
    review=json.loads(raw)
    if not isinstance(review,dict):raise ValueError('Actual review transcript must be an object')
    for key in ('run_id','research_id','decision','reason','original_value','corrected_value','original_evidence','full_context','evidence_location'):
        if review.get(key)!=local.get(key):raise ValueError('Persisted transcript field mismatch: '+key)
    if 'source_url' in review and review['source_url']!=frozen['source_url']:raise ValueError('Review exact original source URL mismatch')
    # Older per-item transcripts have no parent batch. When present, bind it fully.
    has_path='parent_review_path' in review;has_sha='parent_review_sha256' in review
    if has_path!=has_sha:raise ValueError('Incomplete canonical review parent binding')
    if has_path:
        parent=Path(review['parent_review_path']).resolve()
        if not parent.is_relative_to(qv.ROOT/'acceptance') or not parent.is_file():raise ValueError('D canonical parent review batch missing')
        parent_raw=parent.read_bytes()
        if qv.sha(parent_raw)!=review['parent_review_sha256']:raise ValueError('Canonical review parent SHA mismatch')
        batch=json.loads(parent_raw);candidates=[x for x in batch.get('reviews',[]) if x.get('research_id')==local['research_id']]
        if len(candidates)!=1 or review!={**candidates[0],'run_id':local['run_id'],'parent_review_path':str(parent),'parent_review_sha256':qv.sha(parent_raw)}:
            raise ValueError('Exact unique canonical parent review mismatch')
    return review

def _validate_invalid_derivation_chain(item,local,review,claim,obs,quantity,version,doc,*,recent_confirmed=False):
    """Pure identity/semantic guard; caller independently reads actual DB/file rows."""
    import wi_quantitative_transport as qv
    from wi_industry_research import _paragraphs
    if item['status']!='REVIEWED_NON_FACTUAL' or item['reviewed_outcome']!='INVALID_COMPOUND_EXTRACTION':
        raise ValueError('Current exact INVALID item required')
    if not local or local['decision']!='INVALID_COMPOUND_EXTRACTION' or local['research_id']!=item['research_id'] or local['run_id']!=item['run_id'] or item['checkpoint'].get('local_review_id')!=local['review_id']:
        raise ValueError('Latest persisted same-run INVALID/checkpoint required')
    frozen=item['source_snapshot']
    if qv.sha(qv.json_text(frozen))!=local['original_snapshot_sha256']:raise ValueError('Frozen source snapshot SHA mismatch')
    if not all((claim,obs,quantity,version,doc)):raise ValueError('Complete CLAIM/OBS/QUANTITY/AV/document required')
    if any(row.get('verification_status') in _INVALID_CONFIRMED for row in (claim,obs,quantity)) or recent_confirmed:
        raise ValueError('Current or later PRIMARY/independent fact protected')
    if claim['research_id']!=item['research_id'] or quantity['research_id']!=item['research_id']:
        raise ValueError('Derived research ID mismatch')
    for key in ('observation_id','document_id','article_id','article_version','original_evidence','evidence_location','source_url'):
        if claim.get(key)!=frozen.get(key):raise ValueError('Current CLAIM frozen lineage mismatch: '+key)
    if (obs['id'],obs['document_id'],str(obs['paragraph_id']),obs['quote'])!=(frozen['observation_id'],frozen['document_id'],str(frozen['evidence_location']['paragraph_id']),frozen['original_evidence']):
        raise ValueError('Current OBS exact frozen lineage mismatch')
    if (doc['source_article_id'],doc['source_version'],doc['url'])!=(frozen['article_id'],frozen['article_version'],frozen['source_url']):
        raise ValueError('Current research document exact source lineage mismatch')
    if quantity['source_expression']!=frozen['original_evidence'] or quantity['value']!=frozen['value']:
        raise ValueError('Current QUANTITY source expression/value changed since frozen review')
    loc=frozen['evidence_location'];quote=frozen['original_evidence']
    if loc.get('article_version')!=frozen['article_version'] or version['content_hash']!=loc.get('article_content_hash') or qv.quality_source_digest(version['document'])!=loc.get('article_document_sha256'):
        raise ValueError('Original AV content/document SHA mismatch')
    ps=[dict(id=str(p['id']),text=p['text']) for p in _paragraphs(version['document'])]
    if len({p['id'] for p in ps})!=len(ps):raise ValueError('Ambiguous original paragraph IDs')
    matches=[p for p in ps if p['id']==str(loc['paragraph_id'])]
    if len(matches)!=1:raise ValueError('Original frozen paragraph missing')
    text=matches[0]['text'];a,z=loc.get('character_start'),loc.get('character_end')
    if type(a) is not int or type(z) is not int or not 0<=a<z<=len(text) or text[a:z]!=quote or qv.sha(quote)!=loc.get('quote_sha256') or qv.sha(text)!=loc.get('paragraph_sha256'):
        raise ValueError('Exact original paragraph/quote/offset/SHA mismatch')
    for key,value in [('run_id',item['run_id']),('research_id',item['research_id']),('decision','INVALID_COMPOUND_EXTRACTION'),('original_value',frozen['value']),('original_evidence',quote),('full_context',text),('evidence_location',loc),('source_url',frozen['source_url'])]:
        if key=='source_url' and key not in review:continue  # Older transcripts omit only this redundant field; three URL bindings above remain mandatory.
        if review.get(key)!=value:raise ValueError('Actual review complete original context mismatch: '+key)
    return {'research_id':item['research_id'],'local_review_id':local['review_id'],'review_file_sha256':local['review_file_sha256'],'original_snapshot_sha256':local['original_snapshot_sha256'],'source_article_id':frozen['article_id'],'source_version':frozen['article_version'],'document_sha256':loc['article_document_sha256'],'paragraph_id':loc['paragraph_id'],'paragraph_sha256':loc['paragraph_sha256'],'quote_sha256':loc['quote_sha256'],'current_and_later_confirmed_facts_protected':True,'original_article_and_views_retained':True,'not_asserting_numeric_world_claim_false':True}

def _invalid_quarantine_archive_exists(c,kind,key,row,state):
    """An identical current full-row archive makes repeat application a no-op."""
    import json
    from pathlib import Path
    import wi_quantitative_transport as qv
    if not state or state['quality_status']!='QUARANTINED' or state['reason_code']!=INVALID_DERIVATION_REASON:return False
    archive=c.execute('SELECT * FROM corpus_record_archive WHERE decision_id=%s AND record_type=%s AND record_id=%s',(state['decision_id'],kind,key)).fetchone()
    if not archive:raise ValueError('Existing invalid quarantine lacks archive')
    if archive['record_sha256']!=cq.sha(row) or archive['full_row']!=json.loads(cq.canonical(row)):return False
    path=Path(archive['snapshot_path']).resolve()
    if not path.is_relative_to(cq.ROOT/'acceptance') or not path.is_file():raise ValueError('Existing invalid quarantine snapshot missing')
    run=c.execute('SELECT snapshot_sha256 FROM corpus_quality_runs WHERE run_id=(SELECT run_id FROM corpus_review_items WHERE decision_id=%s)',(state['decision_id'],)).fetchone()
    if not run or qv.sha(path.read_bytes())!=run['snapshot_sha256']:raise ValueError('Existing invalid quarantine snapshot SHA mismatch')
    if not any(x.get('record_type')==kind and x.get('record_id')==key and x.get('row')==archive['full_row'] for x in (json.loads(line) for line in path.read_text('utf-8').splitlines())):
        raise ValueError('Exact full row absent from invalid quarantine snapshot')
    return True

def quarantine_invalid_derivations(run_id, apply=False):
    """Default read-only; isolate only actual latest human-reviewed INVALID chains.

    Existing REMOVED rows are always retained as-is. Valid UNVERIFIED articles,
    attributed views, sources and immutable versions are not candidates.
    """
    import wi_quantitative_transport as qv
    from datetime import datetime,timezone
    if type(apply) is not bool:raise ValueError('Explicit boolean apply required')
    records=[];reasons={};checked=[];blocked=[];skipped_removed=[];skipped_quarantined=[];prior_active=0
    with db.connection() as c:
        if not apply:c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        if not c.execute('SELECT 1 FROM qv_items WHERE run_id=%s LIMIT 1',(run_id,)).fetchone():raise ValueError('Existing frozen run required')
        candidates=c.execute("SELECT * FROM qv_items WHERE run_id=%s AND reviewed_outcome='INVALID_COMPOUND_EXTRACTION' ORDER BY research_id"+(' FOR UPDATE' if apply else ''),(run_id,)).fetchall()
        if len(candidates)>20000:raise ValueError('Explicit finite cohort limit exceeded')
        for item in candidates:
            rid=item['research_id'];claim=c.execute('SELECT * FROM rq_claims WHERE research_id=%s'+(' FOR UPDATE' if apply else ''),(rid,)).fetchone()
            if not claim:blocked.append({'research_id':rid,'reason':'Current CLAIM row missing'});continue
            obs=c.execute('SELECT * FROM research_observations WHERE id=%s',(claim['observation_id'],)).fetchone()
            quantity=c.execute('SELECT * FROM rq_quantities WHERE research_id=%s',(rid,)).fetchone()
            triplet=[('CLAIM','rq_claims',claim,rid),('OBSERVATION','research_observations',obs,claim['observation_id']),('QUANTITY','rq_quantities',quantity,rid)]
            states={(kind,key):c.execute('SELECT * FROM corpus_record_state WHERE record_type=%s AND record_id=%s',(kind,key)).fetchone() for kind,table,row,key in triplet}
            remaining=[(kind,table,row,key) for kind,table,row,key in triplet if not states[(kind,key)] or states[(kind,key)]['quality_status']!='REMOVED']
            skipped_removed.extend({'research_id':rid,'record_type':kind,'record_id':key} for kind,table,row,key in triplet if states[(kind,key)] and states[(kind,key)]['quality_status']=='REMOVED')
            if not remaining:continue
            try:
                local=c.execute('SELECT * FROM qv_local_reviews WHERE run_id=%s AND research_id=%s ORDER BY created_at DESC,review_id DESC LIMIT 1',(run_id,rid)).fetchone()
                if not local or local['decision']!='INVALID_COMPOUND_EXTRACTION':raise ValueError('Latest actual local review is not INVALID')
                frozen=item['source_snapshot'];review=_invalid_actual_transcript(local,frozen)
                version=c.execute('SELECT document,content_hash FROM article_versions WHERE article_id=%s AND version=%s',(frozen['article_id'],frozen['article_version'])).fetchone()
                doc=c.execute('SELECT source_article_id,source_version,url FROM research_documents WHERE id=%s',(frozen['document_id'],)).fetchone()
                recent=bool(c.execute('SELECT id FROM rq_cases WHERE research_id=%s AND outcome=ANY(%s) AND created_at>=%s LIMIT 1',(rid,list(_INVALID_CONFIRMED),local['created_at'])).fetchone())
                proof=_validate_invalid_derivation_chain(item,local,review,claim,obs,quantity,version,doc,recent_confirmed=recent)
                pending=[]
                for kind,table,row,key in remaining:
                    if _invalid_quarantine_archive_exists(c,kind,key,row,states[(kind,key)]):
                        skipped_quarantined.append({'research_id':rid,'record_type':kind,'record_id':key});continue
                    pending.append((kind,table,row,key))
                for kind,table,row,key in pending:
                    state=states[(kind,key)]
                    if not state or state['quality_status']=='ACTIVE':prior_active+=1
                    rec={'record_type':kind,'record_id':key,'row':row,'table':table};records.append(rec)
                    reasons[(kind,key)]=cq.verdict('QUARANTINED',INVALID_DERIVATION_REASON,'已逐条人工复核并持久保存为INVALID的提取：该派生陈述不进入正式知识证据；不判原数字必假，不移除合法文章、原文或真实观点。'+local['reason'],**proof,physical_delete=False,archive_first=True)
                checked.append({'research_id':rid,'proof':proof,'eligible_record_types':[x[0] for x in pending]})
            except (ValueError,KeyError,TypeError,OSError) as exc:
                blocked.append({'research_id':rid,'reason':type(exc).__name__+': '+str(exc)[:600]})
        if len({(r['record_type'],r['record_id']) for r in records})!=len(records):raise ValueError('Shared invalid derived record requires explicit resolution')
        eligible=[{'record_type':r['record_type'],'record_id':r['record_id'],'current_full_row_sha256':cq.sha(r['row'])} for r in records]
        ids=sorted({x['research_id'] for x in checked if x['eligible_record_types']})
        result={'run_id':run_id,'rule_version':INVALID_DERIVATION_RULE,'apply':apply,'candidate_invalid_ids':len(candidates),'validated_invalid_ids':len(checked),'eligible_unique_ids':ids,'eligible_ids_sha256':qv.sha(qv.json_text(ids)),'eligible_derived_rows':len(records),'eligible_rows':eligible,'eligible_currently_active_rows':prior_active,'skipped_already_REMOVED_rows':skipped_removed,'skipped_identical_archived_QUARANTINED_rows':skipped_quarantined,'blocked_ids':blocked,'checked':checked,'new_derived_rows_quarantined':0,'new_active_rows_quarantined':0,'physical_rows_deleted':0,'article_versions_modified':False,'original_sources_modified':False,'external_fact_confirmations':0,'valid_UNVERIFIED_articles_untouched':True,'cohort_denominator_unchanged':True,'supplement_id':None}
        if not apply or not records:return result
        sid='qv-invalid-derivations-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        cq.review_supplement(records,lambda rec:reasons[(rec['record_type'],rec['record_id'])],INVALID_DERIVATION_RULE,sid)
        for rec in records:
            state=c.execute('SELECT * FROM corpus_record_state WHERE record_type=%s AND record_id=%s',(rec['record_type'],rec['record_id'])).fetchone()
            if not _invalid_quarantine_archive_exists(c,rec['record_type'],rec['record_id'],rec['row'],state):raise ValueError('Archive-first invalid derivation quarantine did not persist')
        for rid in ids:c.execute('UPDATE qv_items SET checkpoint=checkpoint||%s,updated_at=now() WHERE run_id=%s AND research_id=%s',(db.Jsonb({'formal_invalid_derivations_quarantined':True,'invalid_derivation_corpus_run_id':sid,'original_article_retained':True,'external_fact_confirmed':False}),run_id,rid))
        result.update(supplement_id=sid,new_derived_rows_quarantined=len(records),new_active_rows_quarantined=prior_active)
        return result

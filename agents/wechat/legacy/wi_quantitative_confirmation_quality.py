"""One explicitly reviewed source-bound downgrade; never confirms facts or edits body guards.

Preview is read-only. Apply requires the exact reviewed plan SHA. Intended for a
fresh single-thread CLI process; its local-review append shares the outer atomic
transaction and cannot commit before the claim/quantity downgrade.
"""
from pathlib import Path
from contextlib import contextmanager
import argparse,copy,hashlib,json,re,sys,threading
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_quantitative_transport as qv
from bs4 import BeautifulSoup
RUN='quantitative-all-5138-20261106'
RESEARCH_ID='a3a6a9afc36e7679974a96430f80cbcd'
SOURCE_URL='https://startup.aliyun.com/info/1092688.html'
PRIOR_CASE='5d0725679aee0b7d86949e8982483a70'
RULE='source-bound-existing-confirmation-downgrade-1.0'
P='PRIMARY_DISCLOSURE_CONFIRMED'
DECISION='UNRESOLVED_NEEDS_PRIMARY'
OUT=ROOT/'acceptance'/RUN/'alextang-review/a3-source-bound-confirmation-downgrade-v1'

def require(ok,why):
    if not ok:raise ValueError(why)
def digest(value):return qv.sha(qv.json_text(value))
def file_sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path,value):
    path=Path(path);require(path.resolve().is_relative_to(OUT.resolve()),'Output outside exact D acceptance scope')
    with path.open('x',encoding='utf8')as f:json.dump(value,f,ensure_ascii=False,indent=2,default=str)
    return {'path':str(path.resolve()),'sha256':file_sha(path)}
def read_review(path):
    path=Path(path).resolve();require(path.is_relative_to(OUT.resolve())and path.is_file(),'Review outside exact D acceptance scope')
    return json.loads(path.read_text('utf-8-sig')),file_sha(path)

def load_snapshot(c,lock=False):
    suffix=' FOR UPDATE'if lock else ''
    item=c.execute('SELECT * FROM qv_items WHERE run_id=%s AND research_id=%s'+suffix,(RUN,RESEARCH_ID)).fetchone();require(item is not None,'Fixed item missing')
    claim=c.execute('SELECT * FROM rq_claims WHERE research_id=%s'+suffix,(RESEARCH_ID,)).fetchone();quantity=c.execute('SELECT * FROM rq_quantities WHERE research_id=%s'+suffix,(RESEARCH_ID,)).fetchone();require(claim is not None and quantity is not None,'Existing claim/quantity missing')
    parent=c.execute('SELECT * FROM research_documents WHERE id=%s'+suffix,(claim['document_id'],)).fetchone()
    article=c.execute('SELECT * FROM articles WHERE id=%s'+suffix,(claim['article_id'],)).fetchone()
    frozen=c.execute('SELECT * FROM article_versions WHERE article_id=%s AND version=%s',(claim['article_id'],claim['article_version'])).fetchone()
    latest=c.execute('SELECT * FROM rq_cases WHERE research_id=%s ORDER BY review_sequence DESC LIMIT 1',(RESEARCH_ID,)).fetchone()
    local=c.execute('SELECT * FROM qv_local_reviews WHERE run_id=%s AND research_id=%s ORDER BY created_at DESC,review_id DESC LIMIT 1',(RUN,RESEARCH_ID)).fetchone()
    return {'qv_item':item,'claim':claim,'quantity':quantity,'parent_research_document':parent,'current_article':article,'frozen_article_version':frozen,'latest_case':latest,'previous_latest_local_review':local}

def validate_snapshot(snapshot,review,review_sha,expected_review_sha):
    require(review_sha==expected_review_sha,'Review file SHA changed')
    require(review.get('run_id')==RUN and review.get('research_id')==RESEARCH_ID,'Only the exact frozen cohort/ID is authorized')
    require(review.get('decision')==DECISION and len(review.get('reason',''))>=40,'Only substantive local UNRESOLVED downgrade is allowed')
    item=snapshot['qv_item'];claim=snapshot['claim'];quantity=snapshot['quantity'];parent=snapshot['parent_research_document'];article=snapshot['current_article'];version=snapshot['frozen_article_version'];case=snapshot['latest_case'];frozen=item['source_snapshot']
    require(item['run_id']==RUN and item['research_id']==RESEARCH_ID,'Frozen item scope mismatch')
    require(item['reviewed_outcome']==P and claim['verification_status']==P and quantity['verification_status']==P,'Current confirmation no longer exactly P')
    require(item['case_id']==PRIOR_CASE==case['id']==review.get('expected_prior_case_id')and case['outcome']==P,'More recent/different case or confirmation scope')
    require(digest(case)==review.get('expected_prior_case_sha256'),'Prior immutable case row SHA changed')
    require(snapshot['previous_latest_local_review'] is None,'A newer/preexisting local review must be explicitly reconciled')
    require(frozen['source_url']==SOURCE_URL==review.get('source_url')==claim['source_url']==item['source_url'],'Exact source URL mismatch')
    require(digest(frozen)==review.get('original_snapshot_sha256'),'Frozen original snapshot SHA changed')
    require((claim['article_id'],claim['article_version'],claim['observation_id'],claim['document_id'])==(frozen['article_id'],frozen['article_version'],frozen['observation_id'],frozen['document_id']),'Claim is not original frozen evidence')
    require(parent['id']==claim['document_id']and parent['source_article_id']==claim['article_id']and parent['source_version']==claim['article_version'],'Original research parent source binding changed')
    require(parent['body_complete']is False and parent['metadata_only']is False,'Expected retained partial body scope is no longer exact')
    scope=(parent.get('provenance')or{}).get('quality_scope_review')or{}
    require(scope.get('scope')=='INTRO_ONLY'and scope.get('full_original_not_obtained')is True,'No actual incomplete-original scope proof')
    require(article['url']==SOURCE_URL and article['analysis_allowed']is False and article['integrity_status']=='PARTIAL_CONTENT','Current article scope is not confirmed partial')
    require(version['article_id']==frozen['article_id']and version['version']==frozen['article_version'],'Immutable article version mismatch')
    loc=frozen['evidence_location'];doc=version['document'];paragraph=next((p['text']for p in doc['paragraphs']if p['id']==loc['paragraph_id']),None);quote=frozen['original_evidence']
    require(paragraph is not None and paragraph==review.get('full_context'),'Full original paragraph must match')
    require(qv.quality_source_digest(doc)==loc['article_document_sha256'],'Frozen full document SHA mismatch')
    require(version['content_hash']==loc['article_content_hash']and qv.sha(paragraph)==loc['paragraph_sha256']and qv.sha(quote)==loc['quote_sha256'],'Immutable body/paragraph/quote SHA mismatch')
    require(paragraph[loc['character_start']:loc['character_end']]==quote and review.get('evidence_location')==loc and claim['evidence_location']==loc,'Exact quote offsets/location mismatch')
    require(review.get('original_evidence')==quote==claim['original_evidence'],'Original quote changed')
    require(review.get('original_value')==frozen['value']==quantity['value'],'Original frozen quantity must not change')
    rawpath=Path(review.get('raw_body_path','')).resolve();require(rawpath.is_relative_to((ROOT/'runtime/public-responses').resolve())and rawpath.is_file(),'Actual raw source missing/outside archive')
    require(file_sha(rawpath)==review.get('raw_body_sha256')==scope.get('raw_body_sha256'),'Actual saved raw response SHA changed')
    soup=BeautifulSoup(rawpath.read_bytes(),'html.parser');title=review.get('DOM_title');titles=[n for n in soup.find_all('strong')if n.get_text(' ',strip=True)==title];require(len(titles)==1,'Exact numeric subsection title missing/ambiguous')
    title_node=titles[0];section=title_node.find_parent('section');require(section is not None and not title_node.find_parent(['nav','aside','blockquote','pre','code']),'Actual author subsection title scope missing')
    normalize=lambda x:re.sub(r'\s+','',x)
    require(normalize(quote).startswith(normalize(title))and normalize(quote)in normalize(section.get_text(' ',strip=True)),'Frozen evidence does not bind real title/description')
    rest=normalize(quote)[len(normalize(title)):];require('690'not in rest and '融资'not in rest,'Frozen quote has substantive numeric financing body beyond title; refuse generic downgrade')
    actual_body=review.get('separate_actual_body_quote','');body_nodes=[n for n in section.find_all('span')if actual_body in n.get_text(' ',strip=True)and not n.find_parent('strong')];require(bool(actual_body)and body_nodes and actual_body not in quote,'Separate complete author financing sentence must stay distinct')
    require(review.get('separate_body_research_id')=='aa739ef08bd17ee0711b0136522b12a1','Separate body evidence identity changed')
    return {'scope':'ONE_EXISTING_TITLE_DERIVED_CONFIRMATION_DOWNGRADE','run_id':RUN,'research_id':RESEARCH_ID,'old_status':P,'new_claim_and_quantity_status':'UNVERIFIED','new_qv_reviewed_outcome':DECISION,'new_body':False,'original_values_changed':False,'prior_case_sha256':digest(case),'frozen_snapshot_sha256':digest(frozen),'raw_body_sha256':file_sha(rawpath),'title_html_sha256':qv.sha(str(title_node)),'complete_body_sentence_remains_separate':True,'source_parent_body_flag_unchanged':True}

def preview(review_path):
    review,review_sha=read_review(review_path)
    with db.connection()as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY');snapshot=load_snapshot(c);proof=validate_snapshot(snapshot,review,review_sha,review_sha)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    preimage=save(OUT/('complete-preimage-'+stamp+'.json'),snapshot)
    plan={'schema':'source-bound-confirmation-downgrade-plan-1','rule_version':RULE,'run_id':RUN,'research_id':RESEARCH_ID,'review_path':str(Path(review_path).resolve()),'review_sha256':review_sha,'expected_prior_case_id':PRIOR_CASE,'expected_prior_case_sha256':digest(snapshot['latest_case']),'expected_previous_latest_local_review_id':None,'expected_local_review_id':qv.sha(qv.json_text([RUN,RESEARCH_ID,review_sha]))[:32],'snapshot_fingerprint':digest(snapshot),'complete_preimage':preimage,'proof':proof,'apply_requires_exact_plan_sha256':True,'production_status_changes':0,'network_requests':0}
    saved=save(OUT/('preview-plan-'+stamp+'.json'),plan)
    return {**saved,'plan':plan}

@contextmanager
def _same_transaction(c):
    require(threading.active_count()==1,'Apply must run in a fresh single-thread CLI process')
    old=db.connection
    @contextmanager
    def bound():yield c
    db.connection=bound
    try:yield
    finally:db.connection=old

def apply(plan_path,expected_plan_sha):
    plan_path=Path(plan_path).resolve();require(plan_path.is_relative_to(OUT.resolve())and file_sha(plan_path)==expected_plan_sha,'Exact reviewed plan SHA required')
    plan=json.loads(plan_path.read_text('utf8'));require(plan.get('rule_version')==RULE and plan.get('run_id')==RUN and plan.get('research_id')==RESEARCH_ID,'Plan scope mismatch')
    review,review_sha=read_review(plan['review_path']);require(review_sha==plan['review_sha256'],'Review mutated since preview')
    pre=Path(plan['complete_preimage']['path']);require(pre.resolve().is_relative_to(OUT.resolve())and file_sha(pre)==plan['complete_preimage']['sha256'],'Complete preimage missing or changed')
    require(digest(json.loads(pre.read_text('utf8')))==plan['snapshot_fingerprint'],'Preimage fingerprint mismatch')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ');audit_id=qv.sha(RULE+':'+RESEARCH_ID+':'+expected_plan_sha)[:32]
    commit_succeeded=False
    try:
        with db.connection()as c:
            snapshot=load_snapshot(c,lock=True)
            marker=(snapshot['quantity'].get('fields')or{}).get('confirmation_quality_downgrade')or{}
            if marker.get('plan_sha256')==expected_plan_sha:
                require(snapshot['claim']['verification_status']=='UNVERIFIED'and snapshot['claim']['verified_at']is None and snapshot['quantity']['verification_status']=='UNVERIFIED'and snapshot['qv_item']['reviewed_outcome']==DECISION,'Idempotent state does not match actual downgrade')
                require(snapshot['previous_latest_local_review']['review_id']==plan['expected_local_review_id']and c.execute('SELECT id FROM rq_rule_audits WHERE id=%s',(audit_id,)).fetchone(),'Idempotent review/audit proof missing')
                return {'idempotent':True,'new_rows':0,'plan_sha256':expected_plan_sha,'research_id':RESEARCH_ID}
            require(digest(snapshot)==plan['snapshot_fingerprint'],'CAS snapshot changed after preview; regenerate a new archive/plan')
            proof=validate_snapshot(snapshot,review,review_sha,plan['review_sha256'])
            # Reuse the original strict local-review path on this same outer
            # transaction. No intermediate commit or parent-body guard bypass.
            with _same_transaction(c):local=qv.record_local_review(RUN,RESEARCH_ID,DECISION,review['reason'],plan['review_path'])
            require(local['review_id']==plan['expected_local_review_id'],'Deterministic local review ID differs')
            latest=c.execute('SELECT review_id,decision FROM qv_local_reviews WHERE run_id=%s AND research_id=%s ORDER BY created_at DESC,review_id DESC LIMIT 1',(RUN,RESEARCH_ID)).fetchone();require(latest['review_id']==local['review_id']and latest['decision']==DECISION,'Latest local review is not the required unresolved review')
            require(c.execute('SELECT id FROM rq_cases WHERE research_id=%s ORDER BY review_sequence DESC LIMIT 1',(RESEARCH_ID,)).fetchone()['id']==PRIOR_CASE,'A later case appeared; refuse downgrade')
            old={'claim_verification_status':snapshot['claim']['verification_status'],'claim_verified_at':snapshot['claim']['verified_at'],'quantity_verification_status':snapshot['quantity']['verification_status'],'qv_reviewed_outcome':snapshot['qv_item']['reviewed_outcome'],'prior_case_id':PRIOR_CASE}
            new={'claim_verification_status':'UNVERIFIED','claim_verified_at':None,'quantity_verification_status':'UNVERIFIED','qv_reviewed_outcome':DECISION,'local_review_id':local['review_id'],'retained_historical_P_case_id':PRIOR_CASE,'plan_sha256':expected_plan_sha,'preimage_path':str(pre),'preimage_sha256':plan['complete_preimage']['sha256']}
            c.execute('INSERT INTO rq_rule_audits(id,research_id,old_value,new_value,rule_version,reason) VALUES(%s,%s,%s,%s,%s,%s)',(audit_id,RESEARCH_ID,db.Jsonb(json.loads(qv.json_text(old))),db.Jsonb(new),RULE,review['reason']))
            require(c.execute('UPDATE rq_claims SET verification_status=%s,verified_at=NULL WHERE research_id=%s AND verification_status=%s RETURNING research_id',('UNVERIFIED',RESEARCH_ID,P)).fetchone(),'Claim CAS confirmation changed')
            receipt={'plan_sha256':expected_plan_sha,'review_id':local['review_id'],'rule_audit_id':audit_id,'historical_P_case_id':PRIOR_CASE,'complete_preimage_path':str(pre),'original_value_preserved':True,'body_flags_preserved':True,'new_primary_confirmation':False}
            require(c.execute("UPDATE rq_quantities SET verification_status=%s,fields=fields||jsonb_build_object('confirmation_quality_downgrade',%s::jsonb) WHERE research_id=%s AND verification_status=%s RETURNING research_id",('UNVERIFIED',db.Jsonb(receipt),RESEARCH_ID,P)).fetchone(),'Quantity CAS confirmation changed')
            c.execute("UPDATE qv_items SET checkpoint=checkpoint||jsonb_build_object('source_bound_confirmation_downgrade',%s::jsonb),updated_at=now() WHERE run_id=%s AND research_id=%s",(db.Jsonb(receipt),RUN,RESEARCH_ID))
            after=load_snapshot(c)
            for key in snapshot['claim']:
                if key not in ['verification_status','verified_at']:require(digest(after['claim'].get(key))==digest(snapshot['claim'].get(key)),'Claim nonstatus field changed: '+key)
            for key in snapshot['quantity']:
                if key not in ['verification_status','fields']:require(digest(after['quantity'].get(key))==digest(snapshot['quantity'].get(key)),'Quantity nonstatus field changed: '+key)
            for key in ['parent_research_document','current_article','frozen_article_version','latest_case']:require(digest(after[key])==digest(snapshot[key]),'Historical/source row changed: '+key)
            require(after['qv_item']['source_snapshot']==snapshot['qv_item']['source_snapshot']and after['qv_item']['case_id']==PRIOR_CASE,'Frozen snapshot/historical case link changed')
            require(after['claim']['verification_status']=='UNVERIFIED'and after['claim']['verified_at']is None and after['quantity']['verification_status']=='UNVERIFIED'and after['qv_item']['reviewed_outcome']==DECISION,'Final downgraded status not coherent')
            committed={'research_id':RESEARCH_ID,'plan_sha256':expected_plan_sha,'rule_audit_id':audit_id,'local_review_id':local['review_id'],'old':old,'new':new,'proof':proof,'quantity_receipt':receipt,'after_state_fingerprint':digest(after),'production_changes':'one existing claim/quantity status only; appended local review and rule audit; preserved all values/cases/source scope','network_requests':0}
        commit_succeeded=True
        return save(OUT/('actual-apply-receipt-'+stamp+'.json'),committed)
    except Exception as exc:
        save(OUT/('failed-apply-transaction-'+stamp+'.json'),{'research_id':RESEARCH_ID,'plan_sha256':expected_plan_sha,'error_type':type(exc).__name__,'error':str(exc),'transaction_rolled_back':not commit_succeeded,'database_commit_succeeded':commit_succeeded,'network_requests':0})
        raise

def main():
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['preview','apply']);parser.add_argument('path');parser.add_argument('--expected-plan-sha');a=parser.parse_args()
    result=preview(a.path)if a.command=='preview'else apply(a.path,a.expected_plan_sha)
    print(json.dumps(result,ensure_ascii=False,default=str))
if __name__=='__main__':main()

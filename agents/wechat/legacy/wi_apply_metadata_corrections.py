"""Apply explicit title/date metadata patches with unchanged body hashes."""
from __future__ import annotations
import argparse,copy,hashlib,json,sys
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_article_quality as q
from wi_batch_offline_reparse import use_connection
from wi_channels import sanitize

def execute(plan_path):
    plan_path=Path(plan_path).resolve();plan=json.loads(plan_path.read_text('utf-8'));folder=plan_path.parent
    for item in plan['entries']:
        p=Path(item['preimage_path'])
        if hashlib.sha256(p.read_bytes()).hexdigest()!=item['preimage_sha256']:raise ValueError('Durable preimage SHA changed')
        before=json.loads(p.read_text('utf-8'))
        if q.digest(before['proposed_fields'])!=q.digest(item['fixes']):raise ValueError('Proposed metadata fields differ from saved preimage')
    tasks=[]
    with db.connection() as conn:
        for item in plan['entries']:
            key='metadata-only:'+item['article_id']+':'+str(item['expected_version'])+':'+q.digest(item['fixes'])
            payload={'article_id':item['article_id'],'expected_version':item['expected_version'],'expected_content_hash':item['expected_content_hash'],
                'preimage_path':item['preimage_path'],'preimage_sha256':item['preimage_sha256'],'fixes':item['fixes'],
                'executor':str(Path(__file__).resolve()),'network_requests':0,'new_article':False,'new_body':False}
            job=conn.execute("INSERT INTO jobs(id,kind,payload,dedupe_key,paused,channel_id,max_attempts) VALUES(%s,'metadata_correction',%s,%s,true,'local_processing',1) ON CONFLICT(dedupe_key) DO UPDATE SET dedupe_key=EXCLUDED.dedupe_key RETURNING id",
                (db.uid(),db.Jsonb(payload),key)).fetchone()
            tasks.append((item,job['id']))
    stamp=datetime.now(q.BJ).strftime('%Y%m%d-%H%M%S%f');checkpoint=folder/('metadata-execution-'+stamp+'.jsonl');receipts=[]
    with checkpoint.open('x',encoding='utf-8') as stream:
        for index,(item,jid) in enumerate(tasks,1):
            try:
                preimage=json.loads(Path(item['preimage_path']).read_text('utf-8'));original=preimage['article_row'];newtitle=next((f['new'] for f in item['fixes'] if f['field']=='title'),original['title'])
                with db.connection() as conn:
                    conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('body:'+item['expected_content_hash']+'|'+original['source_kind']+'|'+newtitle,))
                    conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(original['identity_key'],))
                    row=conn.execute('SELECT * FROM articles WHERE id=%s FOR UPDATE',(item['article_id'],)).fetchone()
                    job=conn.execute('SELECT * FROM jobs WHERE id=%s FOR UPDATE',(jid,)).fetchone()
                    if job['status']=='completed':
                        receipt={'job_id':jid,'article_id':item['article_id'],'operation':'PRIOR_JOB_REUSED'}
                    else:
                        oldhash=q.digest(row['document'])
                        matching=conn.execute('SELECT * FROM article_eligibility_reviews WHERE article_id=%s AND article_version=%s AND document_hash=%s AND reviewer_version=%s ORDER BY reviewed_at DESC',
                            (row['id'],row['version'],oldhash,q.eligibility_policy_version())).fetchall()
                        excluded=bool(matching and matching[0]['article_eligible'] is False)
                        changed=(row['version']!=item['expected_version'] or row['content_hash']!=item['expected_content_hash'] or oldhash!=item['expected_document_hash'])
                        if changed or excluded or not q.assess_article(row)['text_complete']:
                            receipt={'job_id':jid,'article_id':row['id'],'operation':'SKIPPED_CHANGED_OR_EXCLUDED','current_version':row['version'],'manually_excluded':excluded,'new_body':False}
                            conn.execute("UPDATE jobs SET status='blocked',business_state='BLOCKED',paused=true,result=%s,error='Source changed or current genre/body not eligible; review required',updated_at=now() WHERE id=%s",(db.Jsonb(receipt),jid))
                        else:
                            doc=copy.deepcopy(row['document']);fields=[]
                            for fix in item['fixes']:
                                if fix['field'] not in ('title','published_at') or row.get(fix['field'])!=fix['old']:raise ValueError('Expected original metadata changed')
                                doc[fix['field']]=fix['new'];fields.append(fix)
                            oldaudit=copy.deepcopy(doc.get('metadata',{}).get('new_metadata_audit'))
                            audit={'operation':'METADATA_ONLY_TITLE_DATE_CORRECTION','corrected_at':datetime.now(timezone.utc).isoformat(),
                                'source_article_version':row['version'],'source_document_hash':oldhash,'unchanged_content_hash':row['content_hash'],
                                'source_facts_version':row['version'],'preimage_path':item['preimage_path'],'preimage_sha256':item['preimage_sha256'],
                                'fields':fields,'network_requests':0,'actual_request_sent':False,'current_http_status':None,
                                'new_article':False,'new_body':False,'prior_metadata_audit':oldaudit}
                            doc.setdefault('metadata',{})['new_metadata_audit']=audit
                            restored=copy.deepcopy(doc);restored['title']=row['document'].get('title');restored['published_at']=row['document'].get('published_at')
                            if 'new_metadata_audit' in row['document'].get('metadata',{}):restored['metadata']['new_metadata_audit']=oldaudit
                            else:restored['metadata'].pop('new_metadata_audit',None)
                            if q.digest(restored)!=oldhash:raise ValueError('Unexpected nonmetadata document change')
                            for field in ('markdown','html','paragraphs','tables','links','assets','content_hash','integrity_checks','integrity_status','analysis_allowed','source_kind'):
                                if doc.get(field)!=row['document'].get(field):raise ValueError('Body/source field changed: '+field)
                            prior=conn.execute('SELECT * FROM article_versions WHERE article_id=%s AND version=%s',(row['id'],row['version'])).fetchone()
                            if q.digest(prior['document'])!=oldhash or prior['content_hash']!=row['content_hash']:raise ValueError('Immutable preimage mismatches current')
                            oldversionhash=q.digest(prior);newver=conn.execute('SELECT COALESCE(max(version),0)+1 v FROM article_versions WHERE article_id=%s',(row['id'],)).fetchone()['v']
                            conn.execute("UPDATE jobs SET status='running',business_state='RUNNING',paused=false,attempts=attempts+1,updated_at=now() WHERE id=%s",(jid,))
                            conn.execute('INSERT INTO article_versions(id,article_id,version,document,content_hash) VALUES(%s,%s,%s,%s,%s)',(db.uid(),row['id'],newver,db.Jsonb(doc),row['content_hash']))
                            conn.execute('UPDATE articles SET title=%s,published_at=%s,document=%s,version=%s WHERE id=%s',(doc.get('title'),doc.get('published_at'),db.Jsonb(doc),newver,row['id']))
                            with use_connection(conn):
                                q.record_article_quality(row['id'])
                            # Preserve any applicable current-policy negative evidence in
                            # the new metadata version without changing the actual body.
                            inherited=[]
                            for oldreview in matching:
                                if oldreview['article_eligible'] is not False:continue
                                result={k:oldreview[k] for k in ('article_eligible','kind','reason','evidence_quotes','reviewer_version')}
                                result['inherited_from_review_id']=oldreview['id'];reviewhash=q.digest(result)
                                conn.execute("""INSERT INTO article_eligibility_reviews(id,article_id,article_version,document_hash,article_eligible,kind,reason,evidence_quotes,reviewer_version,review_hash,reviewed_at)
                                    VALUES(%s,%s,%s,%s,false,%s,%s,%s,%s,%s,clock_timestamp())
                                    ON CONFLICT(article_id,article_version,document_hash,reviewer_version,review_hash) DO NOTHING""",
                                    (db.uid(),row['id'],newver,q.digest(doc),oldreview['kind'],oldreview['reason'],db.Jsonb(oldreview['evidence_quotes']),oldreview['reviewer_version'],reviewhash))
                                inherited.append(oldreview['id'])
                            after=conn.execute('SELECT * FROM articles WHERE id=%s',(row['id'],)).fetchone();oldafter=conn.execute('SELECT * FROM article_versions WHERE article_id=%s AND version=%s',(row['id'],row['version'])).fetchone()
                            if after['content_hash']!=row['content_hash'] or q.digest(oldafter)!=oldversionhash:raise ValueError('Body hash or original immutable version changed')
                            if after['last_checked_at']!=row['last_checked_at']:raise ValueError('Metadata operation must not imply a new source request')
                            receipt={'job_id':jid,'article_id':row['id'],'operation':'METADATA_ONLY_VERSION_APPENDED','old_version':row['version'],'new_version':newver,
                                'old_document_hash':oldhash,'new_document_hash':q.digest(doc),'unchanged_body_content_hash':row['content_hash'],'old_version_unchanged':True,
                                'fields':fields,'preimage_path':item['preimage_path'],'preimage_sha256':item['preimage_sha256'],
                                'inherited_false_reviews':inherited,'network_requests':0,'actual_request_sent':False,'current_http_status':None,'new_article':False,'new_body':False}
                            conn.execute("UPDATE jobs SET status='completed',business_state='COMPLETED',paused=false,result=%s,error='',updated_at=now() WHERE id=%s",(db.Jsonb(receipt),jid))
                            if conn.execute('SELECT count(*) n FROM article_acquisition_observations WHERE job_id=%s',(jid,)).fetchone()['n']!=0:raise ValueError('Metadata correction must not create source fetch observations')
                receipts.append(receipt)
            except Exception as error:
                receipt={'job_id':jid,'article_id':item['article_id'],'operation':'FAILED_REVIEW_REQUIRED','error':sanitize(str(error)),'new_body':False,'network_requests':0}
                with db.connection() as conn:conn.execute("UPDATE jobs SET status='failed',business_state='FAILED',paused=true,error=%s,result=%s,updated_at=now() WHERE id=%s",(receipt['error'],db.Jsonb(receipt),jid))
                receipts.append(receipt)
            stream.write(json.dumps(receipt,ensure_ascii=False,default=str)+'\n');stream.flush()
            if index==1 or index%10==0:print(json.dumps({'processed':index,'total':len(tasks),'operations':dict(Counter(x['operation'] for x in receipts))}),flush=True)
    report={'completed_at':datetime.now(q.BJ).isoformat(),'plan':str(plan_path),'complete_preimages':plan['preimages_saved'],'operations':dict(Counter(x['operation'] for x in receipts)),
        'receipts':receipts,'network_requests':0,'new_article':False,'new_body':False,'global_application_modules_modified':False}
    path=folder/('metadata-execution-'+stamp+'.json');path.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),'utf-8')
    return {'path':str(path),'checkpoint':str(checkpoint),'operations':report['operations'],'preimages':plan['preimages_saved'],'network_requests':0,'new_body':False}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--plan',type=Path,required=True);a=p.parse_args();print(json.dumps(execute(a.plan),ensure_ascii=False))


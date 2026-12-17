"""Durable candidate batches across directory pages, using existing batch_items."""
import hashlib,json
from psycopg.types.json import Jsonb
import wi_db as db
import wechat_collector_shared as core
from wi_channels import sanitize


def choose(rows,force=False):
    """Resume an assigned batch first; never mix its tail with a new batch."""
    assigned=next((r['metadata'].get('body_batch_id') for r in rows if r['metadata'].get('body_batch_id')),None)
    if assigned:return assigned,[r for r in rows if r['metadata'].get('body_batch_id')==assigned]
    if len(rows)<20 and not force:return None,[]
    selected=rows[:20]
    if not selected:return None,[]
    raw='|'.join(r['plan_id']+':'+r['request_key']+':'+r['provider_article_id'] for r in selected)
    return hashlib.sha256(raw.encode()).hexdigest()[:32],selected


def flush(plan,account,stop,force=False):
    pid=plan['plan_id'];p=plan['request'];pages={}
    while not stop.is_set():
        with db.connection() as c:
            rows=c.execute("SELECT * FROM wechat_agent_business.batch_items WHERE plan_id=%s AND status='BODY_PENDING' ORDER BY request_key,provider_article_id FOR UPDATE",(pid,)).fetchall()
            batch,selected=choose(rows,force)
            if not selected:return
            for row in selected:
                c.execute('UPDATE wechat_agent_business.batch_items SET metadata=metadata || %s WHERE plan_id=%s AND request_key=%s AND provider_article_id=%s',
                          (Jsonb({'body_batch_id':batch}),pid,row['request_key'],row['provider_article_id']))
        for row in selected:
            if stop.is_set():return
            key=row['request_key'];provider_id=row['provider_article_id']
            try:
                if key not in pages:
                    text=json.loads((core.CACHE/(key+'.json')).read_text('utf-8'))['text']
                    pages[key]={a['provider_article_id']:a for a in core.parse_page(text)[0]}
                item=pages[key].get(provider_id)
                if item is None:raise ValueError('CACHE_ARTICLE_MISSING')
                saved=core.save_body(account,item,p['start_date'],p['end_date'],str(core.CACHE/(key+'.json')))
            except Exception as exc:
                # Missing evidence is a repairable failure, never a reason to pay again.
                saved={'status':'FETCH_FAILED','error':sanitize(str(exc))[:700]}
            with db.connection() as c:
                c.execute('UPDATE wechat_agent_business.batch_items SET status=%s,article_id=%s,error=%s,updated_at=now() WHERE plan_id=%s AND request_key=%s AND provider_article_id=%s',
                          (saved['status'],saved.get('article_id'),saved.get('error'),pid,key,provider_id))
                if saved.get('article_id'):
                    from wechat_corpus_membership import attach
                    attach(c,saved['article_id'])
                    c.execute('''INSERT INTO wechat_agent_business.business_extraction_jobs(article_id,content_hash,batch_key,status)
                    SELECT id,content_hash,%s,'MANUAL_EXTRACT_QUEUED' FROM articles WHERE id=%s
                    ON CONFLICT(article_id) DO UPDATE SET content_hash=excluded.content_hash,batch_key=excluded.batch_key,
                    status='MANUAL_EXTRACT_QUEUED',attempts=0,error=NULL,checkpoint='{}',updated_at=now()
                    WHERE wechat_agent_business.business_extraction_jobs.content_hash!=excluded.content_hash''',(batch,saved['article_id']))
        # Per-item state is committed; restart only visits the remaining BODY_PENDING rows.

def sync_counts(pid,result):
    counts={r['status']:r['n'] for r in db.rows('SELECT status,count(*) n FROM wechat_agent_business.batch_items WHERE plan_id=%s GROUP BY status',(pid,))}
    result.update(saved=counts.get('SAVED',0),updated=counts.get('BODY_UPDATED',0),existing=counts.get('EXISTING',0),
                  body_pending=counts.get('BODY_PENDING',0),no_body=sum(n for status,n in counts.items() if status in ('FETCH_FAILED','ACCESS_RESTRICTED','TITLE_ONLY','NO_BODY','AUTH_REQUIRED')))

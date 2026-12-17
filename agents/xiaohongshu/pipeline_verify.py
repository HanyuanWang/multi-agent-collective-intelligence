"""Actual free public search and source reads, with durable query and error provenance.

Search results are never facts. Literal matches are conservative field support, not legal identity.
No XHS requests, session borrowing, paid APIs, captcha retries, or model-memory verification.
"""
import json,re,uuid,urllib.request,urllib.parse,xml.etree.ElementTree as ET
import pg_store as s
import durable_pipeline as p
from psycopg.types.json import Jsonb
from public_verify import fetch,source,valid_public_url,Redirects

def relevant_results(query,results):
    subjects=re.findall(r'"([^\"]{2,})"',query)
    if subjects:
        results=[r for r in results if all(t.casefold() in ((r.get('title') or '')+' '+(r.get('snippet') or '')).casefold() for t in subjects)]
        if not results:raise RuntimeError('SEARCH_RESULT_RELEVANCE_FAILURE: no result contains requested subject; no fact verified')
    return results

def search(query):
    url='https://www.bing.com/search?format=rss&q='+urllib.parse.quote(query)
    request=urllib.request.Request(url,headers={'User-Agent':'VentureIntelligence/1.0 public research'})
    with urllib.request.build_opener(Redirects).open(request,timeout=15) as r:
        data=r.read(400000)
    root=ET.fromstring(data)
    results=[{'title':x.findtext('title'),'url':x.findtext('link'),'snippet':x.findtext('description')} for x in root.findall('.//item')][:6]
    return url,relevant_results(query,results)

def field_support(event,content):
    name=event.get('subject') or ''
    paragraphs=[x.strip() for x in content.splitlines() if x.strip()]
    # Contiguous local context preserves role/dates; unrelated paragraphs cannot substantiate the event.
    contexts=['\n'.join(paragraphs[max(0,i-1):i+3])[:3500] for i,x in enumerate(paragraphs) if name and name.casefold() in x.casefold()]
    action=r'融资|领投|跟投|投资|funding|raised|financing' if event['kind']=='funding' else r'公司|团队|创业|发布|上线|开源|合作|客户|company|launch|found|model'
    q=next((x for x in contexts if re.search(action,x,re.I)),None)
    if not q:return {},None,'UNVERIFIED'
    f={'subject':{'claimed':name,'supported':True}}
    for key,value in event['fields'].items():
        if not value:continue
        if key=='status':
            supported=value=='completed_claim' and bool(re.search(r'完成.{0,40}融资|获得.{0,40}融资|has raised|have raised|we raised|closed.{0,30}round',q,re.I)) and not re.search(r'尚未|拟|计划|意向|条件|subject to|agreement|agreed',q,re.I)
        elif isinstance(value,list):supported=all(v in q for v in value)
        else:supported=str(value).casefold() in q.casefold()
        f[key]={'claimed':value,'supported':supported}
    # Missing fields, unmatched precision, or similar rounds are not contradictions by themselves.
    return f,q,'PARTIALLY_VERIFIED'

def record(c,t,query,ev=None,url=None,sid=None,quote=None,fields=None,result='UNVERIFIED',error=None,provider='bing_rss+public_html',network=True):
    return c.execute('''INSERT INTO pipeline_verifications(task_id,note_id,event_id,search_query,provider,source_url,source_id,quote,field_results,conclusion,error,network_executed)
       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',(t['id'],t['note_id'],ev['id'] if ev else None,query,provider,url,sid,quote,Jsonb(fields or {}),result,error,network)).fetchone()['id']

def verify_one(note_id=None):
    item=p.claim_task('VERIFY',note_id)
    if not item:return None
    t,aid=item
    try:
        with s.db() as c:
            events=c.execute("SELECT * FROM candidate_events WHERE note_id=%s ORDER BY CASE WHEN kind='funding' THEN 0 ELSE 1 END,created_at",(t['note_id'],)).fetchall()
            names=[r['name'] for r in c.execute('SELECT DISTINCT name FROM candidate_entities WHERE note_id=%s',(t['note_id'],))]
        if not names:
            with s.db() as c:
                record(c,t,'',error='NO_NAMED_ENTITY_TO_VERIFY',network=False,provider='not_executed')
                p.finish(c,t,aid,{'conclusion':'UNVERIFIED','network_queries':0,'reason':'no_named_entity'});p.enqueue(c,t['note_id'],'UPSERT',t['revision']+':verified')
            return {'note_id':t['note_id'],'conclusion':'UNVERIFIED','network_queries':0}
        # Each additional subject has a distinct durable query task, even in a roundup note.
        ev=next((e for e in events if e['subject']),None)
        subject=ev['subject'] if ev else names[0]
        if ':subject:' in t['revision']:
            subject=urllib.parse.unquote(t['revision'].partition(':subject:')[2])
            events=[e for e in events if e['subject']==subject]
            ev=next(iter(events),None)
        else:
            with s.db() as c:
                for other in sorted(set(names+[e['subject'] for e in events if e['subject']])-{subject}):
                    p.enqueue(c,t['note_id'],'VERIFY',t['revision']+':subject:'+urllib.parse.quote(other,safe=''))
            events=[e for e in events if e['subject'] in (None,subject)]
        query='"'+subject+'" '+('融资 投资 官方' if ev and ev['kind']=='funding' else '公司 产品 创始人 官网')
        with s.db() as c:
            query_id=record(c,t,query,ev,error='REQUEST_STARTED',network=False)
        results=[];search_error=None
        try:
            search_url,results=search(query)
            with s.db() as c:c.execute('UPDATE pipeline_verifications SET source_url=%s,field_results=%s,error=NULL,network_executed=true WHERE id=%s',(search_url,Jsonb({'search_results':results,'index_only':True}),query_id))
        except Exception as e:
            search_error=type(e).__name__+':'+str(e)[:160]
            with s.db() as c:c.execute('UPDATE pipeline_verifications SET error=%s,network_executed=true WHERE id=%s',(search_error,query_id))
        results=[r for r in results if subject.casefold() in ((r.get('title') or '')+' '+(r.get('snippet') or '')).casefold()]
        with s.db() as c:
            # Previously known exact sources can still be READ when search is unavailable.
            known=c.execute('''SELECT DISTINCT v.url,v.source_type FROM verification_sources v
               JOIN strict_lead_candidates l ON l.verified_source_id=v.id WHERE l.note_id=%s
               UNION SELECT DISTINCT v.url,v.source_type FROM verification_sources v JOIN candidate_field_reviews r ON r.source_id=v.id
               JOIN strict_lead_candidates l ON l.id=r.candidate_id WHERE l.note_id=%s''',(t['note_id'],t['note_id'])).fetchall()
            known += c.execute("SELECT DISTINCT url,source_type FROM verification_sources WHERE source_type NOT IN ('search_index_only') AND content ILIKE %s AND url NOT LIKE 'https://www.bing.com/%%' LIMIT 3",('%'+subject.replace('%','\\%').replace('_','\\_')+'%',)).fetchall()
            formal=c.execute('''SELECT lp.investment_event_id,lp.source_id FROM lead_publications lp
               JOIN strict_lead_candidates l ON l.id=lp.candidate_id WHERE l.note_id=%s''',(t['note_id'],)).fetchall()
        urls=[]
        for x in [*known,*results]:
            u=x.get('url')
            if not u or u in urls:continue
            host=urllib.parse.urlsplit(u).hostname or ''
            if host.endswith(('xiaohongshu.com','xhslink.com','bing.com')):continue
            urls.append(u)
        matches=0;read_errors=[];verified=0
        for url in urls[:2]:
            try:
                adapter='public_url:'+p.digest(url)
                with s.db() as c:
                    paused=c.execute("SELECT reason FROM adapter_status WHERE provider=%s AND NOT enabled AND checked_at>now()-interval '1 day'",(adapter,)).fetchone()
                    if paused:
                        record(c,t,query,ev,url,error='SOURCE_PAUSED_AFTER_ACCESS_RESTRICTION',network=False);continue
                title,content,_=fetch(url)
                with s.db() as c:
                    sid=source(c,url,'public_pipeline_read',title,content)
                    for event in events:
                        fields,quote,result=field_support(event,content)
                        # Reusing a prior explicit field-reviewed publication is permitted only after a real read,
                        # and never upgrades other events or sources based on a name alone.
                        if event['kind']=='funding' and event['formal_event_id'] and any(x['investment_event_id']==event['formal_event_id'] for x in formal) and quote and fields and all(v['supported'] for v in fields.values()) and any(x['url']==url for x in known):
                            result='VERIFIED';verified+=1
                        record(c,t,query,event,url,sid,quote,fields,result)
                        if quote:
                            matches+=1
                            c.execute("UPDATE candidate_events SET verification_status=%s WHERE id=%s AND verification_status NOT IN ('VERIFIED','CONFLICTED','EXTRACTION_ERROR')",(result,event['id']))
                    if not events:record(c,t,query,url=url,sid=sid,result='UNVERIFIED',error='NO_EXTRACTED_EVENT')
            except Exception as e:
                error=type(e).__name__+':'+str(e)[:160];read_errors.append(error)
                with s.db() as c:
                    record(c,t,query,ev,url,error=error)
                    if any(x in error for x in ('HTTP_403','HTTP_429','VERIFICATION_REQUIRED')):
                        c.execute("INSERT INTO adapter_status(provider,enabled,status,reason) VALUES(%s,false,'access_restricted',%s) ON CONFLICT(provider) DO UPDATE SET enabled=false,status='access_restricted',reason=excluded.reason,checked_at=now()",('public_url:'+p.digest(url),error))
        conclusion='VERIFIED' if verified else 'PARTIALLY_VERIFIED' if matches else 'UNVERIFIED'
        with s.db() as c:
            details={'conclusion':conclusion,'network_queries':1,'source_read_attempts':min(2,len(urls)),'supported_events':matches,'errors':read_errors,'search_error':search_error}
            p.finish(c,t,aid,details);p.enqueue(c,t['note_id'],'UPSERT',t['revision']+':verified')
            # Transport failures retain a bounded, next-day recheck. No result never means false/nonexistent.
            if search_error and not matches and t['attempts']<p.policy()['verification_max_attempts']-1:
                c.execute("UPDATE pipeline_tasks SET status='deferred',outcome='UNVERIFIED',error=%s,next_run=now()+interval '1 day' WHERE id=%s",(search_error,t['id']))
        return {'note_id':t['note_id'],**details}
    except Exception as e:
        p.fail(t,aid,e);return {'note_id':t['note_id'],'error':type(e).__name__+':'+str(e)[:200]}

if __name__=='__main__':
    import argparse
    a=argparse.ArgumentParser();a.add_argument('--note-id');a.add_argument('--limit',type=int,default=1);args=a.parse_args()
    for _ in range(args.limit):
        out=verify_one(args.note_id)
        if out is None:break
        print(json.dumps(out,ensure_ascii=False),flush=True)

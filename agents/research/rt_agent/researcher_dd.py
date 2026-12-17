"""Single-author, checkpointed evidence review. No implicit model calls or next author."""
import hashlib,json,uuid
from datetime import datetime,timezone
from pathlib import Path
METRICS={'research_output','research_impact','originality','engineering','education','commercialization'}
STAGES=('local_profile','identity','bibliography','representative_papers','collaborators','assets','companies','scoring','review')
REQUIRED={'identity','education','employment','bibliography','collaborators','assets','companies','investment'}
def validate(d):
    if not REQUIRED<=set(d['sections']):raise ValueError('Missing required investigation sections')
    sources=d['sources'];keys=set(sources)
    for key,s in sources.items():
        if '\x00' in s['text'] or '\x00' in s['quote']:raise ValueError('Normalize PDF NUL extraction artifacts before publication; preserve raw PDF')
        if not s['url'].startswith(('https://','http://')) or not s['quote'] or s['quote'] not in s['text']:raise ValueError('Invalid preserved source '+key)
        if datetime.fromisoformat(s['checked_at'].replace('Z','+00:00')).tzinfo is None:raise ValueError('Source timestamp needs timezone')
    def refs(x):
        ids=x.get('evidence_ids',[])
        if not set(ids)<=keys:raise ValueError('Unknown evidence reference')
        return ids
    for f in d['fields']:
        if f['status'] not in {'verified','partial','insufficient','conflict'}:raise ValueError('Invalid field status')
        if f['status'] in {'verified','partial','conflict'} and not refs(f):raise ValueError('Field lacks evidence')
    if len({f['key'] for f in d['fields']})!=len(d['fields']):raise ValueError('Duplicate field key')
    reviews=d['paper_reviews']
    preliminary=d.get('review_mode') in ('cached_preliminary','network_preliminary')
    if preliminary and (d['acceptance_status']!='partial' or not d.get('gaps')):raise ValueError('Cached preliminary cannot pass full diligence')
    if (len(reviews)<3 and not preliminary) or len({p['key'] for p in reviews})!=len(reviews):raise ValueError('Need 3 unique representative paper reviews')
    for p in reviews:
        if not refs(p) or not {'publication','contribution','originality','experiments','impact'}<=set(p['quality']):raise ValueError('Incomplete paper review')
        if p['analysis_level'] not in {'abstract','fulltext'}:raise ValueError('Invalid analysis level')
        if p['analysis_level']=='fulltext' and not p.get('page_locators'):raise ValueError('Fulltext requires page locators')
        if p['analysis_level']=='fulltext' and p.get('analysis_version') not in keys:raise ValueError('Fulltext source required')
    if {m['metric_name'] for m in d['metrics']}!=(METRICS if d.get('scoring_schema_version')==2 else (METRICS-{'education'}|{'collaboration'})) or len(d['metrics'])!=6:raise ValueError('Exactly six metrics required')
    for m in d['metrics']:
        ids=refs(m);score=m['score']
        if not m['explanation'] or not m['scoring_version'] or not m['missing_data_status']:raise ValueError('Metric explanation required')
        if not 0<=m['confidence']<=1:raise ValueError('Invalid confidence')
        if score is not None and (type(score) not in (int,float) or not 0<=score<=100 or not ids):raise ValueError('Unsupported score')
        if score is None and m['missing_data_status']=='complete':raise ValueError('Missing score needs reason')
        if datetime.fromisoformat(m['evaluated_at'].replace('Z','+00:00')).tzinfo is None:raise ValueError('Score timestamp needs timezone')
    if d['acceptance_status'] not in {'passed','partial'}:raise ValueError('Invalid acceptance status')
    if d['acceptance_status']=='passed' and (any(f['status']!='verified' for f in d['fields']) or any(m['score'] is None for m in d['metrics']) or d.get('gaps')):raise ValueError('Cannot pass incomplete investigation')
    return d
def start(author_id):
    from . import store
    from psycopg.types.json import Jsonb
    aid=uuid.UUID(str(author_id))
    with store.connection() as c:
        c.execute('SELECT pg_advisory_xact_lock(18780041)')
        active=c.execute("SELECT * FROM researcher_dd_runs WHERE status='active'").fetchone()
        if active:
            if active['author_id']==aid:return active
            raise ValueError('Another author is active; finish or explicitly fail it first')
        profile=c.execute('SELECT document FROM author_profile_snapshots WHERE author_id=%s',(aid,)).fetchone()
        if not profile:raise ValueError('Existing author snapshot required')
        run=uuid.uuid4();checkpoint={'profile_at_start':profile['document'],'missing_sections':sorted(REQUIRED),'model_api_calls':0}
        c.execute("INSERT INTO researcher_dd_runs(run_id,author_id,status,checkpoint) VALUES(%s,%s,'active',%s)",(run,aid,Jsonb(checkpoint)))
        c.execute("INSERT INTO researcher_dd_events(run_id,stage,details) VALUES(%s,'local_profile',%s)",(run,Jsonb({'read_scope':'single author materialized snapshot'})))
    return {'run_id':str(run),'author_id':str(aid),'status':'active'}
def checkpoint(run_id,stage,details):
    from . import store
    from psycopg.types.json import Jsonb
    if stage not in STAGES:raise ValueError('Unknown stage')
    with store.connection() as c:
        r=c.execute("UPDATE researcher_dd_runs SET stage=%s,checkpoint=checkpoint||%s,updated_at=now() WHERE run_id=%s AND status='active' RETURNING run_id",(stage,Jsonb({stage:details}),run_id)).fetchone()
        if not r:raise ValueError('Run is not active')
        c.execute('INSERT INTO researcher_dd_events(run_id,stage,details) VALUES(%s,%s,%s)',(run_id,stage,Jsonb(details)))
def publish(run_id,document):
    from . import store
    from psycopg.types.json import Jsonb
    d=validate(document);payload=json.dumps(d,ensure_ascii=False,sort_keys=True);digest=hashlib.sha256(payload.encode()).hexdigest()
    with store.connection() as c:
        c.execute("SET LOCAL statement_timeout='8s'")
        run=c.execute('SELECT * FROM researcher_dd_runs WHERE run_id=%s FOR UPDATE',(run_id,)).fetchone()
        if not run or str(run['author_id'])!=d['author_id']:raise ValueError('Wrong author/run')
        old=c.execute('SELECT content_sha256 FROM researcher_dd_reports WHERE run_id=%s',(run_id,)).fetchone()
        if old:
            if old['content_sha256']!=digest:raise ValueError('Published report is immutable; create a new round')
            return {'run_id':str(run_id),'idempotent':True}
        if run['status']!='active':raise ValueError('Run not active')
        ids={k:str(uuid.uuid5(uuid.NAMESPACE_URL,str(run_id)+':'+k)) for k in d['sources']}
        for key,s in d['sources'].items():
            c.execute('''INSERT INTO author_evidence(evidence_id,source_url,checked_at,quote,snapshot_text,source_sha256,source_claim_type,locator,source_review_status)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(ids[key],s['url'],s['checked_at'],s['quote'],s['text'],hashlib.sha256(s['text'].encode()).hexdigest(),'researcher_due_diligence',Jsonb({'source_key':key,'method':s.get('method','public_network'),'review':'model_assisted_source_review','run_id':str(run_id)}),'reviewed'))
        for f in d['fields']:
            c.execute('INSERT INTO researcher_dd_claims(run_id,field_key,value,verification_status,evidence_ids) VALUES(%s,%s,%s,%s,%s)',(run_id,f['key'],Jsonb(f['value']),f['status'],[ids[k] for k in f.get('evidence_ids',[])]))
        for p in d['paper_reviews']:
            c.execute('INSERT INTO researcher_dd_paper_reviews(run_id,review_key,paper_id,document) VALUES(%s,%s,%s,%s)',(run_id,p['key'],p.get('paper_id'),Jsonb(p)))
        for m in d['metrics']:
            c.execute('''INSERT INTO researcher_dd_scores VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(run_id,m['metric_name'],m['score'],m['scoring_version'],[ids[k] for k in m['evidence_ids']],m['confidence'],m['explanation'],m['missing_data_status'],m['evaluated_at']))
        d=json.loads(payload);d['evidence_id_map']=ids;d['run_id']=str(run_id)
        c.execute('INSERT INTO researcher_dd_reports(run_id,author_id,document,acceptance_status,content_sha256) VALUES(%s,%s,%s,%s,%s)',(run_id,run['author_id'],Jsonb(d),d['acceptance_status'],digest))
        status='completed' if d['acceptance_status']=='passed' else 'completed_with_gaps'
        c.execute("UPDATE researcher_dd_runs SET status=%s,stage='review',completed_at=now(),updated_at=now() WHERE run_id=%s",(status,run_id))
        c.execute("INSERT INTO researcher_dd_events(run_id,stage,details) VALUES(%s,'review',%s)",(run_id,Jsonb({'status':status,'sources':len(ids),'fields':len(d['fields']),'reviews':len(d['paper_reviews']),'model_calls':d.get('usage')})))
    return {'run_id':str(run_id),'status':status,'sources':len(ids)}
def main():
    import argparse
    p=argparse.ArgumentParser();p.add_argument('action',choices=['start','checkpoint','publish']);p.add_argument('id');p.add_argument('--stage');p.add_argument('--file');a=p.parse_args()
    data=json.loads(Path(a.file).read_text('utf-8')) if a.file else {}
    r=start(a.id) if a.action=='start' else checkpoint(a.id,a.stage,data) if a.action=='checkpoint' else publish(a.id,data)
    print(json.dumps(r,default=str))
if __name__=='__main__':main()
